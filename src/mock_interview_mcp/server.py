import asyncio
import contextlib
import os
import subprocess
import sys
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import anyio
from mcp.server.fastmcp import FastMCP

from . import session as store
from .questions import Dimension, load_question
from .rubric import rubric_markdown
from .scorecard import publish, render
from .scoring import DimensionScore, judge_prompts, normalise
from .session import Role

if TYPE_CHECKING:
    from .ui import LocalUI

# FastMCP turns any exception a tool raises (QuestionError, SessionError, bad arguments) into an MCP tool error.
mcp = FastMCP("mock-interview")

BRIEF = """\
You are the interviewer in a {duration}-minute system design mock interview: {title}.

- Read the candidate the prompt, then let them drive. Ask one question at a time.
- interviewer_facts: disclose only when the candidate asks. Never volunteer them.
- The checklist and probes are for you, not the candidate. Do not read them out or hint at them.
- Call record_turn for every turn, yours and the candidate's, with the exact words said. Record your own
  turn before you say it (with VoiceMode, before calling converse). Set is_probe when your turn asks
  one of the probes. Optionally pass covered_items: checklist ids the candidate
  has now addressed. Use the uncovered list it returns to choose your next question.
- With the browser call view, record_turn may also return check_in, a line the candidate was just shown because
  they went quiet while drawing, and diagram_questions about what their board leaves unclear. Follow up on the
  check-in, and fold each diagram question into the conversation when it fits, one at a time.
- Do not score or grade during the interview. When time is up or the candidate stops, call end_interview.
- end_interview returns seven judge_prompts, one per dimension. Run each in a fresh subagent or session
  with no interviewer context; never grade them yourself in this conversation. Pass each JSON reply as
  the verdict to record_score with its dimension. If a verdict is rejected, have a fresh judge redo it.
  An identical resubmission is a no-op; a different one needs replace=true.
- When all seven are recorded, call get_scorecard. It refuses while any dimension is missing. Then call
  render_scorecard to write the offline HTML scorecard and give the candidate its path.
"""

# The opt-in browser call view (MOCK_INTERVIEW_UI=1). None means stdio only: nothing listens.
_ui: "LocalUI | None" = None
_pulses: dict[str, asyncio.TimerHandle] = {}
# ponytail: VoiceMode's converse blocks and reports nothing, so the interviewer's speaking time is estimated
# from the words at about 150 per minute. Real amplitude needs TTS samples.
WORDS_PER_SECOND = 2.5
MAX_PULSE = 12


def pulse_seconds(text: str) -> float:
    return min(MAX_PULSE, max(1, len(text.split())) / WORDS_PER_SECOND)


def _speaking(session_id: str, state: str) -> None:
    _pulses.pop(session_id, None)
    assert _ui is not None
    _ui.live.interviewer(session_id, state == "start")  # the interviewer talking is not the candidate's silence
    _ui.publish(session_id, {"type": "speaking", "state": state})


def _turn_recorded(session_id: str, role: Role, text: str) -> None:
    """Pulse the interviewer's presence for an interviewer turn; any candidate turn stops it."""
    if _ui is None:
        return
    if handle := _pulses.get(session_id):
        handle.cancel()
    if role == "interviewer":
        _speaking(session_id, "start")
        _pulses[session_id] = asyncio.get_running_loop().call_later(
            pulse_seconds(text), _speaking, session_id, "stop"
        )
    else:
        _speaking(session_id, "stop")


