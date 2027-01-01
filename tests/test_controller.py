import asyncio
from unittest.mock import Mock

import pytest

from yuanxi_api import controller
from yuanxi_api.config import Profile, Settings, load_config
from yuanxi_api.controller import Autosave, Controller, check_upstream, reply_snippet
from yuanxi_api.upstream import UpstreamError


class FakeClient:
    def __init__(self, settings):
        self.model = settings.default_model
        self.closed = False

    async def list_models(self):
        return [{"id": "one"}, {"id": "two"}]

    async def chat(self, payload):
        assert payload["model"] == self.model and 0 < payload["max_tokens"] <= 64
        assert payload["messages"][0]["role"] == "user"
        return {"choices": [{"message": {"content": "你好"}}]}

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("chat", [False, True])
def test_diagnostics(chat):
    settings = Settings(default_model="one")
    client = FakeClient(settings)
    message, models = asyncio.run(check_upstream(settings, chat, lambda state: client))
    assert "免费内置网关" in message and " ms" in message
    if chat:
        assert "你好" in message and models is None
    else:
        assert "2 个模型" in message and len(models) == 2
    assert client.closed


@pytest.mark.parametrize(("status", "code", "expected"), [
    (401, "upstream_error", "密钥无效"), (404, "upstream_error", "地址不对"),
    (502, "connection_error", "连不上"), (504, "timeout", "超时"), (503, "upstream_error", "上游报错"),
])
def test_failed_diagnostics(status, code, expected):
    settings = Settings()
    client = FakeClient(settings)

    async def fail():
        raise UpstreamError(status, code)

    client.list_models = fail
    with pytest.raises(UpstreamError, match=expected):
        asyncio.run(check_upstream(settings, False, lambda state: client))
    assert client.closed


def test_reply_redaction():
    state = Settings(profiles=[Profile(key="another-secret")])
    raw = f"{state.local_key}\nanother-secret https://host.test/path " + "a" * 200
    text = reply_snippet({"choices": [{"message": {"content": raw}}]}, state)
    assert "secret" not in text and state.local_key not in text
    assert "host.test" not in text and len(text) == 100
    with pytest.raises(UpstreamError):
        reply_snippet({"choices": []}, state)


def test_autosave_debounce_and_error(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv("YUANXI_API_CONFIG", str(path))
    state = Settings()
    root, indicator = Mock(), Mock()
    root.after.side_effect = ["first", "second"]
    saving = Autosave(root, state, indicator)
    saving.schedule()
    state.port = 9412
    saving.schedule()
    root.after_cancel.assert_called_once_with("first")
    root.after.assert_called_with(500, saving.flush)
    assert not path.exists()
    assert saving.flush() and load_config(path).port == 9412
    assert "已自动保存" in indicator.configure.call_args.kwargs["text"]
    monkeypatch.setattr(controller, "save_config", Mock(side_effect=OSError))
    assert not saving.flush()
    assert "失败" in indicator.configure.call_args.kwargs["text"]


class Variable:
    def __init__(self, value=""):
        self.value = value
        self.callback = None

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        if self.callback:
            self.callback()

    def trace_add(self, kind, callback):
        self.callback = callback


def complete(app, job):
    while job in app.busy:
        app.events.get(timeout=3)()


@pytest.fixture
def desk(monkeypatch, tmp_path):
    monkeypatch.setenv("YUANXI_API_CONFIG", str(tmp_path / "state.json"))
    monkeypatch.setattr(controller, "lan_ips", lambda: ["10.0.0.1"])
    monkeypatch.setattr(controller.ttk, "Entry", Mock())
    monkeypatch.setattr(controller.ttk, "Button", Mock())
    monkeypatch.setattr(controller.messagebox, "askyesno", Mock(return_value=True))
    monkeypatch.setattr(controller.messagebox, "showerror", Mock())
    view = Mock()
    view.gap = 5
    view.addresses.winfo_children.return_value = []
    view.root.state.return_value = "normal"
    view.root.geometry.return_value = "900x600+10+20"
    view.root.winfo_width.return_value = 900
    view.log.index.return_value = "2.0"
    view.modes = {"custom": Mock(), "builtin": Mock()}
    view.profile_entries = [Mock(), Mock(), Mock()]
    view.name, view.url, view.key = Variable(), Variable(), Variable()
    view.search, view.port, view.local_key = Variable(), Variable("8888"), Variable()
    app = Controller(view, Settings())
    complete(app, "lan")
    app._poll()
    return app


def test_profile_wiring_and_immediate_live_state(desk):
    desk._set_mode("custom")
    desk._add()
    desk.view.name.set("first")
    desk.view.url.set("http://test")
    desk.view.key.set("secret")
    desk.view.port.set("9090")
    snapshot = desk.live.snapshot()
    assert snapshot.profile == Profile("first", "http://test", "secret") and snapshot.port == 9090
    desk._add()
    desk.view.profiles.current.return_value = 0
    desk._select_profile(None)
    assert desk.view.name.get() == "first"
    desk._delete()
    assert len(desk.settings.profiles) == 1 and desk.view.key.get() == ""
    desk._set_mode("builtin")
    desk.view.custom.grid_remove.assert_called()
    desk.view.port.set("65536")
    desk._power()
    controller.messagebox.showerror.assert_called_once()
    assert desk.live.snapshot().port == 9090


def test_fetch_filter_select_and_chat(desk, monkeypatch):
    monkeypatch.setattr(controller, "check_upstream",
                        lambda state, chat: check_upstream(state, chat, FakeClient))
    desk._fetch()
    assert "models" in desk.busy
    complete(desk, "models")
    assert desk.editor.models == ["one", "two"]
    desk.view.search.set("two")
    desk.view.models.insert.assert_called_with("end", "two")
    desk.view.models.curselection.return_value = (0,)
    desk.view.models.get.return_value = "two"
    desk._select_model(None)
    assert desk.live.snapshot().default_model == "two"
    desk._fetch(chat=True)
    complete(desk, "chat")
    assert "你好" in desk.view.hint.configure.call_args.kwargs["text"]


def test_worker_error_sanitized(desk):
    done = Mock()
    desk._submit("models", Mock(side_effect=RuntimeError("secret")), done)
    complete(desk, "models")
    assert "secret" not in str(done.call_args) and "上游报错" in str(done.call_args)


def test_rotation_copy_and_close(desk):
    old = desk.settings.local_key
    desk._rotate()
    assert old != load_config().local_key == desk.live.snapshot().local_key
    desk._copy(desk.view.copy_key, desk.settings.local_key)
    desk.root.clipboard_append.assert_called_once_with(desk.settings.local_key)
    desk.view.copy_key.configure.assert_called_with(text="已复制", state="disabled")
    desk.runner = Mock()
    desk.runner.port = 8888
    desk._power()
    complete(desk, "power")
    assert desk.active_port == 8888
    desk.close()
    desk._poll()
    complete(desk, "close")
    assert load_config().geometry == "900x600+10+20"
    desk.runner.stop.assert_called_once()
    desk.root.destroy.assert_called_once()
