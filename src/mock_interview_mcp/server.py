from datetime import datetime, timezone
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import session as store
from .questions import load_question
from .rubric import rubric_markdown
from .session import Role

# FastMCP turns any exception a tool raises (QuestionError, SessionError, bad arguments) into an MCP tool error.
mcp = FastMCP("mock-interview")

BRIEF = """\
You are the interviewer in a {duration}-minute system design mock interview: {title}.

- Read the candidate the prompt, then let them drive. Ask one question at a time.
- interviewer_facts: disclose only when the candidate asks. Never volunteer them.
- The checklist and probes are for you, not the candidate. Do not read them out or hint at them.
- Call record_turn for every turn, yours and the candidate's, with the exact words said. Set is_probe
  when your turn asks one of the probes. Optionally pass covered_items: checklist ids the candidate
  has now addressed. Use the uncovered list it returns to choose your next question.
- Do not score or grade during the interview. When time is up or the candidate stops, call end_interview.
"""


@mcp.tool()
async def start_interview(question_id: str) -> dict[str, Any]:
    """Start a mock interview on a question. Returns the interviewer brief, the rubric, the prompt,
    interviewer facts, the coverage checklist and probes, and the session_id for later calls."""
    question = load_question(question_id)
    rubric = rubric_markdown()
    session = store.new_session(question)
    return {
        "session_id": session.id,
        "brief": BRIEF.format(duration=question.duration_minutes, title=question.title),
        "rubric_markdown": rubric,
        **question.interviewer_view(),
    }


@mcp.tool()
async def record_turn(
    session_id: str, role: Role, text: str, is_probe: bool, covered_items: list[str] | None = None
) -> dict[str, Any]:
    """Append one turn, verbatim, to the transcript. covered_items optionally names checklist ids the
    candidate has now addressed. Returns the turn index and the checklist ids still uncovered."""
    session = store.load(session_id)
    turn = store.append_turn(session, role, text, is_probe, covered_items)
    store.save(session)
    return {
        "turn_index": turn.index,
        "uncovered": store.uncovered(session),
        "covered_count": len(session.covered_items),
    }


@mcp.tool()
async def end_interview(session_id: str) -> dict[str, Any]:
    """End the interview and return the raw transcript, the uncovered checklist ids and the session file
    path. Calling it again returns the same result. Scoring is not implemented yet."""
    session = store.load(session_id)
    if session.ended_at is None:
        session.ended_at = datetime.now(timezone.utc)
        store.save(session)
    return {
        "session_id": session.id,
        "path": str(store.session_path(session.id).absolute()),
        "question_id": session.question_id,
        "started_at": session.started_at.isoformat(),
        "ended_at": session.ended_at.isoformat(),
        "turns": [turn.model_dump(mode="json") for turn in session.turns],
        "uncovered": store.uncovered(session),
        "note": "Scoring is not implemented yet.",
    }


def main() -> None:
    mcp.run(transport="stdio")
