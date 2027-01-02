from pathlib import Path

import pytest
import yaml

from mock_interview_mcp.paths import content_root, sessions_dir
from mock_interview_mcp.questions import QuestionError, list_questions, load_question
from mock_interview_mcp.rubric import judge_rules_markdown, rubric_markdown

CHECKOUT = Path(__file__).resolve().parents[1]
REAL = CHECKOUT / "questions" / "url-shortener.yaml"
ROOT_ENV = "MOCK_INTERVIEW_CONTENT_ROOT"


@pytest.fixture
def checkout_root(monkeypatch):
    monkeypatch.delenv(ROOT_ENV, raising=False)


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    (tmp_path / "questions").mkdir()
    monkeypatch.setenv(ROOT_ENV, str(tmp_path))
    return tmp_path


def real_data():
    return yaml.safe_load(REAL.read_text(encoding="utf-8"))


def write_question(root, name, data):
    text = data if isinstance(data, str) else yaml.safe_dump(data, sort_keys=False)
    (root / "questions" / f"{name}.yaml").write_text(text, encoding="utf-8")


def test_real_question_checklist_and_view(checkout_root):
    q = load_question("url-shortener")
    assert q.id == "url-shortener"
    assert q.duration_minutes == 40

    rows = q.checklist()
    expected_ids = (
        [f"scoping_questions.{i}" for i in range(1, 12)]
        + [f"estimation.load-bearing-{i}" for i in range(1, 3)]
        + [f"estimation.key-space-{i}" for i in range(1, 4)]
        + ["id_generation.reject-with-reason-1"]
        + [f"id_generation.encoding-{i}" for i in range(1, 3)]
        + [f"storage_and_reads.{i}" for i in range(1, 12)]
        + [f"detail_probes.{i}" for i in range(1, 8)]
    )
    assert [r.id for r in rows] == expected_ids
    assert len(rows) == 37 == len({r.id for r in rows})
    assert [r.id for r in load_question("url-shortener").checklist()] == expected_ids

    by_id = {r.id: r for r in rows}
    assert by_id["scoping_questions.1"].item.startswith("Identifies shorten + redirect")
    assert by_id["estimation.key-space-1"].level is None
    assert by_id["id_generation.reject-with-reason-1"].kind == "divergent"
    assert by_id["storage_and_reads.5"].kind == "divergent"
    assert by_id["storage_and_reads.11"].kind == "divergent"
    first_probe = by_id["detail_probes.1"]
    assert (first_probe.item, first_probe.level, first_probe.kind) == ("301 vs 302", "L2", "divergent")

    facts = q.interviewer_facts
    assert facts["read_write_ratio"] == "1000:1"
    assert facts["availability_target"] == "99.99%"
    assert facts["writes_per_second"] == 100 and type(facts["writes_per_second"]) is int

    view = q.interviewer_view()
    assert list(view) == ["prompt", "duration_minutes", "interviewer_facts", "checklist", "probes"]
    assert view["duration_minutes"] == 40
    assert view["interviewer_facts"] == facts
    assert view["checklist"] == [r.model_dump(exclude={"dimension"}) for r in rows]
    assert view["checklist"][0] == {
        "id": "scoping_questions.1",
        "item": "Identifies shorten + redirect as the two core operations",
        "level": "L2",
        "kind": "convergent",
    }
    assert view["probes"] == [
        "301 vs 302",
        "Custom alias collisions",
        "Expiry and cleanup",
        "Rate limiting",
        "Malicious URL screening",
        "Analytics pipeline",
        "Idempotency",
    ]


DIMENSIONS = (
    {f"scoping_questions.{i}": "D1" for i in range(1, 12)}
    | {f"estimation.load-bearing-{i}": "D2" for i in range(1, 3)}
    | {f"estimation.key-space-{i}": "D4" for i in range(1, 4)}
    | {"id_generation.reject-with-reason-1": "D5"}
    | {f"id_generation.encoding-{i}": "D4" for i in range(1, 3)}
    | {f"storage_and_reads.{i}": d for i, d in enumerate("D5 D3 D3 D3 D2 D4 D6 D6 D6 D4 D2".split(), 1)}
    | {f"detail_probes.{i}": d for i, d in enumerate("D5 D4 D6 D6 D6 D3 D4".split(), 1)}
)


