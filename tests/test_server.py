import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mock_interview_mcp.questions import load_question
from mock_interview_mcp.rubric import rubric_markdown
from mock_interview_mcp.scorecard import render
from mock_interview_mcp.scoring import judge_prompts, normalise
from mock_interview_mcp.session import Session

REPO = Path(__file__).resolve().parents[1]
SCRIPT = Path(sys.executable).with_name("mock-interview-mcp")
FIXTURES = REPO / "tests" / "fixtures" / "transcripts"
TIMEOUT = 30
DIMS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7"]
# The only numbers a scoring result may carry: positions and counts, never a score.
NUMERIC_KEYS = {"index", "turn_index", "interviewer", "candidate", "not_addressed_count"}
COMPOSITE_WORDS = ("composite", "total", "overall", "average", "mean", "weight", "sum")


def content_root(tmp_path):
    shutil.copytree(REPO / "questions", tmp_path / "questions")
    shutil.copytree(REPO / "rubric", tmp_path / "rubric")
    return tmp_path


# Runs the server as an install without the `ui` extra would: mcp itself needs starlette and uvicorn,
# so websockets is the one package the extra adds.
WITHOUT_UI = (
    "import sys\n"
    "sys.modules['websockets'] = None\n"
    "from mock_interview_mcp.server import main\n"
    "main()\n"
)


def run(root, body, env=None, command=None):
    """Spawn the server over stdio, run body(session), shut it down. Anything but JSON-RPC on stdout fails."""
    command = command or [str(SCRIPT)]
    stray = []

    async def handler(message):
        if isinstance(message, Exception):
            stray.append(message)

    async def main():
        params = StdioServerParameters(
            command=command[0], args=command[1:], env={"MOCK_INTERVIEW_CONTENT_ROOT": str(root), **(env or {})}
        )
        with anyio.fail_after(TIMEOUT):
            async with stdio_client(params) as (read, write), ClientSession(read, write, message_handler=handler) as s:
                await s.initialize()
                return await body(s)

    result = anyio.run(main)
    assert not stray, stray
    return result


def ok(result):
    assert not result.isError, result.content
    assert json.loads(result.content[0].text) == result.structuredContent
    return result.structuredContent


def error_text(result):
    assert result.isError
    return result.content[0].text


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def shifted(verdict, n):
    """The verdict with every evidence span moved n turns later."""
    v = json.loads(json.dumps(verdict))
    for span in [*v["evidence"], *(s for item in v["items"] for s in item["evidence"])]:
        span["turn_index"] += n
    return v


def assert_no_composite(value, key=None):
    if isinstance(value, dict):
        for k, v in value.items():
            assert not any(w in k.lower() for w in COMPOSITE_WORDS), k
            assert_no_composite(v, k)
    elif isinstance(value, list):
        for v in value:
            assert_no_composite(v, key)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        assert key in NUMERIC_KEYS, (key, value)


async def record_turns(s, sid, turns):
    for t in turns:
        ok(await s.call_tool("record_turn", {"session_id": sid, "is_probe": False, **t}))


