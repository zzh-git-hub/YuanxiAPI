from collections.abc import AsyncIterator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from ipaddress import ip_address
import json
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
import openai

from .config import Settings


BUILTIN_GATEWAY_URL = "https://api.kilo.ai/api/gateway"
CHAT_TIMEOUT = httpx.Timeout(300, connect=15)
LIST_TIMEOUT = httpx.Timeout(30, connect=15)


class Upstream(Protocol):
    async def list_models(self) -> list[dict]: ...
    async def chat(self, payload: dict) -> dict: ...
    def chat_stream(self, payload: dict) -> AsyncIterator[str]: ...
    async def embeddings(self, payload: dict) -> dict: ...
    async def aclose(self) -> None: ...


class UpstreamError(Exception):
    def __init__(self, status: int, code: str = "upstream_error"):
        self.status = status
        self.code = code
        self.message = {
            "invalid_url": "地址不对，请检查上游地址",
            "missing_key": "密钥无效，请填写上游密钥",
            "missing_profile": "请先添加自定义上游",
            "timeout": "上游请求超时，请稍后重试",
            "connection_error": "连不上上游，请检查网络和上游地址",
            "invalid_response": "上游报错，响应格式不正确",
        }.get(code, {
            401: "上游密钥无效，请检查密钥",
            403: "上游密钥无效或权限不足",
            404: "地址不对或上游模型不存在",
            408: "上游请求超时",
            429: "上游报错，请求过于频繁，请稍后重试",
            504: "上游请求超时",
        }.get(status, f"上游报错（HTTP {status}）"))
        super().__init__(self.message)


def normalize_url(value: str) -> str:
    try:
        parts = urlsplit(value.strip())
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.port == 0 or "\\" in parts.netloc
                or any(char.isspace() for char in parts.netloc) or parts.query or parts.fragment):
            raise ValueError
        httpx.URL(value.strip())
    except (ValueError, httpx.InvalidURL):
        raise UpstreamError(400, "invalid_url") from None
    path = parts.path.rstrip("/")
    for endpoint in ("/chat/completions", "/models"):
        if path.endswith(endpoint):
            path = path.removesuffix(endpoint).rstrip("/")
            break
    return urlunsplit((parts.scheme, parts.netloc, path or "/v1", "", ""))


def is_free_model(model: dict) -> bool:
    if model.get("isFree") is True or str(model.get("id", "")).endswith(":free"):
        return True
    prices = model.get("pricing")
    if not isinstance(prices, dict):
        return False
    try:
        return all(Decimal(str(prices.get(name))).is_zero() for name in ("prompt", "completion"))
    except InvalidOperation:
        return False


@contextmanager
def translate_errors():
    try:
        yield
    except (httpx.TimeoutException, openai.APITimeoutError):
        raise UpstreamError(504, "timeout") from None
    except (httpx.HTTPStatusError, openai.APIStatusError) as error:
        raise UpstreamError(error.response.status_code) from None
    except (httpx.RequestError, openai.APIConnectionError):
        raise UpstreamError(502, "connection_error") from None
    except (openai.APIError, ValueError, TypeError, AttributeError, KeyError):
        raise UpstreamError(502, "invalid_response") from None


def _object(response: httpx.Response) -> dict:
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise UpstreamError(502, "invalid_response")
    if result.get("error"):
        raise UpstreamError(502)
    return result


def _is_local_host(host: str) -> bool:
    if host.casefold().removesuffix(".") == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def _http_client(transport: httpx.AsyncBaseTransport | None, *, base_url: str) -> httpx.AsyncClient:
    if transport is None and not _is_local_host(urlsplit(base_url).hostname or ""):
        try:
            return httpx.AsyncClient(base_url=base_url, timeout=CHAT_TIMEOUT, trust_env=True)
        except (ValueError, httpx.InvalidURL, ImportError):
            pass
    return httpx.AsyncClient(base_url=base_url, timeout=CHAT_TIMEOUT, transport=transport, trust_env=False)


