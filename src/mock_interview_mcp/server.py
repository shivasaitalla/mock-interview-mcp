from datetime import datetime, timezone
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import session as store
from .questions import Dimension, load_question
from .rubric import rubric_markdown
from .scorecard import publish, render
from .scoring import DimensionScore, judge_prompts, normalise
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
- end_interview returns seven judge_prompts, one per dimension. Run each in a fresh subagent or session
  with no interviewer context; never grade them yourself in this conversation. Pass each JSON reply as
  the verdict to record_score with its dimension. If a verdict is rejected, have a fresh judge redo it.
  An identical resubmission is a no-op; a different one needs replace=true.
- When all seven are recorded, call get_scorecard. It refuses while any dimension is missing. Then call
  render_scorecard to write the offline HTML scorecard and give the candidate its path.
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
    with store.edit_session(session_id) as session:
        turn = store.append_turn(session, role, text, is_probe, covered_items)
    return {
        "turn_index": turn.index,
        "uncovered": store.uncovered(session),
        "covered_count": len(session.covered_items),
    }


@mcp.tool()
async def end_interview(session_id: str) -> dict[str, Any]:
    """End the interview. Returns the raw transcript, the uncovered checklist ids, the session file path,
    the length-normalised transcript and seven judge_prompts, one per dimension D1-D7. Run each prompt in a
    fresh subagent and pass its reply to record_score. Calling it again returns the same result."""
    # Built inside the transaction, so a content error that breaks the prompts leaves the session open.
    with store.edit_session(session_id) as session:
        if session.ended_at is None:
            session.ended_at = datetime.now(timezone.utc)
        return {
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


def main() -> None:
    mcp.run(transport="stdio")
