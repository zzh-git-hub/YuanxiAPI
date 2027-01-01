import asyncio
import json

import httpx
import pytest

from yuanxi_api.config import Settings
from yuanxi_api.upstream import (
    BuiltinUpstream, CustomUpstream, UpstreamError, _is_local_host, is_free_model, make_upstream,
    normalize_url,
)


@pytest.fixture
def inline_executor(monkeypatch):
    """Keep mocked SDK work local, including on hosts without socketpair wakeups."""
    def execute(loop, executor, function, *args):
        result = loop.create_future()
        result.set_result(function(*args))
        return result

    monkeypatch.setattr(asyncio.BaseEventLoop, "run_in_executor", execute)


@pytest.mark.parametrize(("value", "expected"), [
    (" https://host/  ", "https://host/v1"),
    ("http://localhost:7000", "http://localhost:7000/v1"),
    ("https://host/v1/chat/completions/", "https://host/v1"),
    ("https://host/chat/completions", "https://host/v1"),
    ("https://host/api/gateway///", "https://host/api/gateway"),
    ("https://host/prefix/models", "https://host/prefix"),
    ("http://[::1]:88/models/", "http://[::1]:88/v1"),
    ("https://host/models/v2", "https://host/models/v2"),
])
def test_normalization(value, expected):
    assert normalize_url(value) == expected


@pytest.mark.parametrize("value", ["", "host", "ftp://host", "https:///path", "http://:4000",
                                    "https://bad name", "https://[", "http://host:99999"])
def test_bad_url(value):
    with pytest.raises(UpstreamError, match="地址不对"):
        normalize_url(value)


@pytest.mark.parametrize(("host", "local"), [
    ("localhost", True), ("LOCALHOST.", True),
    ("127.0.0.1", True), ("127.0.0.42", True), ("::1", True),
    ("10.12.34.56", True), ("172.16.0.1", True), ("172.31.255.254", True),
    ("172.15.255.254", False), ("172.32.0.1", False), ("192.168.1.20", True),
    ("fd12:3456::1", True), ("169.254.10.1", True), ("fe80::1", True),
    ("8.8.8.8", False), ("2606:4700:4700::1111", False),
    ("example.com", False), ("model.lan", False), ("localhost.example.com", False),
])
def test_local_host_classification(host, local):
    assert _is_local_host(host) is local


@pytest.mark.parametrize(("model", "expected"), [
    ({"id": "a", "isFree": True}, True), ({"id": "b:free"}, True),
    ({"pricing": {"prompt": 0, "completion": "0.0000"}}, True),
    ({"id": "free", "isFree": "false"}, False), ({"pricing": None}, False),
    ({"pricing": {"prompt": "0"}}, False),
    ({"pricing": {"prompt": 0, "completion": "0.00001"}}, False),
    ({"pricing": {"prompt": False, "completion": "bogus"}}, False),
])
def test_free(model, expected):
    assert is_free_model(model) is expected


def upstream(custom, handler):
    transport = httpx.MockTransport(handler)
    if custom:
        return CustomUpstream("https://test.invalid", "test-key", transport=transport)
    return BuiltinUpstream(transport=transport)


