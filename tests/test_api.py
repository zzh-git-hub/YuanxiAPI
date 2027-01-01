import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from yuanxi_api.api import ClientError, create_app, require_key
from yuanxi_api.config import Profile, Settings
from yuanxi_api.server import LiveSettings
from yuanxi_api.upstream import UpstreamError


class FakeUpstream:
    def __init__(self):
        self.payloads = []
        self.failure = None
        self.interrupted = False
        self.closed = 0

    async def list_models(self):
        if self.failure:
            raise self.failure
        return [{"id": "model", "price": 0, "extra": {"test": True}}]

    async def chat(self, payload):
        self.payloads.append(payload)
        if self.failure:
            raise self.failure
        return {"choices": [{"message": {"content": "hi"}}], "custom": 9}

    async def chat_stream(self, payload):
        self.payloads.append(payload)
        if self.failure:
            raise self.failure
        yield 'data: {"delta":{"reasoning":"思考"}}'
        assert not self.closed
        if self.interrupted:
            raise UpstreamError(504, "timeout")
        yield 'data: {"custom":2}'
        yield "data: [DONE]"

    async def embeddings(self, payload):
        self.payloads.append(payload)
        if self.failure:
            raise self.failure
        return {"data": [{"embedding": [0.25]}], "other": True}

    async def aclose(self):
        self.closed += 1


@pytest.fixture
def service():
    state = Settings(default_model="default")
    fake = FakeUpstream()
    logs = []
    app = create_app(lambda: state, lambda settings: fake, logs.append)

    def send(path, method="GET", key=state.local_key, headers=None, **kwargs):
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test") as client:
                fields = dict(headers or {})
                if key:
                    fields["X-Api-Key"] = key
                return await client.request(method, path, headers=fields, **kwargs)
        return asyncio.run(request())

    return SimpleNamespace(send=send, state=state, fake=fake, logs=logs)


def assert_error(response, status):
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"message", "type", "code"}
    assert all(error.values())
    return error


def test_health(service):
    assert service.send("/health", key=None).json() == {"status": "ok", "app": "元析API"}
    assert service.fake.closed == 0


@pytest.mark.parametrize("key", [None, "wrong"])
def test_auth_before_upstream(service, key):
    assert_error(service.send("/v1/models", key=key), 401)
    assert_error(service.send("/v1/chat/completions", "POST", key=key, content="!"), 401)
    assert service.fake.closed == 0
    assert service.state.local_key not in str(service.logs)


def test_framework_credentials():
    state = Settings()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(get_settings=lambda: state)))
    token = SimpleNamespace(credentials=state.local_key)
    assert asyncio.run(require_key(request, token, None)) is state
    token.credentials = "错误"
    with pytest.raises(ClientError) as caught:
        asyncio.run(require_key(request, token, None))
    assert caught.value.status == 401
    assert asyncio.run(require_key(request, token, state.local_key)) is state


def test_models_and_key_rotation(service):
    assert service.send("/v1/models").json() == {
        "object": "list", "data": [{"id": "model", "price": 0, "extra": {"test": True}}],
    }
    service.state.local_key = "changed"
    assert_error(service.send("/v1/models"), 401)
    assert service.send("/v1/models", key="changed").status_code == 200
    assert service.fake.closed == 2


@pytest.mark.parametrize("fields", [{}, {"model": None}, {"model": " "}, {"model": "auto"},
                                    {"model": "explicit"}])
def test_chat(service, fields):
    body = {"messages": [], "reasoning": {"effort": "high"}, "tools": [{"name": "search"}],
            "response_format": {"type": "text"}, **fields}
    response = service.send("/v1/chat/completions", "POST", json=body)
    assert response.json()["custom"] == 9
    model = "explicit" if fields.get("model") == "explicit" else "default"
    assert service.fake.payloads == [{**body, "model": model}]
    assert service.fake.closed == 1


