import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO = Path(__file__).resolve().parents[1]
SCRIPT = Path(sys.executable).with_name("mock-interview-mcp")
TIMEOUT = 30


def content_root(tmp_path):
    shutil.copytree(REPO / "questions", tmp_path / "questions")
    shutil.copytree(REPO / "rubric", tmp_path / "rubric")
    return tmp_path


def run(root, body):
    """Spawn the installed console script over stdio, run body(session), shut it down."""

    async def main():
        params = StdioServerParameters(command=str(SCRIPT), env={"MOCK_INTERVIEW_CONTENT_ROOT": str(root)})
        with anyio.fail_after(TIMEOUT):
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                return await body(session)

    return anyio.run(main)


def ok(result):
    assert not result.isError, result.content
    assert json.loads(result.content[0].text) == result.structuredContent
    return result.structuredContent


def error_text(result):
    assert result.isError
    return result.content[0].text


def test_stdio_interview_lifecycle(tmp_path):
    root = content_root(tmp_path)
    rubric = (REPO / "rubric" / "system-design.md").read_bytes().decode("utf-8")
    probe = "How do you generate IDs?\n  Walk me through collisions.  "

    async def first(s):
        tools = (await s.list_tools()).tools
        assert sorted(t.name for t in tools) == ["end_interview", "record_turn", "start_interview"]
        record = next(t for t in tools if t.name == "record_turn")
        assert "covered_items" not in record.inputSchema.get("required", [])

        start = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))
        assert set(start) == {
            "session_id", "brief", "rubric_markdown",
            "prompt", "duration_minutes", "interviewer_facts", "checklist", "probes",
        }
        assert start["rubric_markdown"] == rubric
        assert start["duration_minutes"] == 40
        assert start["interviewer_facts"]["writes_per_second"] == 100
        assert start["interviewer_facts"]["read_write_ratio"] == "1000:1"
        assert "disclose only when the candidate asks" in start["brief"]
        assert len(start["checklist"]) == 37
        assert set(start["checklist"][0]) == {"id", "item", "level", "kind"}
        for hidden in ("acceptable_families", "weak_answer", "staff_signal", "failure_modes"):
            assert hidden not in json.dumps(start)
        sid = start["session_id"]
        assert (root / "sessions" / f"{sid}.json").is_file()

        ids = [row["id"] for row in start["checklist"]]
        t0 = ok(await s.call_tool("record_turn", {
            "session_id": sid, "role": "interviewer", "text": probe, "is_probe": True,
        }))
        assert t0 == {"turn_index": 0, "uncovered": ids, "covered_count": 0}
        t1 = ok(await s.call_tool("record_turn", {
            "session_id": sid, "role": "candidate", "text": "Base62 of a counter.", "is_probe": False,
            "covered_items": [ids[1], ids[0]],
        }))
        assert t1 == {"turn_index": 1, "uncovered": ids[2:], "covered_count": 2}
        return sid, ids

    sid, ids = run(root, first)
    path = root / "sessions" / f"{sid}.json"

    async def second(s):  # a fresh server process: the transcript came from disk
        end = ok(await s.call_tool("end_interview", {"session_id": sid}))
        saved = path.read_bytes()
        again = ok(await s.call_tool("end_interview", {"session_id": sid}))
        assert path.read_bytes() == saved
        return end, again

    end, again = run(root, second)
    assert set(end) == {
        "session_id", "path", "question_id", "started_at", "ended_at", "turns", "uncovered", "note",
    }
    assert end["session_id"] == sid and end["question_id"] == "url-shortener"
    assert end["path"] == str(path) and Path(end["path"]).is_absolute()
    assert [(t["index"], t["role"], t["text"], t["is_probe"]) for t in end["turns"]] == [
        (0, "interviewer", probe, True),
        (1, "candidate", "Base62 of a counter.", False),
    ]
    assert end["uncovered"] == ids[2:]
    assert end["note"] == "Scoring is not implemented yet."
    assert datetime.fromisoformat(end["ended_at"]) >= datetime.fromisoformat(end["started_at"])
    assert again == end
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["ended_at"] is not None and len(persisted["turns"]) == 2


def test_stdio_tool_errors_preserve_data(tmp_path):
    root = content_root(tmp_path)

    async def body(s):
        assert "url-shortener" in error_text(await s.call_tool("start_interview", {"question_id": "nope"}))
        assert "unknown session" in error_text(
            await s.call_tool("end_interview", {"session_id": "url-shortener-20000101T000000Z"})
        )

        sid = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))["session_id"]
        path = root / "sessions" / f"{sid}.json"
        turn = {"session_id": sid, "role": "candidate", "text": "hi", "is_probe": False}
        ok(await s.call_tool("record_turn", turn))
        before = path.read_bytes()

        error_text(await s.call_tool("record_turn", {**turn, "role": "judge"}))
        error_text(await s.call_tool("record_turn", {"session_id": sid, "role": "candidate"}))
        mixed = error_text(await s.call_tool("record_turn", {**turn, "covered_items": ["scoping_questions.1", "bogus"]}))
        assert "bogus" in mixed
        assert path.read_bytes() == before

        ok(await s.call_tool("end_interview", {"session_id": sid}))
        ended = path.read_bytes()
        assert "ended" in error_text(await s.call_tool("record_turn", turn))
        assert path.read_bytes() == ended

    run(root, body)
