import contextlib
import fcntl
import os
import re
import tempfile
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ValidationError

from .paths import sessions_dir
from .questions import _ID, ChecklistItem, Dimension, Question
from .scoring import DIMENSIONS, DimensionScore, Scorecard, ScoreError, level_estimate, validate_score

Role = Literal["interviewer", "candidate"]

# The id pattern alone keeps session files inside sessions/: no slashes, no leading hyphens, and the one
# possible dot sits between fixed digits. A same-second start gets the fractional form.
_SESSION_ID = re.compile(rf"{_ID.pattern}-\d{{8}}T\d{{6}}(?:\.\d{{6}})?Z")
# ponytail: a collision needs the same microsecond; 100 distinct ids is far past any real burst.
_ID_TRIES = 100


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
    # Absent from CR1 files, which load with no scores.
    scores: dict[Dimension, DimensionScore] = {}
    # The board's Mermaid, frozen by the first end_interview; None when nothing was drawn. D3 is graded on it alone.
    diagram: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def session_path(session_id: str) -> Path:
    if not _SESSION_ID.fullmatch(session_id):
        raise SessionError(
            f"invalid session id {session_id!r}: expected <question-id>-YYYYMMDDTHHMMSSZ or -YYYYMMDDTHHMMSS.ffffffZ"
        )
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
    # os.link publishes the finished temp file and fails if the id exists, so no empty file is ever visible.
    # A taken id moves on to a fractional one; started_at keeps the true start time.
    for k in range(_ID_TRIES):
        try:
            _write(session, os.link)
            return session
        except FileExistsError:
            session.id = f"{question.id}-{started + timedelta(microseconds=k):%Y%m%dT%H%M%S.%fZ}"
    raise SessionError(f"no free session id for {question.id} after {_ID_TRIES} tries; start again")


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


def record_score(session_id: str, dimension: Dimension, verdict: DimensionScore, replace: bool = False) -> DimensionScore:
    """Store one dimension's checked verdict. An equal retry succeeds; a different one needs replace."""
    if verdict.dimension != dimension:
        raise ScoreError(f"verdict is for {verdict.dimension}, not {dimension}")
    with edit_session(session_id) as session:
        if session.ended_at is None:
            raise SessionError(f"session {session_id} has not ended; call end_interview before scoring")
        prior = session.scores.get(dimension)
        try:
            checked = validate_score(session, verdict)
        except ScoreError:
            if prior is None or not _legacy_retry(session, verdict, prior):
                raise
            return prior  # An equal retry of a verdict stored before the answer key gained items.
        if prior is not None and _canonical(prior) == _canonical(checked):
            return prior  # An equal retry, in any item order, keeps the stored verdict and file.
        if prior is not None and not replace:
            raise SessionError(f"{dimension} already has a different verdict; pass replace=true to overwrite it")
        session.scores[dimension] = checked
    return checked


def _legacy_retry(session: Session, verdict: DimensionScore, prior: DimensionScore) -> bool:
    """Whether verdict repeats prior when checked against the items prior was graded on."""
    try:
        return _canonical(prior) == _canonical(validate_score(session, verdict, {i.item_id for i in prior.items}))
    except ScoreError:
        return False


def _canonical(score: DimensionScore) -> dict:
    # The judge may list items in any order, so compare them by id.
    return {**score.model_dump(exclude={"items"}), "items": {i.item_id: i for i in score.items}}


def scorecard(session: Session) -> Scorecard:
    missing = [d for d in DIMENSIONS if d not in session.scores]
    if missing:
        raise SessionError(f"session {session.id} is missing scores for {', '.join(missing)}")
    dimensions = {d: session.scores[d] for d in DIMENSIONS}
    return Scorecard(dimensions=dimensions, level_estimate=level_estimate(Scorecard(dimensions=dimensions)))


@contextlib.contextmanager
def _locked(session_id: str) -> Iterator[None]:
    # ponytail: POSIX advisory flock on a sidecar; msvcrt.locking if Windows is ever supported.
    # The sidecar is never deleted: a writer blocked on its descriptor would lock a file nobody else sees.
    lock = session_path(session_id).with_name(f".{session_id}.lock")
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        raise SessionError(f"cannot lock session {session_id}: {e}") from e
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def edit_session(session_id: str) -> Iterator[Session]:
    """Load, mutate and atomically save one session under its lock. Nothing is saved on error or no change."""
    load(session_id)  # An unknown id fails here, before it can leave a sidecar behind.
    with _locked(session_id):
        session = load(session_id)
        before = session.model_copy(deep=True)
        yield session
        if session != before:
            _write(session, os.replace)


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
    except FileExistsError:
        raise  # A taken id is new_session's to retry, not an I/O failure.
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