@pytest.mark.parametrize("body", [b"{", b"[1]", b"\xff", b'{"model":1}', b'{"model":"auto"}',
                                  b'{"model":"a","value":NaN}', b'{"model":"a","value":Infinity}'])
def test_bad_requests(service, body):
    service.state.default_model = ""
    assert_error(service.send("/v1/chat/completions", "POST", content=body), 400)
    assert not service.fake.payloads


@pytest.mark.parametrize("status", [401, 404, 429, 502, 504])
def test_failure(service, status):
    service.fake.failure = UpstreamError(status)
    response = service.send("/v1/chat/completions", "POST", json={"messages": []})
    assert assert_error(response, status)["type"] == "upstream_error"
    assert service.state.local_key not in response.text + str(service.logs)
    assert service.fake.closed == 1


def test_stream(service):
    body = {"messages": [], "stream": True, "extra": 12, "stream_options": {"include_usage": True}}
    response = service.send("/v1/chat/completions", "POST", json=body)
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text == ('data: {"delta":{"reasoning":"思考"}}\n\n'
                             'data: {"custom":2}\n\ndata: [DONE]\n\n')
    assert service.fake.payloads == [{**body, "model": "default"}]
    assert service.fake.closed == 1


def test_stream_failure_before_first_chunk(service):
    service.fake.failure = UpstreamError(429)
    response = service.send("/v1/chat/completions", "POST", json={"stream": True})
    assert_error(response, 429)
    assert service.fake.closed == 1


def test_stream_failure_after_first_chunk(service):
    service.fake.interrupted = True
    response = service.send("/v1/chat/completions", "POST", json={"stream": True})
    assert json.loads(response.text.split("\n\n")[1][6:])["error"]["code"] == "timeout"
    assert response.text.endswith("data: [DONE]\n\n")
    assert service.fake.closed == 1


def test_embeddings(service):
    body = {"input": ["abc", "xyz"], "vendor": True, "model": "auto"}
    assert_error(service.send("/v1/embeddings", "POST", key=None, json=body), 401)
    response = service.send("/v1/embeddings", "POST", json=body)
    assert response.json() == {"data": [{"embedding": [0.25]}], "other": True}
    assert service.fake.payloads == [{**body, "model": "default"}]
    service.fake.failure = UpstreamError(404)
    assert_error(service.send("/v1/embeddings", "POST", json=body), 404)
    assert service.fake.closed == 2


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_unknown_routes(service, method):
    path = "/v1/unknown/thing"
    assert_error(service.send(path, method, key=None), 401)
    assert assert_error(service.send(path, method), 404)["code"] == "not_found"
    assert not service.fake.closed


def test_cors(service):
    headers = {"Origin": "http://lan.test"}
    response = service.send("/v1/models", "OPTIONS", key=None, headers={
        **headers, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "X-Api-Key",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "X-Api-Key" in response.headers["access-control-allow-headers"]
    response = service.send("/v1/models", headers=headers, key=None)
    assert_error(response, 401)
    assert response.headers["access-control-allow-origin"] == "*"


def test_live_changes_apply_only_to_the_next_request():
    settings = Settings(default_model="first", profiles=[Profile("one"), Profile("two")])
    live = LiveSettings(settings)
    snapshots = []
    fake = FakeUpstream()

    def connect(snapshot):
        snapshots.append(snapshot)
        if len(snapshots) == 1:
            settings.mode = "custom"
            settings.selected_profile = 1
            settings.default_model = "second"
            live.update(settings)
        return fake

    async def check():
        app = create_app(live.snapshot, connect)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"X-Api-Key": settings.local_key}) as client:
            for _ in range(2):
                response = await client.post("/v1/chat/completions", json={"messages": []})
                assert response.status_code == 200

    asyncio.run(check())
    assert [item.mode for item in snapshots] == ["builtin", "custom"]
    assert snapshots[1].profile.name == "two"
    assert [payload["model"] for payload in fake.payloads] == ["first", "second"]