def test_stdio_interview_lifecycle(tmp_path):
    root = content_root(tmp_path)
    rubric = (REPO / "rubric" / "system-design.md").read_bytes().decode("utf-8")
    probe = "How do you generate IDs?\n  Walk me through collisions.  "
    strong = fixture("strong")

    async def first(s):
        tools = (await s.list_tools()).tools
        assert sorted(t.name for t in tools) == [
            "end_interview", "get_scorecard", "record_score", "record_turn", "render_scorecard", "start_interview",
        ]
        record = next(t for t in tools if t.name == "record_turn")
        assert "covered_items" not in record.inputSchema.get("required", [])
        score_tool = next(t for t in tools if t.name == "record_score")
        assert sorted(score_tool.inputSchema["required"]) == ["dimension", "session_id", "verdict"]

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
        for phrase in ("judge_prompts", "fresh subagent", "record_score", "replace", "get_scorecard", "render_scorecard"):
            assert phrase in start["brief"]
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
        await record_turns(s, sid, strong["turns"])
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
        "session_id", "path", "question_id", "started_at", "ended_at", "turns", "uncovered",
        "normalised_transcript", "judge_prompts",
    }
    assert end["session_id"] == sid and end["question_id"] == "url-shortener"
    assert end["path"] == str(path) and Path(end["path"]).is_absolute()
    assert [(t["index"], t["role"], t["text"], t["is_probe"]) for t in end["turns"][:2]] == [
        (0, "interviewer", probe, True),
        (1, "candidate", "Base62 of a counter.", False),
    ]
    assert [t["text"] for t in end["turns"][2:]] == [t["text"] for t in strong["turns"]]
    assert end["uncovered"] == ids[2:]
    assert datetime.fromisoformat(end["ended_at"]) >= datetime.fromisoformat(end["started_at"])
    assert again == end
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["ended_at"] is not None and len(persisted["turns"]) == 2 + len(strong["turns"])

    # The prompts and transcript are rebuilt from the saved session, the question and the rubric.
    session = Session.model_validate_json(path.read_bytes())
    assert end["judge_prompts"] == judge_prompts(session, load_question("url-shortener"), rubric_markdown())
    assert list(end["judge_prompts"]) == DIMS
    assert end["normalised_transcript"] == normalise(session).model_dump(mode="json")
    assert set(end["normalised_transcript"]["word_counts"]) == {"interviewer", "candidate"}

    verdicts = [shifted(v, 2) for v in strong["verdicts"]]

    async def third(s):  # score in yet another process, one submission per dimension
        assert "missing scores for " + ", ".join(DIMS) in error_text(
            await s.call_tool("get_scorecard", {"session_id": sid})
        )
        stored = {}
        for v in verdicts[:6]:
            stored[v["dimension"]] = ok(await s.call_tool("record_score", {
                "session_id": sid, "dimension": v["dimension"], "verdict": v,
            }))
        assert "missing scores for D7" in error_text(await s.call_tool("get_scorecard", {"session_id": sid}))
        last = {"session_id": sid, "dimension": "D7", "verdict": verdicts[6]}
        stored["D7"] = ok(await s.call_tool("record_score", last))
        saved = path.read_bytes()
        assert ok(await s.call_tool("record_score", last)) == stored["D7"]  # an identical retry
        assert path.read_bytes() == saved
        card = ok(await s.call_tool("get_scorecard", {"session_id": sid}))

        changed = {**verdicts[6], "rationale": "second opinion"}
        assert "replace" in error_text(await s.call_tool("record_score", {**last, "verdict": changed}))
        assert path.read_bytes() == saved
        replaced = ok(await s.call_tool("record_score", {**last, "verdict": changed, "replace": True}))
        after = ok(await s.call_tool("get_scorecard", {"session_id": sid}))
        return stored, card, replaced, after

    stored, card, replaced, after = run(root, third)
    assert list(card["dimensions"]) == DIMS
    assert card["dimensions"] == stored
    assert [card["dimensions"][d]["level"] for d in DIMS] == [v["level"] for v in strong["verdicts"]]
    assert card["level_estimate"]["level"] == strong["expected_level"]
    assert card["not_addressed_count"] == sum(
        i["status"] == "not_addressed" for v in strong["verdicts"] for i in v["items"]
    )
    assert replaced["rationale"] == "second opinion"
    assert after["dimensions"]["D7"] == replaced
    assert {d: after["dimensions"][d] for d in DIMS[:6]} == {d: card["dimensions"][d] for d in DIMS[:6]}
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert list(saved["scores"]) == DIMS


def test_scoring_tools_return_no_composite(tmp_path):
    root = content_root(tmp_path)
    weak = fixture("weak")

    async def body(s):
        sid = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))["session_id"]
        await record_turns(s, sid, weak["turns"])
        results = [ok(await s.call_tool("end_interview", {"session_id": sid}))]
        for v in weak["verdicts"]:
            results.append(ok(await s.call_tool("record_score", {
                "session_id": sid, "dimension": v["dimension"], "verdict": v,
            })))
        results.append(ok(await s.call_tool("get_scorecard", {"session_id": sid})))
        return results

    results = run(root, body)
    assert len(results) == 9
    for result in results:
        assert_no_composite(result)
    assert set(results[-1]) == {"dimensions", "level_estimate", "not_addressed_count"}
    assert results[-1]["level_estimate"]["level"] == weak["expected_level"]


