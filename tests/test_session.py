import errno
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import anyio
import pytest
import yaml

from mock_interview_mcp import server
from mock_interview_mcp import session as store
from mock_interview_mcp.questions import load_question
from mock_interview_mcp.scoring import DimensionScore, ScoreError, validate_score
from mock_interview_mcp.session import (
    SessionError,
    append_turn,
    edit_session,
    load,
    new_session,
    record_score,
    save,
    scorecard,
    session_path,
    uncovered,
)

REAL = Path(__file__).resolve().parents[1] / "questions" / "url-shortener.yaml"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "transcripts"
FIXED = datetime(2027, 1, 1, 8, 31, 4, 123456, tzinfo=timezone.utc)
DIMS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "questions").mkdir()
    shutil.copy(REAL, tmp_path / "questions" / REAL.name)
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))
    return tmp_path


def sessions(root):
    # Lock sidecars persist by design; anything else left behind is a leak.
    return sorted(p.name for p in (root / "sessions").iterdir() if not p.name.endswith(".lock"))


def fixture_session(name="mid"):
    """A saved, not yet ended session holding a fixture transcript, and the fixture's seven verdicts."""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    s = new_session(load_question("url-shortener"))
    for t in data["turns"]:
        append_turn(s, t["role"], t["text"], t["is_probe"], None)
    save(s)
    return s, {v["dimension"]: DimensionScore.model_validate(v) for v in data["verdicts"]}


def end(session_id):
    with edit_session(session_id) as s:
        s.ended_at = datetime.now(timezone.utc)


def test_session_append_reload_and_uncovered(root):
    q = load_question("url-shortener")
    ids = [row.id for row in q.checklist()]
    s = new_session(q)
    assert s.id.startswith("url-shortener-") and s.question_id == "url-shortener"
    assert s.started_at.tzinfo is not None and s.ended_at is None
    assert s.turns == [] and s.covered_items == set()
    assert session_path(s.id) == root / "sessions" / f"{s.id}.json"
    assert session_path(s.id).is_file()

    # Editing the question after start does not change the saved snapshot.
    data = yaml.safe_load(REAL.read_text(encoding="utf-8"))
    data["scoping_questions"] = data["scoping_questions"][:1]
    (root / "questions" / REAL.name).write_text(yaml.safe_dump(data), encoding="utf-8")
    assert len(load_question("url-shortener").checklist()) < len(ids)

    raw = "  Let's scope it:\n  reads vs writes?  "
    t0 = append_turn(s, "interviewer", raw, True, None)
    t1 = append_turn(s, "candidate", "ok", False, [ids[2], ids[0], ids[2]])
    t2 = append_turn(s, "candidate", "more", False, [ids[0]])
    assert [t0.index, t1.index, t2.index] == [0, 1, 2]
    assert t0.ts.tzinfo is not None
    save(s)

    back = load(s.id)
    assert back == s
    assert [row.id for row in back.checklist] == ids
    assert back.turns[0].text == raw and back.turns[0].is_probe is True
    assert [t.role for t in back.turns] == ["interviewer", "candidate", "candidate"]
    assert back.covered_items == {ids[0], ids[2]}
    assert uncovered(back) == [ids[1]] + ids[3:]


def test_unknown_or_ended_turn_leaves_state_intact(root):
    s = new_session(load_question("url-shortener"))
    known = s.checklist[0].id
    append_turn(s, "candidate", "first", False, [known])
    save(s)
    before_file = session_path(s.id).read_bytes()
    before = s.model_copy(deep=True)

    with pytest.raises(SessionError, match="nope"):
        append_turn(s, "candidate", "bad", False, [known, "nope"])
    assert s == before

    s.ended_at = datetime.now(timezone.utc)
    ended = s.model_copy(deep=True)
    with pytest.raises(SessionError, match="ended"):
        append_turn(s, "candidate", "late", False, None)
    assert s == ended
    assert session_path(s.id).read_bytes() == before_file


def test_bad_session_file_or_id(root):
    s = new_session(load_question("url-shortener"))
    with pytest.raises(SessionError, match="unknown session"):
        load("url-shortener-20000101T000000Z")

    for bad in ["../etc/passwd", "url-shortener", "url-shortener-20270101T083104Z/../x", "URL-20270101T083104Z", ""]:
        with pytest.raises(SessionError, match="invalid session id"):
            load(bad)
        with pytest.raises(SessionError, match="invalid session id"):
            session_path(bad)

    path = session_path(s.id)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(SessionError, match="corrupt"):
        load(s.id)
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(SessionError, match="corrupt"):
        load(s.id)

    other = "url-shortener-20000101T000000Z"
    path.write_text(json.dumps({**json.loads(s.model_dump_json()), "id": other}), encoding="utf-8")
    with pytest.raises(SessionError, match="does not match"):
        load(s.id)


