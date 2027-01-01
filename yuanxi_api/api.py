from collections.abc import AsyncIterator, Callable
import hmac
import json

from fastapi import Depends, FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPDigest
from fastapi.security.http import HTTPBase

from . import APP_NAME
from .config import Settings
from .upstream import Upstream, UpstreamError, make_upstream


def _token_scheme():
    """Select the framework's HTTP token scheme, excluding passwords and digests."""
    scheme, = (kind for kind in HTTPBase.__subclasses__()
               if kind.__module__ == HTTPBase.__module__ and kind not in (HTTPBasic, HTTPDigest))
    return scheme(auto_error=False)


class ClientError(Exception):
    def __init__(self, status: int, message: str, code: str):
        self.status = status
        self.message = message
        self.code = code
        super().__init__(message)


async def require_key(request: Request, credentials=Depends(_token_scheme()),
                      api_key: str | None = Header(default=None, alias="X-Api-Key")) -> Settings:
    settings = request.app.state.get_settings()
    expected = settings.local_key.encode()
    candidates = (getattr(credentials, "credentials", None), api_key)
    if not expected or not any(isinstance(value, str) and hmac.compare_digest(value.encode(), expected)
                               for value in candidates):
        raise ClientError(401, "本地 API 密钥无效或未提供", "invalid_api_key")
    return settings


def error_body(error: ClientError | UpstreamError) -> dict:
    if isinstance(error, UpstreamError):
        kind = "upstream_error"
    else:
        kind = "authentication_error" if error.status == 401 else "invalid_request_error"
    return {"error": {"message": error.message, "type": kind, "code": error.code}}


def _reject_constant(value: str):
    raise ValueError("非法 JSON 数值")


async def read_payload(request: Request, settings: Settings = Depends(require_key)) -> dict:
    try:
        payload = json.loads(await request.body(), parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        payload = None
    if not isinstance(payload, dict):
        raise ClientError(400, "请提供有效的 JSON 对象", "invalid_json")
    model = payload.get("model")
    if model is not None and not isinstance(model, str):
        raise ClientError(400, "模型名称必须是字符串", "invalid_model")
    if model is None or model.strip() in ("", "auto"):
        if not settings.default_model:
            raise ClientError(400, "请指定模型，或在元析API中选择默认模型", "model_required")
        payload["model"] = settings.default_model
    return payload


async def stream_events(lines: AsyncIterator[str], first: str | None, log: Callable[[str], None]):
    line = first
    try:
        while line is not None and line.strip() != "data: [DONE]":
            yield line.rstrip("\r\n") + "\n\n"
            line = await anext(lines, None)
        log("流式对话完成")
    except UpstreamError as error:
        log(f"流式对话中断 · {error.message}")
        yield "data: " + json.dumps(error_body(error), ensure_ascii=False) + "\n\n"
    finally:
        if hasattr(lines, "aclose"):
            await lines.aclose()
    yield "data: [DONE]\n\n"


def create_app(get_settings: Callable[[], Settings],
               factory: Callable[[Settings], Upstream] = make_upstream,
               log: Callable[[str], None] = lambda message: None) -> FastAPI:
    app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    app.state.get_settings = get_settings

    async def connect(settings: Settings = Depends(require_key)):
        client = factory(settings)
        try:
            yield client
        finally:
            await client.aclose()

    @app.exception_handler(ClientError)
    @app.exception_handler(UpstreamError)
    async def handle_error(request, error):
        log(f"请求失败 · {error.status} · {error.message}")
        return JSONResponse(error_body(error), status_code=error.status)

    @app.get("/health")
    async def health():
        return {"status": "ok", "app": APP_NAME}

    @app.get("/v1/models")
    async def models(client: Upstream = Depends(connect)):
        data = await client.list_models()
        log(f"模型列表 · {len(data)} 个模型")
        return {"object": "list", "data": data}

    @app.post("/v1/chat/completions")
    async def chat(payload: dict = Depends(read_payload), client: Upstream = Depends(connect)):
        if not isinstance(payload.get("stream", False), bool):
            raise ClientError(400, "stream 必须是布尔值", "invalid_stream")
        if payload.get("stream"):
            lines = client.chat_stream(payload)
            first = await anext(lines, None)
            return StreamingResponse(stream_events(lines, first, log), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        result = await client.chat(payload)
        log("对话完成")
        return result

    @app.post("/v1/embeddings")
    async def embeddings(payload: dict = Depends(read_payload), client: Upstream = Depends(connect)):
        result = await client.embeddings(payload)
        log("向量请求完成")
        return result

    @app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE",
                                             "HEAD", "OPTIONS", "TRACE", "CONNECT"])
    async def unknown(settings: Settings = Depends(require_key)):
        raise ClientError(404, "未找到该接口", "not_found")

    return app
