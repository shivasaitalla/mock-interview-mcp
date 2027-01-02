import asyncio
import json
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect

MAX_FRAME = 1 << 20  # uvicorn closes larger frames with 1009 before they reach us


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


async def interview_ws(websocket: WebSocket) -> None:
    session_id = websocket.path_params["session_id"]
    ui = websocket.app.state.ui
    # WebSockets skip CORS, so the Origin check is the browser-side gate; the cookie is the credential.
    if websocket.headers.get("origin") != ui.origin or not ui.authorized(websocket.cookies, session_id):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    await ui.hub.join(session_id, websocket)
    try:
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
            # ponytail: validated client events are dropped until CR5 consumes scenes and activity.
    finally:
        ui.hub.leave(session_id, websocket)