def test_same_second_starts_use_unique_fractional_ids(root, monkeypatch):
    monkeypatch.setattr(store, "_now", lambda: FIXED)
    q = load_question("url-shortener")
    started = [new_session(q) for _ in range(3)]
    assert [s.id for s in started] == [
        "url-shortener-20270101T083104Z",
        "url-shortener-20270101T083104.123456Z",
        "url-shortener-20270101T083104.123457Z",
    ]
    assert all(s.started_at == FIXED for s in started)
    assert sessions(root) == sorted(f"{s.id}.json" for s in started)
    for s in started:
        assert load(s.id) == s

    for bad in ["url-shortener-20270101T083104.Z", "url-shortener-20270101T083104.1234567Z", "url-shortener-20270101T083104.12345/Z"]:
        with pytest.raises(SessionError, match="invalid session id"):
            session_path(bad)

    # Only a collision moves on to the next id; any other link error is reported and nothing is published.
    def full(src, dst):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(store.os, "link", full)
    with pytest.raises(SessionError, match="disk full"):
        new_session(q)
    assert sessions(root) == sorted(f"{s.id}.json" for s in started)


def test_cr1_session_loads(root):
    s = new_session(load_question("url-shortener"))
    append_turn(s, "candidate", "  verbatim\n words ", False, [s.checklist[0].id])
    raw = json.loads(s.model_dump_json())
    del raw["scores"]
    session_path(s.id).write_text(json.dumps(raw), encoding="utf-8")

    assert load(s.id).scores == {}
    end(s.id)
    back = load(s.id)
    assert back.ended_at is not None and back.scores == {}
    assert back.checklist == s.checklist and back.covered_items == {s.checklist[0].id}
    assert [t.text for t in back.turns] == ["  verbatim\n words "]


def test_seven_concurrent_scores_persist(root):
    s, verdicts = fixture_session()
    end(s.id)
    # Separate processes, each widening its load-to-save window, so an unlocked update would drop the others.
    code = (
        "import sys, time\n"
        "from mock_interview_mcp import session\n"
        "from mock_interview_mcp.scoring import DimensionScore\n"
        "check = session.validate_score\n"
        "def slow(s, v):\n"
        "    time.sleep(0.2)\n"
        "    return check(s, v)\n"
        "session.validate_score = slow\n"
        "v = DimensionScore.model_validate_json(sys.stdin.read())\n"
        "session.record_score(sys.argv[1], v.dimension, v)\n"
    )
    env = {**os.environ, "MOCK_INTERVIEW_CONTENT_ROOT": str(root)}
    procs = [
        subprocess.Popen([sys.executable, "-c", code, s.id], stdin=subprocess.PIPE, env=env) for _ in verdicts
    ]
    for p, v in zip(procs, verdicts.values()):
        p.stdin.write(v.model_dump_json().encode())
        p.stdin.close()
    assert [p.wait(timeout=60) for p in procs] == [0] * 7

    back = load(s.id)
    assert sorted(back.scores) == DIMS
    assert all(back.scores[d] == validate_score(back, v) for d, v in verdicts.items())
    card = scorecard(back)
    assert list(card.dimensions) == DIMS and card.level_estimate is not None
    # The sidecar stays: deleting it while another writer holds a descriptor would split the lock.
    assert (root / "sessions" / f".{s.id}.lock").is_file()
    assert sessions(root) == [f"{s.id}.json"]


def test_score_retry_and_replace(root, monkeypatch):
    s, verdicts = fixture_session()
    path = session_path(s.id)

    def untouched():
        return path.stat().st_ino, path.read_bytes()

    before = untouched()
    with pytest.raises(SessionError, match="has not ended"):
        record_score(s.id, "D1", verdicts["D1"])
    assert untouched() == before
    end(s.id)

    d1 = record_score(s.id, "D1", verdicts["D1"])
    assert d1 == validate_score(load(s.id), verdicts["D1"])
    record_score(s.id, "D7", verdicts["D7"])
    with pytest.raises(SessionError, match=r"missing scores for D2, D3, D4, D5, D6$"):
        scorecard(load(s.id))

    # An equal retry, even one carrying a judge-sent `volunteered`, succeeds without republishing the file.
    before = untouched()
    noisy = verdicts["D1"].model_copy(
        update={"items": [i.model_copy(update={"volunteered": True}) for i in verdicts["D1"].items]}
    )
    assert record_score(s.id, "D1", noisy) == d1
    assert untouched() == before
    # Items may come in any order; an equal retry keeps the stored order.
    reordered = verdicts["D1"].model_copy(update={"items": verdicts["D1"].items[::-1]})
    assert record_score(s.id, "D1", reordered) == d1
    assert untouched() == before

    changed = verdicts["D1"].model_copy(update={"rationale": "a second opinion"})
    with pytest.raises(SessionError, match="replace"):
        record_score(s.id, "D1", changed)
    with pytest.raises(ScoreError, match="for D1, not D2"):
        record_score(s.id, "D2", verdicts["D1"])
    with pytest.raises(ScoreError):
        record_score(s.id, "D2", verdicts["D2"].model_copy(update={"items": []}))
    graded = [verdicts["D2"].items[0].model_copy(update={"status": "not_addressed", "correct": True}),
              *verdicts["D2"].items[1:]]  # fmt: skip
    with pytest.raises(ScoreError, match="not_addressed"):
        record_score(s.id, "D2", verdicts["D2"].model_copy(update={"items": graded}))
    with pytest.raises(RuntimeError):
        with edit_session(s.id) as doomed:
            doomed.scores.clear()
            raise RuntimeError("abandoned edit")
    assert untouched() == before

    def boom(src, dst):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(store.os, "replace", boom)
        with pytest.raises(SessionError, match="disk full"):
            record_score(s.id, "D1", changed, replace=True)
    assert untouched() == before

    assert record_score(s.id, "D1", changed, replace=True).rationale == "a second opinion"
    assert load(s.id).scores["D1"].rationale == "a second opinion"
    assert sorted(load(s.id).scores) == ["D1", "D7"]

    with pytest.raises(SessionError, match="unknown session"):
        record_score("url-shortener-20000101T000000Z", "D1", verdicts["D1"])