def test_stdio_tool_errors_preserve_data(tmp_path):
    root = content_root(tmp_path)

    async def body(s):
        assert "url-shortener" in error_text(await s.call_tool("start_interview", {"question_id": "nope"}))
        missing = "url-shortener-20000101T000000Z"
        for tool in ("end_interview", "get_scorecard"):
            assert "unknown session" in error_text(await s.call_tool(tool, {"session_id": missing}))

        sid = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))["session_id"]
        path = root / "sessions" / f"{sid}.json"
        turn = {"session_id": sid, "role": "candidate", "text": "hi", "is_probe": False}
        ok(await s.call_tool("record_turn", turn))
        before = path.read_bytes()

        error_text(await s.call_tool("record_turn", {**turn, "role": "judge"}))
        error_text(await s.call_tool("record_turn", {"session_id": sid, "role": "candidate"}))
        mixed = error_text(await s.call_tool("record_turn", {**turn, "covered_items": ["scoping_questions.1", "bogus"]}))
        assert "bogus" in mixed
        abstain = {"session_id": sid, "dimension": "D7", "verdict": {"dimension": "D7", "level": None}}
        assert "not ended" in error_text(await s.call_tool("record_score", abstain))
        assert path.read_bytes() == before

        # A failed prompt build leaves the session open.
        rubric = root / "rubric" / "system-design.md"
        good = rubric.read_bytes()
        rubric.write_bytes(good.replace(b"## The calibration rule", b"## Calibration"))
        assert "calibration rule" in error_text(await s.call_tool("end_interview", {"session_id": sid}))
        assert path.read_bytes() == before
        rubric.write_bytes(good)

        ok(await s.call_tool("end_interview", {"session_id": sid}))
        ended = path.read_bytes()
        assert "ended" in error_text(await s.call_tool("record_turn", turn))
        assert "not D6" in error_text(await s.call_tool("record_score", {**abstain, "dimension": "D6"}))
        bogus = {**abstain["verdict"], "items": [{"item_id": "bogus", "status": "not_addressed"}]}
        assert "unknown ids: bogus" in error_text(await s.call_tool("record_score", {**abstain, "verdict": bogus}))
        quote = {**abstain["verdict"], "level": "L2", "evidence": [{"turn_index": 0, "quote": "not said"}]}
        assert "not found" in error_text(await s.call_tool("record_score", {**abstain, "verdict": quote}))
        error_text(await s.call_tool("record_score", {**abstain, "verdict": {"dimension": "D7", "level": "L9"}}))
        assert "missing scores for D1" in error_text(await s.call_tool("get_scorecard", {"session_id": sid}))
        assert path.read_bytes() == ended

        ok(await s.call_tool("record_score", abstain))
        scored = path.read_bytes()
        conflict = {**abstain, "verdict": {**abstain["verdict"], "rationale": "changed"}}
        assert "replace" in error_text(await s.call_tool("record_score", conflict))
        assert "missing scores for D1, D2, D3, D4, D5, D6" in error_text(
            await s.call_tool("get_scorecard", {"session_id": sid})
        )
        assert path.read_bytes() == scored

    run(root, body)


