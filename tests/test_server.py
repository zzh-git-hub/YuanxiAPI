import asyncio
import errno
from http.client import HTTPConnection
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from yuanxi_api import server
from yuanxi_api.api import create_app
from yuanxi_api.config import Profile, Settings
from yuanxi_api.server import LiveSettings, ServerError, ServerRunner, lan_ips


def test_snapshot_isolation():
    settings = Settings(mode="custom", profiles=[Profile("one")])
    live = LiveSettings(settings)
    first = live.snapshot()
    settings.profile.url = "http://test"
    settings.default_model = "second"
    assert not live.snapshot().profile.url
    live.update(settings)
    assert first.default_model == "" and live.snapshot().default_model == "second"
    first = live.snapshot()
    first.profiles.clear()
    assert live.snapshot().profile.url == "http://test"


def test_ips(monkeypatch):
    addresses = ["127.0.1.1", "0.0.0.0", "192.168.1.1", "10.0.0.2", "10.0.0.2", "224.0.0.1"]
    fake = MagicMock()
    fake.getaddrinfo.return_value = [(None, None, None, None, (ip, 0)) for ip in addresses]
    fake.socket.return_value.__enter__.return_value.getsockname.return_value = ("172.17.0.2", 9)
    monkeypatch.setattr(server, "socket", fake)
    assert lan_ips() == ["10.0.0.2", "172.17.0.2", "192.168.1.1"]
    fake.getaddrinfo.side_effect = OSError
    fake.socket.side_effect = OSError
    assert lan_ips() == []


@pytest.fixture
def tcp(monkeypatch):
    """Exercise real TCP where permitted; substitute only binding and listening otherwise."""
    try:
        with server._listen(0):
            return True
    except PermissionError:
        pass
    bound = set()

    class Listener:
        port = None

        def bind(self, address):
            host, port = address
            assert host == "0.0.0.0"
            if port in bound:
                raise OSError(errno.EADDRINUSE, "busy")
            self.port = port or max(bound, default=30000) + 1
            bound.add(self.port)

        def getsockname(self):
            return "0.0.0.0", self.port

        def close(self):
            bound.discard(self.port)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def setsockopt(self, *args):
            pass

        def listen(self, backlog):
            assert backlog > 0

        def setblocking(self, blocking):
            assert not blocking

    async def create_server(loop, protocol, *, sock, **kwargs):
        assert sock.port in bound
        return SimpleNamespace(close=sock.close, sockets=[sock])

    fake = MagicMock()
    fake.socket.side_effect = lambda *args: Listener()
    monkeypatch.setattr(server, "socket", fake)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_server", create_server)
    return False


def test_server_lifecycle_and_port_collision(tcp):
    app = create_app(LiveSettings(Settings()).snapshot)
    runner = ServerRunner(app)
    other = ServerRunner(app)
    runner.stop()
    try:
        port = runner.start(0)
        assert port > 0 and runner.running and runner.port == port
        assert runner.start(port) == port
        if tcp:
            conn = HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("GET", "/health")
                assert json.loads(conn.getresponse().read())["status"] == "ok"
            finally:
                conn.close()
        with pytest.raises(ServerError, match="已被占用"):
            other.start(port)
        assert not other.running and runner.running
        with server._listen(0) as free:
            new_port = free.getsockname()[1]
        assert runner.start(new_port) == new_port != port
        assert other.start(port) == port
    finally:
        runner.stop()
        other.stop()
    assert runner.port is None and not other.running


@pytest.mark.parametrize("port", [-1, 65536])
def test_bad_port(port):
    with pytest.raises(ValueError, match="端口"):
        ServerRunner(create_app(Settings)).start(port)


def test_unavailable_socket(monkeypatch):
    monkeypatch.setattr(server, "_listen", MagicMock(side_effect=PermissionError))
    with pytest.raises(ServerError, match="权限"):
        ServerRunner(create_app(Settings)).start(8888)