def test_real_question_dimension_mapping(checkout_root):
    q = load_question("url-shortener")
    rows = q.checklist()
    assert len(DIMENSIONS) == 37
    assert {r.id: r.dimension for r in rows} == DIMENSIONS
    assert [r.id for r in rows] == list(DIMENSIONS)
    assert q.id_generation.dimension == "D5"
    assert all(row.keys() == {"id", "item", "level", "kind"} for row in q.interviewer_view()["checklist"])


def test_question_errors_name_path(tmp_root):
    def bad(mutate):
        data = real_data()
        mutate(data)
        return data

    cases = {
        "scalar": ("just a string\n", "url-shortener.yaml"),
        "malformed": ("id: [unclosed\n", "url-shortener.yaml"),
        "type": (bad(lambda d: d.update(type="coding")), "type"),
        "level": (bad(lambda d: d["scoping_questions"][0].update(level="L5")), "scoping_questions.0.level"),
        "kind": (bad(lambda d: d["id_generation"]["encoding"][1].pop("kind")), "id_generation.encoding.1.kind"),
        "probe-level": (bad(lambda d: d["detail_probes"][0].pop("levels")), "detail_probes.0"),
        "bad-dimension": (
            bad(lambda d: d["storage_and_reads"][2].update(dimension="D8")), "storage_and_reads.2.dimension"
        ),
        "no-dimension": (bad(lambda d: d["detail_probes"][3].pop("dimension")), "detail_probes.3.dimension"),
        "no-family-dimension": (bad(lambda d: d["id_generation"].pop("dimension")), "id_generation.dimension"),
    }
    for case, (content, where) in cases.items():
        write_question(tmp_root, "url-shortener", content)
        with pytest.raises(QuestionError) as err:
            load_question("url-shortener")
        message = str(err.value)
        assert "url-shortener.yaml" in message, case
        assert where in message, (case, message)


def test_question_id_lookup(tmp_root):
    for name in ("b-q", "a-q"):
        write_question(tmp_root, name, {**real_data(), "id": name})
    write_question(tmp_root, "c-q", {**real_data(), "id": "a-q"})
    write_question(tmp_root, "Bad_Name", real_data())
    (tmp_root / "questions" / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_root / "questions" / "folder.yaml").mkdir()
    (tmp_root / "secret.yaml").write_text(REAL.read_text(encoding="utf-8"), encoding="utf-8")

    assert list_questions() == ["a-q", "b-q", "c-q"]
    assert load_question("a-q").id == "a-q"

    with pytest.raises(QuestionError, match="available: a-q, b-q, c-q$"):
        load_question("missing")
    with pytest.raises(QuestionError, match="unknown question 'folder'; available: a-q, b-q, c-q$"):
        load_question("folder")
    with pytest.raises(QuestionError, match="c-q.yaml.*a-q"):
        load_question("c-q")
    for unsafe in ("../secret", "Bad_Name", "a-q/", "", "-a"):
        with pytest.raises(QuestionError, match="invalid question id"):
            load_question(unsafe)


def test_rubric_text_is_verbatim(checkout_root, tmp_path, monkeypatch):
    assert content_root() == CHECKOUT
    rubric_dir = CHECKOUT / "rubric"
    assert rubric_markdown() == (rubric_dir / "system-design.md").read_bytes().decode("utf-8")
    assert judge_rules_markdown() == (rubric_dir / "judge-rules.md").read_bytes().decode("utf-8")

    monkeypatch.setenv(ROOT_ENV, str(tmp_path))
    (tmp_path / "rubric").mkdir()
    (tmp_path / "rubric" / "system-design.md").write_bytes("# R\r\nlevel \u00e9\r\n".encode())
    (tmp_path / "rubric" / "judge-rules.md").write_bytes(b"rules\n\n")
    assert content_root() == tmp_path
    assert rubric_markdown() == "# R\r\nlevel \u00e9\r\n"
    assert judge_rules_markdown() == "rules\n\n"

    assert not (tmp_path / "sessions").exists()
    assert sessions_dir() == tmp_path / "sessions"
    assert sessions_dir().is_dir()
