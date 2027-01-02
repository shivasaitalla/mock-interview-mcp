import asyncio
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect

from .. import session as store
from ..diagram import Graph, lint
from ..diagram.normalise import read
from ..diagram.feed import DEBOUNCE, DiagramFeed
from ..turntaking import TurnTaking

MAX_FRAME = 1 << 20  # uvicorn closes larger frames with 1009 before they reach us
TICK = 0.1  # seconds between the listener's timer passes


def client_event_ok(event: Any) -> bool:
    if not isinstance(event, dict):
        return False
    if event.get("type") == "scene":
        elements = event.get("elements")
        return (
            event.keys() == {"type", "elements"}
            and isinstance(elements, list)
            and all(isinstance(e, dict) for e in elements)
        )
    if event.get("type") == "candidate_activity":
        return event.keys() == {"type", "speaking"} and isinstance(event["speaking"], bool)
    return False


def server_event_ok(event: Any) -> bool:
    return isinstance(event, dict) and (
        event == {"type": "ended"}
        or (event.keys() == {"type", "state"} and event["type"] == "speaking" and event["state"] in ("start", "stop"))
        or (event.keys() == {"type", "text"} and event["type"] == "check_in" and isinstance(event["text"], str))
    )


class Hub:
    """Per-interview latest server state and live connections; touched only on the UI loop."""

    def __init__(self) -> None:
        self.latest: dict[str, dict[str, dict[str, Any]]] = {}
        self.conns: dict[str, set[WebSocket]] = {}
        # ponytail: one lock keeps replay and live events in order; per-interview locks if it ever contends.
        self.lock = asyncio.Lock()

    async def _send(self, session_id: str, conn: WebSocket, event: dict[str, Any]) -> None:
        try:
            await conn.send_json(event)
        except (WebSocketDisconnect, RuntimeError, OSError):
            self.conns.get(session_id, set()).discard(conn)

    async def publish(self, session_id: str, event: dict[str, Any]) -> None:
        async with self.lock:
            if event["type"] != "check_in":  # a check-in is of its moment; a reconnect does not replay it
                self.latest.setdefault(session_id, {})[event["type"]] = event
            for conn in list(self.conns.get(session_id, ())):
                await self._send(session_id, conn, event)

    async def join(self, session_id: str, conn: WebSocket) -> None:
        async with self.lock:
            self.conns.setdefault(session_id, set()).add(conn)
            for event in list(self.latest.get(session_id, {}).values()):
                await self._send(session_id, conn, event)

    def leave(self, session_id: str, conn: WebSocket) -> None:
        self.conns.get(session_id, set()).discard(conn)


@dataclass
class _Interview:
    turns: TurnTaking = field(default_factory=TurnTaking)
    owner: object = None  # the newest socket; a superseded one feeds nothing
    feed: DiagramFeed | None = None
    scene: list[dict[str, Any]] | None = None  # the last accepted scene
    due: float | None = None  # when the pending scene's debounce ends
    lint: list[str] = field(default_factory=list)  # questions about the last committed scene
    asked: set[str] = field(default_factory=set)  # lint already handed to the CLI
    check_in: str | None = None  # waiting for the CLI's next committed turn
    interviewer_speaking: bool = False


