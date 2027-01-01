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
from mock_interview_mcp.session import SessionError, append_turn, load, new_session, save, session_path, uncovered

REAL = Path(__file__).resolve().parents[1] / "questions" / "url-shortener.yaml"
FIXED = datetime(2027, 1, 1, 8, 31, 4, 123456, tzinfo=timezone.utc)


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "questions").mkdir()
    shutil.copy(REAL, tmp_path / "questions" / REAL.name)
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))
    return tmp_path


def sessions(root):
    return sorted(p.name for p in (root / "sessions").iterdir())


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


def test_start_same_second_refuses_duplicate(root, monkeypatch):
    monkeypatch.setattr(store, "_now", lambda: FIXED)
    q = load_question("url-shortener")
    first = new_session(q)
    assert first.id == "url-shortener-20270101T083104Z"
    assert first.started_at == FIXED
    original = session_path(first.id).read_bytes()

    with pytest.raises(SessionError, match="already exists"):
        new_session(q)
    assert session_path(first.id).read_bytes() == original
    assert sessions(root) == [f"{first.id}.json"]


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
