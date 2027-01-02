import asyncio
import secrets
import socket
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from ..session import _SESSION_ID
from .ws import MAX_FRAME, TICK, Hub, Live, interview_ws, server_event_ok

HOST = "127.0.0.1"
STATIC = Path(__file__).parent / "static"
COOKIE = "mi_ui"
# The bootstrap URL carries the token and the page URL names the interview: neither goes in a Referer.
NO_LEAK = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


def _forbidden() -> Response:
    return PlainTextResponse("Forbidden", 403, headers=NO_LEAK)


class _HostCheck:
    """Reject any Host but our exact loopback address: loopback binding alone does not stop DNS rebinding."""

    def __init__(self, app: ASGIApp, ui: "LocalUI") -> None:
        self.app, self.ui = app, ui

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and Headers(scope=scope).get("host") != self.ui.host_header:
            if scope["type"] == "http":
                await PlainTextResponse("Invalid Host header", 400)(scope, receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)


async def _page(request: Request) -> Response:
    session_id = request.path_params["session_id"]
    ui: LocalUI = request.app.state.ui
    token = request.query_params.get("token")
    if token is not None:
        # dict.pop is atomic, so a token opens at most one browser even if raced.
        if ui._tokens.pop(token, None) != session_id:
            return _forbidden()
        cookie = secrets.token_urlsafe(32)
        ui._cookies[cookie] = session_id
        path = f"/interviews/{session_id}"
        response = RedirectResponse(path, 303, headers=NO_LEAK)
        response.set_cookie(COOKIE, cookie, path=path, httponly=True, samesite="strict")
        return response
    if not ui.authorized(request.cookies, session_id):
        return _forbidden()
    return FileResponse(STATIC / "index.html", headers=NO_LEAK)


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, timers: Callable[[], Awaitable[None]]) -> None:
        super().__init__(config)
        self.ready = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.timers = timers
        self._timers: asyncio.Task[None] | None = None

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        self.loop = asyncio.get_running_loop()
        await super().startup(sockets=sockets)
        # The timers run on the listener's loop; asyncio.run cancels them when it stops serving.
        self._timers = self.loop.create_task(self.timers())
        self.ready.set()


class LocalUI:
    """The browser call view's listener: loopback only, one-use bootstrap links, in-memory credentials."""

    def __init__(self) -> None:
        self.hub = Hub()
        self.live = Live()
        self._tokens: dict[str, str] = {}  # bootstrap token -> session id
        self._cookies: dict[str, str] = {}  # cookie value -> session id
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self.port: int | None = None
        self.host_header = self.origin = ""
        self.app = Starlette(
            routes=[
                Route("/interviews/{session_id}", _page),
                WebSocketRoute("/interviews/{session_id}/ws", interview_ws),
                Mount("/static", StaticFiles(directory=STATIC, check_dir=False)),
            ],
            middleware=[Middleware(_HostCheck, ui=self)],
        )
        self.app.state.ui = self

    @property
    def address(self) -> tuple[str, int]:
        assert self._sock is not None, "UI not started"
        return self._sock.getsockname()

    def authorized(self, cookies: dict[str, str], session_id: str) -> bool:
        return self._cookies.get(cookies.get(COOKIE, "")) == session_id

    def start(self, host: str = HOST, port: int = 0) -> None:
        if host != HOST:
            raise ValueError(f"the interview UI listens only on {HOST}, not {host!r}")
        if not 0 <= port <= 65535:  # bind() would raise OverflowError, which is neither ValueError nor OSError
            raise ValueError(f"port must be 0-65535, not {port}")
        if self._server is not None:
            raise RuntimeError("UI already started")
        # Bind here, not in uvicorn, so the address is fixed and checked before anything serves.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((HOST, port))
            sock.listen()
        except OSError:
            sock.close()
            raise
        self._sock, self.port = sock, sock.getsockname()[1]
        self.host_header = f"{HOST}:{self.port}"
        self.origin = f"http://{self.host_header}"
        config = uvicorn.Config(
            self.app,
            lifespan="off",
            proxy_headers=False,  # uvicorn trusts X-Forwarded-* from 127.0.0.1 by default; nothing proxies us
            server_header=False,
            access_log=False,  # request lines carry bootstrap tokens
            log_config=None,  # leave the MCP process's logging alone; stdout is the stdio transport
            log_level="warning",
            ws="websockets-sansio",
            ws_max_size=MAX_FRAME,
            timeout_graceful_shutdown=2,
        )
        self._server = server = _Server(config, self._timers)

        def run() -> None:
            try:
                server.run(sockets=[sock])
            finally:
                server.ready.set()

        self._thread = threading.Thread(target=run, name="mock-interview-ui", daemon=True)
        self._thread.start()
        if not server.ready.wait(10) or not server.started:
            self.close()
            raise RuntimeError("interview UI failed to start")

    async def _timers(self) -> None:
        """Commit debounced scenes and send check-ins, every TICK seconds."""
        while True:
            await asyncio.sleep(TICK)
            for session_id, event in await self.live.tick():
                await self.hub.publish(session_id, event)

    def close(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            assert self._thread is not None and self._sock is not None
            self._thread.join(timeout=5)
            self._sock.close()
        self._server = self._thread = self._sock = None
        self._tokens.clear()
        self._cookies.clear()

    def open_session(self, session_id: str) -> str:
        """Mint a one-use link; following it sets the interview cookie and redirects to the clean page."""
        if not _SESSION_ID.fullmatch(session_id):
            raise ValueError(f"not a session id: {session_id!r}")
        if self._server is None:
            raise RuntimeError("UI not started")
        token = secrets.token_urlsafe(32)
        self._tokens[token] = session_id
        return f"{self.origin}/interviews/{session_id}?token={token}"

    def publish(self, session_id: str, event: dict[str, Any]) -> None:
        if not server_event_ok(event):
            raise ValueError(f"not a server event: {event!r}")
        if self._server is None or self._server.loop is None:
            raise RuntimeError("UI not started")
        asyncio.run_coroutine_threadsafe(self.hub.publish(session_id, dict(event)), self._server.loop)