class BuiltinUpstream:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None):
        self.client = _http_client(transport, base_url=BUILTIN_GATEWAY_URL)

    async def list_models(self) -> list[dict]:
        with translate_errors():
            models = _object(await self.client.get("models", timeout=LIST_TIMEOUT))["data"]
            if not isinstance(models, list):
                raise UpstreamError(502, "invalid_response")
            return [model for model in models if isinstance(model, dict) and is_free_model(model)]

    async def chat(self, payload: dict) -> dict:
        with translate_errors():
            return _object(await self.client.post("chat/completions", json=payload))

    async def chat_stream(self, payload: dict) -> AsyncIterator[str]:
        with translate_errors():
            async with self.client.stream("POST", "chat/completions", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    content = line[5:].strip()
                    if content == "[DONE]":
                        break
                    if json.loads(content).get("error"):
                        raise UpstreamError(502)
                    yield line
                yield "data: [DONE]"

    async def embeddings(self, payload: dict) -> dict:
        with translate_errors():
            return _object(await self.client.post("embeddings", json=payload))

    async def aclose(self) -> None:
        await self.client.aclose()


CHAT_FIELDS = {
    "model", "messages", "frequency_penalty", "logit_bias", "logprobs", "max_tokens",
    "max_completion_tokens", "n", "presence_penalty", "response_format", "seed", "stop",
    "stream", "stream_options", "temperature", "tool_choice", "tools", "top_logprobs", "top_p",
    "user", "parallel_tool_calls", "reasoning_effort",
}
EMBEDDING_FIELDS = {"input", "model", "dimensions", "encoding_format", "user"}


def _arguments(payload: dict, fields: set[str]) -> dict:
    known = {key: value for key, value in payload.items() if key in fields}
    known["extra_body"] = {key: value for key, value in payload.items() if key not in fields}
    return known


def _dump(result) -> dict:
    data = result.model_dump(mode="json", exclude_unset=True)
    if data.get("error"):
        raise UpstreamError(502)
    return data


class CustomUpstream:
    def __init__(self, url: str, key: str, *, transport: httpx.AsyncBaseTransport | None = None):
        base_url = normalize_url(url)
        if not key.strip():
            raise UpstreamError(400, "missing_key")
        self.client = openai.AsyncOpenAI(
            api_key=key.strip(), base_url=base_url, timeout=CHAT_TIMEOUT, max_retries=0,
            http_client=_http_client(transport, base_url=base_url),
        )

    async def list_models(self) -> list[dict]:
        with translate_errors():
            page = await self.client.models.list(timeout=LIST_TIMEOUT)
            return [_dump(model) for model in page.data]

    async def chat(self, payload: dict) -> dict:
        with translate_errors():
            arguments = _arguments(payload, CHAT_FIELDS)
            return _dump(await self.client.chat.completions.create(**arguments))

    async def chat_stream(self, payload: dict) -> AsyncIterator[str]:
        with translate_errors():
            arguments = _arguments({**payload, "stream": True}, CHAT_FIELDS)
            stream = await self.client.chat.completions.create(**arguments)
            async with stream:
                async for chunk in stream:
                    yield "data: " + chunk.model_dump_json(exclude_none=True)
            yield "data: [DONE]"

    async def embeddings(self, payload: dict) -> dict:
        with translate_errors():
            arguments = _arguments({"encoding_format": "float", **payload}, EMBEDDING_FIELDS)
            return _dump(await self.client.embeddings.create(**arguments))

    async def aclose(self) -> None:
        await self.client.close()


def make_upstream(settings: Settings) -> Upstream:
    if settings.mode == "builtin":
        return BuiltinUpstream()
    profile = settings.profile
    if profile is None:
        raise UpstreamError(400, "missing_profile")
    return CustomUpstream(profile.url, profile.key)