def test_render_scorecard_rejects_missing_dimensions(tmp_path, monkeypatch):
    root = content_root(tmp_path)
    mid = fixture("mid")

    async def body(s):
        assert "unknown session" in error_text(
            await s.call_tool("render_scorecard", {"session_id": "url-shortener-20000101T000000Z"})
        )
        sid = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))["session_id"]
        await record_turns(s, sid, mid["turns"])
        ok(await s.call_tool("end_interview", {"session_id": sid}))
        for v in mid["verdicts"][:6]:
            ok(await s.call_tool("record_score", {"session_id": sid, "dimension": v["dimension"], "verdict": v}))
        html = root / "sessions" / f"{sid}.html"
        assert "missing scores for D7" in error_text(await s.call_tool("render_scorecard", {"session_id": sid}))
        assert not html.exists()
        yaml = root / "questions" / "url-shortener.yaml"
        yaml.rename(yaml.with_suffix(".bak"))  # missing scores are reported before the question is needed
        assert "missing scores for D7" in error_text(await s.call_tool("render_scorecard", {"session_id": sid}))
        yaml.with_suffix(".bak").rename(yaml)

        last = mid["verdicts"][6]
        ok(await s.call_tool("record_score", {"session_id": sid, "dimension": "D7", "verdict": last}))
        saved = (root / "sessions" / f"{sid}.json").read_bytes()
        html.mkdir()  # An I/O failure is reported, and leaves the session and no temp file behind.
        assert "cannot write scorecard" in error_text(await s.call_tool("render_scorecard", {"session_id": sid}))
        html.rmdir()
        first = ok(await s.call_tool("render_scorecard", {"session_id": sid}))
        second = ok(await s.call_tool("render_scorecard", {"session_id": sid}))  # rewrites in place
        assert (root / "sessions" / f"{sid}.json").read_bytes() == saved
        return sid, first, second

    sid, first, second = run(root, body)
    html = root / "sessions" / f"{sid}.html"
    assert first == second == {"path": str(html)}
    assert Path(first["path"]).is_absolute()
    assert sorted(p.name for p in html.parent.iterdir()) == sorted([f"{sid}.json", f"{sid}.html", f".{sid}.lock"])
    assert_no_composite(first)
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(root))
    session = Session.model_validate_json((root / "sessions" / f"{sid}.json").read_bytes())
    assert html.read_bytes().decode("utf-8") == render(session, load_question("url-shortener"))


def test_stdio_works_without_ui_extra(tmp_path):
    root = content_root(tmp_path)

    async def body(s):
        start = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))
        assert "ui_url" not in start
        sid = start["session_id"]
        ok(await s.call_tool("record_turn", {"session_id": sid, "role": "interviewer", "text": "Hi.", "is_probe": False}))
        ok(await s.call_tool("record_turn", {"session_id": sid, "role": "candidate", "text": "Hello.", "is_probe": False}))
        assert len(ok(await s.call_tool("end_interview", {"session_id": sid}))["judge_prompts"]) == 7

    run(root, body, command=[sys.executable, "-c", WITHOUT_UI])

    # Opting in without the extra fails at launch, naming the fix, and writes nothing to the stdio channel.
    env = {"PATH": os.environ["PATH"], "MOCK_INTERVIEW_CONTENT_ROOT": str(root), "MOCK_INTERVIEW_UI": "1"}
    p = subprocess.run([sys.executable, "-c", WITHOUT_UI], env=env, input="", capture_output=True, text=True, timeout=TIMEOUT)
    assert p.returncode != 0 and p.stdout == ""
    assert "--extra ui" in p.stderr, p.stderr


def _script(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


URL = "http://127.0.0.1:1/interviews/x?token=SECRET_PLACEHOLDER"


def test_browser_opener_falls_back_past_a_failing_launcher(tmp_path, monkeypatch, capfd):
    """Each BROWSER entry is tried in turn, so a failing first launcher still lets the second open the link.
    Both echo the link; none of it reaches MCP stdout (the JSON-RPC channel) or stderr (the host's log)."""
    from mock_interview_mcp.server import _open_browser

    opened = tmp_path / "opened"
    broken = _script(tmp_path / "broken", 'echo "$1"\necho "cannot open $1" >&2\nexit 1\n')
    works = _script(tmp_path / "works", f'echo "$1"\necho "opening $1" >&2\nprintf %s "$1" > "{opened}"\n')
    monkeypatch.setenv("BROWSER", os.pathsep.join([broken, works]))
    _open_browser(URL)
    out, err = capfd.readouterr()
    assert opened.read_text() == URL
    assert (out, err) == ("", "")


def test_browser_opener_failure_names_no_link(tmp_path, monkeypatch, capfd):
    """Every browser failing. Simulated by the opener's interpreter, so the OS default browser is never launched:
    what it prints is dropped, and MCP stderr gets one generic line."""
    from mock_interview_mcp import server

    fails = _script(tmp_path / "python", 'url=$(cat)\necho "$url"\necho "no browser for $url" >&2\nexit 1\n')
    monkeypatch.setattr(server.sys, "executable", fails)
    server._open_browser(URL)
    out, err = capfd.readouterr()
    assert (out, err) == ("", "mock-interview: could not open the call view in a browser\n")