class Live:
    """What the browser reports, per interview: scenes into the diagram feed, mic and edits into turn-taking.

    Touched from the UI loop, its worker threads and the MCP thread, always under self.lock. Anything that reads or
    writes session files takes the session lock first and self.lock inside it, never the other way round, so scene
    acceptance, the debounced flush and end_interview's freeze are serialised by the same lock as every session write.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.lock = threading.Lock()
        self._interviews: dict[str, _Interview] = {}
        self._ended: set[str] = set()

    def _get(self, session_id: str) -> _Interview | None:
        if session_id in self._ended:
            return None
        return self._interviews.setdefault(session_id, _Interview())

    def join(self, session_id: str, conn: object) -> None:
        with self.lock:
            if it := self._get(session_id):
                if it.owner is not conn:
                    it.turns.pause()  # the old tab's silence says nothing about the new one: wait for its own mic
                it.owner = conn

    def leave(self, session_id: str, conn: object) -> None:
        with self.lock:
            it = self._interviews.get(session_id)
            if it and it.owner is conn:
                it.owner = None
                it.turns.pause()  # the mic is unknown until a browser reports again

    def activity(self, session_id: str, conn: object, speaking: bool) -> None:
        with self.lock:
            it = self._interviews.get(session_id)
            if it is None or it.owner is not conn:
                return
            if it.interviewer_speaking:
                it.turns.pause()  # not the candidate's silence; the first report after resumes a fresh clock
            else:
                it.turns.observe_speech(speaking, self.clock())

    def interviewer(self, session_id: str, speaking: bool) -> None:
        with self.lock:
            if it := self._interviews.get(session_id):
                it.interviewer_speaking = speaking
                if speaking:
                    it.turns.pause()

    def scene(self, session_id: str, conn: object, elements: list[dict[str, Any]]) -> bool:
        """Accept a scene as an edit unless it repeats the last one, comes from a superseded socket, or the interview
        has ended. Blocks on the session lock: run it off the event loop."""
        with self.lock:
            it = self._interviews.get(session_id)
            if it is None or it.owner is not conn or it.scene == elements:
                return False
        try:
            store.load(session_id)  # an unknown id fails here, before it can leave a lock sidecar behind
            with store._locked(session_id):
                if store.load(session_id).ended_at is not None:
                    return False  # the board froze at end_interview
                with self.lock:
                    it = self._interviews.get(session_id)
                    if it is None or it.owner is not conn or it.scene == elements:
                        return False
                    now = self.clock()
                    it.feed = it.feed or DiagramFeed(session_id)
                    it.feed.update(elements, now)
                    it.scene, it.due = elements, now + DEBOUNCE
                    it.turns.observe_edit(now)  # geometry counts; the browser sends no scene for cursor moves
                    return True
        except store.SessionError:
            return False

    def _flush(self, session_id: str, now: float) -> None:
        try:
            with store._locked(session_id), self.lock:
                it = self._interviews.get(session_id)
                if it is None or it.feed is None or it.due is None:
                    return  # ended, or frozen, since the timer looked
                if it.feed.flush(now) is not None:
                    it.due = None
                    it.lint = lint(it.scene or [])
        except store.SessionError:
            pass  # ponytail: a failed write keeps the scene pending and the next pass retries it, silently

    async def tick(self) -> list[tuple[str, dict[str, Any]]]:
        """One timer pass: commit scenes whose debounce ended and return the check-ins to send to browsers."""
        now = self.clock()
        events, due = [], []
        with self.lock:
            for session_id, it in self._interviews.items():
                if it.due is not None and now >= it.due:
                    due.append(session_id)
                if text := it.turns.tick(now):
                    it.check_in = text
                    events.append((session_id, {"type": "check_in", "text": text}))
        for session_id in due:
            await asyncio.to_thread(self._flush, session_id, now)
        return events

    def take(self, session_id: str) -> dict[str, Any]:
        """Hand over the check-in and the lint questions the CLI has not had. The caller holds self.lock from before
        the turn's write until this returns (record_turn), so no check-in is queued in between."""
        it = self._interviews.get(session_id)
        if it is None:
            return {}
        out: dict[str, Any] = {}
        if it.check_in:
            out["check_in"], it.check_in = it.check_in, None
        if new := [q for q in it.lint if q not in it.asked]:
            out["diagram_questions"] = new
            it.asked.update(new)
        return out

    def freeze(self, session_id: str) -> Graph | None:
        """Commit the pending scene now and return the board's graph, or None if nothing was drawn or the board was
        left empty. The caller holds the session lock (end_interview, inside edit_session)."""
        with self.lock:
            it = self._interviews.get(session_id)
            graph = it.feed.flush(self.clock(), force=True) if it and it.feed else None
            return graph if it and read(it.scene or []).live else None

    def end(self, session_id: str) -> None:
        """Stop this interview's timers; from now on it accepts nothing."""
        with self.lock:
            self._interviews.pop(session_id, None)
            self._ended.add(session_id)


async def interview_ws(websocket: WebSocket) -> None:
    session_id = websocket.path_params["session_id"]
    ui = websocket.app.state.ui
    # WebSockets skip CORS, so the Origin check is the browser-side gate; the cookie is the credential.
    if websocket.headers.get("origin") != ui.origin or not ui.authorized(websocket.cookies, session_id):
        await websocket.close(code=1008)
        return
    ui.live.join(session_id, websocket)  # before the handshake completes, so the newest socket owns the board
    try:
        await websocket.accept()
        await ui.hub.join(session_id, websocket)
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            text = message.get("text")
            if text is None:
                await websocket.close(code=1003)
                return
            try:
                event = json.loads(text)
            except ValueError:
                event = None
            if not client_event_ok(event):
                await websocket.close(code=1007)
                return
            if event["type"] == "scene":
                await asyncio.to_thread(ui.live.scene, session_id, websocket, event["elements"])
            else:
                ui.live.activity(session_id, websocket, event["speaking"])
    finally:
        ui.hub.leave(session_id, websocket)
        ui.live.leave(session_id, websocket)