@pytest.fixture
def proxy_routes(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:3128")
    routes = []
    proxies = {}
    original_init = httpx.AsyncHTTPTransport.__init__

    def register(transport, *args, **kwargs):
        original_init(transport, *args, **kwargs)
        proxy = kwargs.get("proxy")
        proxies[transport] = str(proxy.url) if proxy else None

    async def respond(transport, request):
        routes.append(proxies[transport])
        return httpx.Response(200, json={"object": "list", "data": [{"id": "a:free"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", register)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    return routes


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize(("environment", "expected"), [
    ({}, "http://proxy.invalid:3128"),
    ({"NO_PROXY": "*"}, None),
    ({"HTTPS_PROXY": "unknown://proxy.invalid"}, None),
    ({"HTTPS_PROXY": "http://proxy.invalid:bad-port"}, None),
])
def test_proxy_routing(custom, environment, expected, proxy_routes, monkeypatch, inline_executor):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    async def check():
        client = CustomUpstream("https://test.invalid", "test-key") if custom else BuiltinUpstream()
        try:
            assert await client.list_models() == [{"id": "a:free"}]
            assert proxy_routes == [expected]
        finally:
            await client.aclose()

    asyncio.run(check())


@pytest.mark.parametrize(("url", "expected"), [
    ("http://localhost:8000", None),
    ("http://127.0.0.1:11434/v1/models", None),
    ("https://[::1]:8080/v1", None),
    ("http://192.168.1.20:8080/api", None),
    ("https://[fd12:3456::2]/v1", None),
    ("https://[fe80::1]:8000", None),
    ("http://8.8.8.8:8000", "http://proxy.invalid:3128"),
    ("https://example.com/v1", "http://proxy.invalid:3128"),
])
def test_custom_proxy_routing_by_host(url, expected, proxy_routes, inline_executor):
    async def check():
        client = CustomUpstream(url, "test-key")
        try:
            assert await client.list_models() == [{"id": "a:free"}]
            assert proxy_routes == [expected]
        finally:
            await client.aclose()

    asyncio.run(check())


@pytest.mark.parametrize("custom", [False, True])
def test_upstream_roundtrip(custom, inline_executor, proxy_routes):
    models = [{"id": "a:free", "context": 12000}, {"id": "b", "other": "paid"}]
    chat = {"messages": [{"role": "user", "content": "hi"}], "model": "a:free", "tools": [],
            "response_format": {"type": "text"}, "reasoning": {"effort": "low"}, "timeout": 2}
    reply = {"choices": [{"index": 0, "message": {"content": "hey", "extra": 3}}], "detail": True}
    chunk = {"choices": [{"index": 0, "delta": {"reasoning_content": "thinking"}}], "extra": 2}
    embed = {"input": "abc", "model": "vec", "vendor_flag": 5}
    vectors = {"data": [{"embedding": [1.0, 0.25], "index": 0}], "meta": "ok"}

    def handler(request):
        timeouts = request.extensions["timeout"]
        assert timeouts["connect"] == 15
        path = request.url.path
        if custom:
            assert path.startswith("/v1/")
        if path.endswith("/models"):
            assert request.method == "GET" and timeouts["read"] == 30
            return httpx.Response(200, json={"object": "list", "data": models})
        assert request.method == "POST" and timeouts["read"] == 300
        body = json.loads(request.content)
        if path.endswith("/embeddings"):
            assert body == ({**embed, "encoding_format": "float"} if custom else embed)
            return httpx.Response(200, json=vectors)
        assert path.endswith("/chat/completions")
        if body.get("stream"):
            assert body == {**chat, "stream": True}
            return httpx.Response(200, text=f": ping\n\ndata: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        assert body == chat
        return httpx.Response(200, json=reply)

    async def check():
        client = upstream(custom, handler)
        try:
            assert await client.list_models() == (models if custom else models[:1])
            assert await client.chat(chat) == reply
            lines = [line async for line in client.chat_stream({**chat, "stream": True})]
            assert json.loads(lines[0][5:]) == chunk
            assert lines[1:] == ["data: [DONE]"]
            assert await client.embeddings(embed) == vectors
            assert proxy_routes == []
        finally:
            await client.aclose()
        assert client.client.is_closed() if custom else client.client.is_closed

    asyncio.run(check())


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize(("error", "status"), [(httpx.ReadTimeout, 504), (httpx.ConnectError, 502),
                                               (None, 401)])
def test_errors(custom, error, status, inline_executor):
    def handler(request):
        if error:
            raise error("private", request=request)
        return httpx.Response(status, json={"error": {"message": "private"}})

    async def check():
        client = upstream(custom, handler)
        with pytest.raises(UpstreamError) as caught:
            await client.list_models()
        assert caught.value.status == status
        assert "private" not in str(caught.value) and "test.invalid" not in str(caught.value)
        await client.aclose()

    asyncio.run(check())


def test_missing_custom_config():
    with pytest.raises(UpstreamError, match="添加"):
        make_upstream(Settings(mode="custom"))
    with pytest.raises(UpstreamError, match="密钥无效"):
        CustomUpstream("http://test.invalid", " ")


@pytest.mark.parametrize("body", [b"not JSON", b'{"data": {}}', b'{"error":{"message":"private"}}'])
def test_invalid_listing(body):
    async def check():
        client = upstream(False, lambda request: httpx.Response(200, content=body))
        try:
            with pytest.raises(UpstreamError) as caught:
                await client.list_models()
            assert caught.value.status == 502 and "private" not in str(caught.value)
        finally:
            await client.aclose()

    asyncio.run(check())


def test_stream_error_hides_upstream_details():
    async def check():
        content = 'data: {"error":{"message":"private"}}\n\n'
        client = upstream(False, lambda request: httpx.Response(200, text=content))
        try:
            with pytest.raises(UpstreamError) as caught:
                await anext(client.chat_stream({"model": "example", "stream": True}))
            assert "private" not in str(caught.value)
        finally:
            await client.aclose()

    asyncio.run(check())