def test_replace_failure_preserves_session(root, monkeypatch):
    s = new_session(load_question("url-shortener"))
    append_turn(s, "candidate", "kept", False, None)
    save(s)
    good = session_path(s.id).read_bytes()

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(store.os, "replace", boom)
    append_turn(s, "candidate", "lost", False, None)
    with pytest.raises(SessionError, match="disk full"):
        save(s)
    assert session_path(s.id).read_bytes() == good
    assert sessions(root) == [f"{s.id}.json"]
    assert [t.text for t in load(s.id).turns] == ["kept"]

    # A failed first write leaves no empty placeholder to block or corrupt the id.
    monkeypatch.setattr(store.os, "link", boom)
    monkeypatch.setattr(store, "_now", lambda: FIXED)
    with pytest.raises(SessionError, match="disk full"):
        new_session(load_question("url-shortener"))
    assert sessions(root) == [f"{s.id}.json"]


def test_exit_during_first_write_publishes_nothing(root):
    # The process dies at the publish step; no unlink or finally gets to run.
    code = (
        "import os\n"
        "from mock_interview_mcp import session\n"
        "from mock_interview_mcp.questions import load_question\n"
        "os.link = os.replace = lambda *a: os._exit(77)\n"
        "session.new_session(load_question('url-shortener'))\n"
    )
    env = {**os.environ, "MOCK_INTERVIEW_CONTENT_ROOT": str(root)}
    assert subprocess.run([sys.executable, "-c", code], env=env).returncode == 77
    assert list((root / "sessions").glob("*.json")) == []
    assert new_session(load_question("url-shortener")).id.startswith("url-shortener-")


def test_unusable_sessions_dir_is_session_error(root):
    (root / "sessions").write_text("not a directory", encoding="utf-8")
    with pytest.raises(SessionError, match="sessions directory"):
        new_session(load_question("url-shortener"))
    with pytest.raises(SessionError, match="sessions directory"):
        load("url-shortener-20270101T083104Z")


def test_cleanup_failure_after_publish_reports_success(root, monkeypatch):
    shutil.copytree(REAL.parents[1] / "rubric", root / "rubric")

    def fail_unlink(self, missing_ok=False):
        raise OSError(errno.EIO, "simulated unlink failure")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    sid = anyio.run(server.start_interview, "url-shortener")["session_id"]
    assert load(sid).turns == []
    turn = anyio.run(server.record_turn, sid, "candidate", "hello", False)
    assert turn["turn_index"] == 0
    assert [t.text for t in load(sid).turns] == ["hello"]

    # A real publish failure still surfaces as SessionError, not as the cleanup error.
    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(store.os, "replace", boom)
    with pytest.raises(SessionError, match="disk full"):
        anyio.run(server.record_turn, sid, "candidate", "lost", False)
    assert [t.text for t in load(sid).turns] == ["hello"]


def test_a_verdict_stored_before_the_diagram_items_keeps_its_identical_retry(root):
    from mock_interview_mcp.scoring import DIAGRAM_PREFIX

    s, verdicts = fixture_session("weak")
    end(s.id)
    full = verdicts["D3"]
    legacy = full.model_copy(update={"items": [i for i in full.items if not i.item_id.startswith(DIAGRAM_PREFIX)]})
    # What a build before the diagram items stored: the same verdict, graded on the key it had then.
    with edit_session(s.id) as doc:
        checked = validate_score(doc, full)
        doc.scores["D3"] = checked.model_copy(
            update={"items": [i for i in checked.items if not i.item_id.startswith(DIAGRAM_PREFIX)]}
        )
    stored = load(s.id).scores["D3"]
    assert record_score(s.id, "D3", legacy) == stored
    # Anything newly graded needs the diagram items.
    with pytest.raises(ScoreError, match="missing ids: diagram_items.1, diagram_items.2, diagram_items.3"):
        record_score(s.id, "D3", legacy.model_copy(update={"rationale": "a second opinion"}), replace=True)
    with pytest.raises(SessionError, match="replace"):
        record_score(s.id, "D3", full)
    assert record_score(s.id, "D3", full, replace=True) == validate_score(load(s.id), full)
    fresh, _ = fixture_session("weak")
    end(fresh.id)
    with pytest.raises(ScoreError, match="missing ids: diagram_items.1"):
        record_score(fresh.id, "D3", legacy)