def _open_browser(url: str) -> None:
    """Hand the one-use link to a browser: webbrowser.open tries each $BROWSER entry, then the OS default. A child
    process with both output streams discarded, so nothing a launcher prints reaches stdout (the MCP channel) or
    stderr (the host's log), either of which could carry the link; the link goes over stdin, not argv, so ps
    never shows it."""
    opener = "import sys, webbrowser; sys.exit(not webbrowser.open(sys.stdin.read()))"
    try:
        run = subprocess.run([sys.executable, "-I", "-c", opener], input=url, text=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        failed = run.returncode != 0
    except (OSError, subprocess.SubprocessError):
        failed = True
    if failed:  # nothing from the launcher or the exception: either may quote the link
        print("mock-interview: could not open the call view in a browser", file=sys.stderr)


@mcp.tool()
async def start_interview(question_id: str) -> dict[str, Any]:
    """Start a mock interview on a question. Returns the interviewer brief, the rubric, the prompt,
    interviewer facts, the coverage checklist and probes, and the session_id for later calls."""
    question = load_question(question_id)
    rubric = rubric_markdown()
    session = store.new_session(question)
    result = {
        "session_id": session.id,
        "brief": BRIEF.format(duration=question.duration_minutes, title=question.title),
        "rubric_markdown": rubric,
        **question.interviewer_view(),
    }
    if _ui is not None:
        # The browser gets the one-use link; the CLI only the clean address, which is useless without the cookie.
        await anyio.to_thread.run_sync(_open_browser, _ui.open_session(session.id))
        result["ui_url"] = f"{_ui.origin}/interviews/{session.id}"
    return result


@mcp.tool()
async def record_turn(
    session_id: str, role: Role, text: str, is_probe: bool, covered_items: list[str] | None = None
) -> dict[str, Any]:
    """Append one turn, verbatim, to the transcript. covered_items optionally names checklist ids the
    candidate has now addressed. Returns the turn index and the checklist ids still uncovered, and with the
    call view, once each, any check_in the candidate was shown and new diagram_questions about their board."""
    with contextlib.ExitStack() as commit:
        with store.edit_session(session_id) as session:
            turn = store.append_turn(session, role, text, is_probe, covered_items)
            if _ui is not None:
                # Held through the write and the take: Live.tick queues a check-in either before this turn commits,
                # and it is handed over now, or after, for the next turn. A refused or failed turn takes nothing.
                commit.enter_context(_ui.live.lock)
        feedback = _ui.live.take(session_id) if _ui is not None else {}
    _turn_recorded(session_id, role, text)  # after the write commits, so a refused turn shows nothing
    return {
        "turn_index": turn.index,
        "uncovered": store.uncovered(session),
        "covered_count": len(session.covered_items),
        **feedback,
    }


@mcp.tool()
async def end_interview(session_id: str) -> dict[str, Any]:
    """End the interview. Returns the raw transcript, the uncovered checklist ids, the session file path,
    the length-normalised transcript and seven judge_prompts, one per dimension D1-D7. Run each prompt in a
    fresh subagent and pass its reply to record_score. Calling it again returns the same result."""
    # Built inside the transaction, so a content error that breaks the prompts leaves the session open.
    # The session lock also orders the freeze against scene acceptance: a scene is in the frozen diagram or refused.
    with store.edit_session(session_id) as session:
        if session.ended_at is None:
            graph = _ui.live.freeze(session_id) if _ui is not None else None
            session.diagram = graph.mermaid() if graph is not None else None
            session.ended_at = datetime.now(timezone.utc)
        result = {
            "session_id": session.id,
            "path": str(store.session_path(session.id).absolute()),
            "question_id": session.question_id,
            "started_at": session.started_at.isoformat(),
            "ended_at": session.ended_at.isoformat(),
            "turns": [turn.model_dump(mode="json") for turn in session.turns],
            "uncovered": store.uncovered(session),
            "normalised_transcript": normalise(session).model_dump(mode="json"),
            "judge_prompts": judge_prompts(session, load_question(session.question_id), rubric_markdown()),
        }
    if _ui is not None:
        _ui.live.end(session_id)  # stops its timers: no more check-ins, no more scenes
        _turn_recorded(session_id, "candidate", "")  # cancels any pulse and stops the orb
        _ui.publish(session_id, {"type": "ended"})
    return result


@mcp.tool()
async def record_score(
    session_id: str, dimension: Dimension, verdict: DimensionScore, replace: bool = False
) -> dict[str, Any]:
    """Record one dimension's judge verdict after end_interview. The verdict is checked against the transcript
    and answer key; the stored verdict is returned. An identical retry succeeds; a different verdict for an
    already scored dimension is refused unless replace is true."""
    return store.record_score(session_id, dimension, verdict, replace).model_dump(mode="json")


@mcp.tool()
async def get_scorecard(session_id: str) -> dict[str, Any]:
    """Return all seven dimension scores, the not-addressed count and a level estimate with its evidence.
    Refuses, naming them, while any dimension is unscored. There is no composite score."""
    return store.scorecard(store.load(session_id)).model_dump(mode="json")


@mcp.tool()
async def render_scorecard(session_id: str) -> dict[str, Any]:
    """Write the offline HTML scorecard beside the session file, as sessions/<session_id>.html, and return its
    absolute path. Refuses, naming them, while any dimension is unscored. Calling it again rewrites the file."""
    session = store.load(session_id)
    store.scorecard(session)  # name missing scores first, as get_scorecard does, before the question is loaded
    path = store.session_path(session_id).with_name(f"{session_id}.html")
    publish(path, render(session, load_question(session.question_id)))
    return {"path": str(path.absolute())}


def _start_ui() -> "LocalUI | None":
    if os.environ.get("MOCK_INTERVIEW_UI") != "1":
        return None
    try:
        import websockets  # noqa: F401  the one package the ui extra adds; mcp already brings the rest

        from .ui import LocalUI
    except ImportError as e:
        raise SystemExit(f"MOCK_INTERVIEW_UI=1 needs the ui extra: run `uv sync --locked --extra ui` ({e})")
    ui = LocalUI()
    host, port = os.environ.get("MOCK_INTERVIEW_UI_HOST", "127.0.0.1"), os.environ.get("MOCK_INTERVIEW_UI_PORT", "0")
    try:
        ui.start(host, int(port))
    except ValueError as e:
        raise SystemExit(f"MOCK_INTERVIEW_UI_HOST / MOCK_INTERVIEW_UI_PORT: {e}")
    except (OSError, RuntimeError) as e:  # a busy or privileged port, or a listener that never came up
        raise SystemExit(f"could not start the interview UI on {host}:{port}; pick another MOCK_INTERVIEW_UI_PORT, "
                         f"or 0 for any free port: {e}")
    return ui


def main() -> None:
    global _ui
    _ui = _start_ui()  # the listener lives exactly as long as the MCP process
    try:
        mcp.run(transport="stdio")
    finally:
        if _ui is not None:
            _ui.close()
