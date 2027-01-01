import asyncio
from collections.abc import Callable
from copy import deepcopy
import errno
from ipaddress import IPv4Address
import socket
from threading import Lock, Thread
import time

from fastapi import FastAPI
import uvicorn

from .config import Settings, parse_port


class LiveSettings:
    def __init__(self, settings: Settings):
        self._lock = Lock()
        self.update(settings)

    def update(self, settings: Settings) -> None:
        with self._lock:
            self._settings = deepcopy(settings)

    def snapshot(self) -> Settings:
        with self._lock:
            return deepcopy(self._settings)


def lan_ips() -> list[str]:
    addresses = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            addresses.add(IPv4Address(info[4][0]))
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 9))
            addresses.add(IPv4Address(route.getsockname()[0]))
    except OSError:
        pass
    return [str(ip) for ip in sorted(addresses) if not (
        ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_reserved
    )]


class ServerError(Exception):
    pass


def _listen(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", port))
        listener.listen(128)
        listener.setblocking(False)
        return listener
    except OSError:
        listener.close()
        raise


class ServerRunner:
    def __init__(self, app: FastAPI, log: Callable[[str], None] = lambda message: None):
        self.app = app
        self.log = log
        self._lock = Lock()
        self._thread: Thread | None = None
        self._server: uvicorn.Server | None = None
        self._port: int | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._server and self._server.started)

    @property
    def port(self) -> int | None:
        return self._port if self.running else None

    def _serve(self, server: uvicorn.Server, listener: socket.socket) -> None:
        with listener:
            try:
                asyncio.run(server.serve(sockets=[listener]))
            except (Exception, SystemExit):
                self.log("服务异常退出，请检查端口或系统网络设置")

    def start(self, port: int) -> int:
        """Start on a validated port, or request an OS-assigned port with zero."""
        if port != 0:
            port = parse_port(port)
        with self._lock:
            if self.port == port:
                return port
            self._stop()
            try:
                listener = _listen(port)
            except OSError as error:
                if error.errno in (errno.EADDRINUSE, 10048) or getattr(error, "winerror", None) == 10013:
                    raise ServerError(f"端口 {port} 已被占用，请更换端口") from None
                raise ServerError(f"无法监听端口 {port}，请检查权限和网络设置") from None

            self._port = listener.getsockname()[1]
            config = uvicorn.Config(
                self.app, host="0.0.0.0", port=self._port, log_config=None, access_log=False,
                log_level="critical", http="h11", ws="none", loop="asyncio", lifespan="off",
                timeout_graceful_shutdown=2, proxy_headers=False,
            )
            self._server = uvicorn.Server(config)
            self._thread = Thread(target=self._serve, args=(self._server, listener),
                                  name="yuanxi-server", daemon=True)
            self._thread.start()
            deadline = time.monotonic() + 5
            while not self.running:
                if not self._thread.is_alive() or time.monotonic() > deadline:
                    self._stop()
                    raise ServerError("服务启动失败，请检查网络设置")
                self._thread.join(0.01)
            return self._port

    def _stop(self) -> None:
        if self._thread and self._server:
            self._server.should_exit = True
            self._thread.join(5)
            if self._thread.is_alive():
                self._server.force_exit = True
                raise ServerError("服务仍在停止，请稍后重试")
        self._thread = self._server = self._port = None

    def stop(self) -> None:
        with self._lock:
            self._stop()
