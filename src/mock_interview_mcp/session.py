import contextlib
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ValidationError

from .paths import sessions_dir
from .questions import _ID, ChecklistItem, Question

Role = Literal["interviewer", "candidate"]

# The id pattern alone keeps session files inside sessions/: no slashes, dots or leading hyphens.
_SESSION_ID = re.compile(rf"{_ID.pattern}-\d{{8}}T\d{{6}}Z")


class SessionError(ValueError):
    pass


class Turn(BaseModel):
    index: int
    ts: AwareDatetime
    role: Role
    text: str
    is_probe: bool


class Session(BaseModel):
    id: str
    question_id: str
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    checklist: list[ChecklistItem]
    covered_items: set[str] = set()
    turns: list[Turn] = []


def _now() -> datetime:
    return datetime.now(timezone.utc)


def session_path(session_id: str) -> Path:
    if not _SESSION_ID.fullmatch(session_id):
        raise SessionError(f"invalid session id {session_id!r}: expected <question-id>-YYYYMMDDTHHMMSSZ")
    try:
        return sessions_dir() / f"{session_id}.json"
    except OSError as e:
        raise SessionError(f"cannot use the sessions directory: {e}") from e


def new_session(question: Question) -> Session:
    started = _now()
    session = Session(
        id=f"{question.id}-{started:%Y%m%dT%H%M%SZ}",
        question_id=question.id,
        started_at=started,
        checklist=question.checklist(),
    )
    # ponytail: a second start in the same second is refused, not renamed; one CLI starts one interview at a time.
    # os.link publishes the finished temp file and fails if the id exists, so no empty file is ever visible.
    _write(session, os.link)
    return session


def append_turn(session: Session, role: Role, text: str, is_probe: bool, covered_items: list[str] | None) -> Turn:
    if session.ended_at is not None:
        raise SessionError(f"session {session.id} has ended")
    known = {row.id for row in session.checklist}
    unknown = [i for i in covered_items or [] if i not in known]
    if unknown:
        raise SessionError(f"unknown checklist ids: {', '.join(unknown)}")
    turn = Turn(index=len(session.turns), ts=_now(), role=role, text=text, is_probe=is_probe)
    session.turns.append(turn)
    session.covered_items.update(covered_items or [])
    return turn


def uncovered(session: Session) -> list[str]:
    return [row.id for row in session.checklist if row.id not in session.covered_items]


def save(session: Session) -> None:
    _write(session, os.replace)


def _write(session: Session, publish) -> None:
    path = session_path(session.id)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{session.id}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(session.model_dump_json(indent=2))
            f.flush()
            os.fsync(f.fileno())
        publish(tmp, path)
    except FileExistsError as e:
        raise SessionError(f"session {session.id} already exists; start again in a second") from e
    except OSError as e:
        raise SessionError(f"cannot save session {session.id}: {e}") from e
    finally:
        if tmp:
            # Best effort: a leftover hidden temp is harmless; a cleanup error must not undo a publish or hide its error.
            with contextlib.suppress(OSError):
                Path(tmp).unlink(missing_ok=True)


def load(session_id: str) -> Session:
    path = session_path(session_id)
    try:
        raw = path.read_bytes()
    except FileNotFoundError as e:
        raise SessionError(f"unknown session {session_id!r}") from e
    except OSError as e:
        raise SessionError(f"cannot read session {session_id}: {e}") from e
    try:
        session = Session.model_validate_json(raw)
    except ValidationError as e:
        raise SessionError(f"corrupt session file {path.name}: {e}") from e
    if session.id != session_id:
        raise SessionError(f"{path.name}: id {session.id!r} does not match {session_id!r}")
    return session
