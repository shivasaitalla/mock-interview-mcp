import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mock_interview_mcp.questions import load_question
from mock_interview_mcp.rubric import rubric_markdown
from mock_interview_mcp.scoring import (
    DimensionScore,
    Scorecard,
    ScoreError,
    judge_prompts,
    level_estimate,
    normalise,
    validate_score,
    volunteered_map,
)
from mock_interview_mcp.session import Session, Turn

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "transcripts"
TS = datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)
DIMS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7"]
D5_IDS = ["id_generation.reject-with-reason-1", "storage_and_reads.1", "detail_probes.1", "id_generation.families"]
DIAGRAM_IDS = ["diagram_items.1", "diagram_items.2", "diagram_items.3"]
# A frozen board: Client -> API -> DB, as Graph.mermaid() writes it.
MERMAID = (
    "flowchart LR\n"
    '    n_api["API"]\n'
    '    n_client["Client"]\n'
    '    n_db["DB"]\n'
    "    n_api --> n_db\n"
    "    n_client --> n_api\n"
)


@pytest.fixture(autouse=True)
def checkout_root(monkeypatch):
    monkeypatch.delenv("MOCK_INTERVIEW_CONTENT_ROOT", raising=False)


def make_session(turns):
    q = load_question("url-shortener")
    return Session(
        id="url-shortener-20270101T090000Z",
        question_id=q.id,
        started_at=TS,
        ended_at=TS,
        checklist=q.checklist(),
        turns=[Turn(index=i, ts=TS, **{"is_probe": False, **t}) for i, t in enumerate(turns)],
    )


def fixture(name):
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data, make_session(data["turns"])


def scored(name):
    data, session = fixture(name)
    scores = {v["dimension"]: validate_score(session, DimensionScore.model_validate(v)) for v in data["verdicts"]}
    card = Scorecard(dimensions=scores)
    return data, session, card


def expected_ids():
    q = load_question("url-shortener")
    ids = {d: [r.id for r in q.checklist() if r.dimension == d] for d in DIMS}
    ids["D5"].append("id_generation.families")
    ids["D3"] += DIAGRAM_IDS
    return ids


def score(dimension, items, level=None, evidence=()):
    return DimensionScore.model_validate(
        {"dimension": dimension, "level": level, "evidence": list(evidence), "rationale": "", "items": items}
    )


def abstain(ids):
    return [{"item_id": i, "status": "not_addressed"} for i in ids]


def addressed(item_id, *spans, alt="An equally valid alternative.", correct=True):
    return {
        "item_id": item_id,
        "status": "addressed",
        "evidence": [{"turn_index": t, "quote": q} for t, q in spans],
        "correct": correct,
        "alternative_considered": alt,
        "volunteered": False,  # ignored: the server derives it
    }


def test_prompts_are_dimension_isolated():
    q = load_question("url-shortener")
    _, session = fixture("strong")
    prompts = judge_prompts(session, q, rubric_markdown())
    assert list(prompts) == DIMS
    ids = expected_ids()
    lines = rubric_markdown().splitlines()

    def cells(prefix):
        row = next(l for l in lines if l.startswith(prefix))
        return [c.strip() for c in row.strip().strip("|").split("|")]

    for d, prompt in prompts.items():
        assert set(re.findall(r"`([a-z_]+\.[a-z0-9-]+)`", prompt)) == set(ids[d]), d
        # This dimension's description and level anchors, from the rubric text; no other dimension's.
        for o in DIMS:
            description, anchors = cells(f"| {o} |")[2], cells(f"| **{o} ")[1:]
            assert all((text in prompt) == (o == d) for text in [description, *anchors[1:]]), (d, o)
        for fm in q.failure_modes:
            assert (fm.item in prompt) == (fm.dimension == d), (d, fm.item)
        assert "fresh session" in prompt and "not the interviewer" in prompt
        assert "density of substance" in prompt and "evidence only" in prompt
        assert "volunteered" in prompt and "Stage 1" in prompt
        assert prompt.index("Stage 1") < prompt.index("Stage 2")
    words = normalise(session).word_counts
    assert f"candidate {words['candidate']}" in prompts["D1"]
    # Convergent and divergent instructions.
    assert "against the key" in prompts["D3"] and "own terms" not in prompts["D3"]
    for family in q.id_generation.acceptable_families:
        assert family.name in prompts["D5"]
    assert "own terms" in prompts["D5"] and "alternative_considered" in prompts["D5"]
    assert "one example" in prompts["D6"]  # divergent probe with `expected`
    assert "one example" not in prompts["D3"]  # convergent probe with `expected`
    assert "items: []" in prompts["D7"] and "do not invent" in prompts["D7"]


def test_divergent_requires_alternative():
    _, session = fixture("strong")
    quote = (7, "Each server claims a range of counter values atomically")
    for alt in (None, "", "   "):
        items = abstain(D5_IDS[:3]) + [addressed("id_generation.families", quote, alt=alt)]
        with pytest.raises(ScoreError, match="alternative_considered"):
            validate_score(session, score("D5", items))
    ok = validate_score(session, score("D5", abstain(D5_IDS[:3]) + [addressed("id_generation.families", quote)]))
    assert ok.items[-1].status == "addressed"
    # Convergent items need no alternative; abstentions need nothing.
    d3 = expected_ids()["D3"]
    item = addressed("storage_and_reads.4", (5, "so the read path is separate from the write path"), alt=None)
    assert validate_score(session, score("D3", abstain(d3[:2]) + [item] + abstain(d3[3:]))).items[2].correct
    assert all(v.alternative_considered is None for v in validate_score(session, score("D5", abstain(D5_IDS))).items)


def test_evidence_and_volunteering():
    session = make_session(
        [
            {"role": "interviewer", "text": "How would you generate codes?"},
            {"role": "candidate", "text": "I'd use a counter and base62-encode it."},
            {"role": "interviewer", "text": "How do you stop the counter being a bottleneck?", "is_probe": True},
            {"role": "candidate", "text": "Hand each server a range of ids."},
            {"role": "candidate", "text": "Each range claim is atomic and persisted."},
        ]
    )
    assert volunteered_map(session) == {1: True, 3: False, 4: False}

    def d5(family, level=None, evidence=()):
        return score("D5", abstain(D5_IDS[:3]) + [family], level, evidence)

    # Unprompted idea plus probed completion: volunteered, every cited span kept.
    both = validate_score(session, d5(addressed("id_generation.families", (3, "range of ids"), (1, "a counter"))))
    family = both.items[-1]
    assert family.volunteered is True and [s.turn_index for s in family.evidence] == [3, 1]
    # First evidence after a probe, and a consecutive candidate turn after it: extracted.
    assert validate_score(session, d5(addressed("id_generation.families", (3, "range of ids")))).items[-1].volunteered is False
    assert validate_score(session, d5(addressed("id_generation.families", (4, "atomic  and\npersisted")))).items[-1].volunteered is False
    assert all(v.volunteered is None for v in both.items[:3])

    bad = {
        "not found in turn 1": d5(addressed("id_generation.families", (1, "snowflake ids"))),
        "interviewer turn": d5(addressed("id_generation.families", (2, "bottleneck"))),
        "no turn 9": d5(addressed("id_generation.families", (9, "a counter"))),
        "empty quote": d5(addressed("id_generation.families", (1, "  "))),
        "needs evidence": d5(addressed("id_generation.families")),
        "needs correct": d5(addressed("id_generation.families", (1, "a counter"), correct=None)),
        "dimension evidence": d5(addressed("id_generation.families", (1, "a counter")), level="L2"),
        "level-interviewer": d5(addressed("id_generation.families", (1, "a counter")), "L2", [{"turn_index": 0, "quote": "codes"}]),
        "unknown": score("D5", abstain(D5_IDS) + abstain(["scoping_questions.1"])),  # cross-dimension citation
        "missing": score("D5", abstain(D5_IDS[1:])),
        "duplicate": score("D5", abstain(D5_IDS) + abstain(D5_IDS[:1])),
        "D7 has no": score("D7", abstain(["scoping_questions.1"])),
    }
    messages = {
        "level-interviewer": "interviewer turn",
        "dimension evidence": "level needs dimension evidence",
    }
    for key, verdict in bad.items():
        with pytest.raises(ScoreError, match=messages.get(key, key)):
            validate_score(session, verdict)
    ok = validate_score(session, score("D7", [], "L2", [{"turn_index": 1, "quote": "base62-encode"}]))
    assert ok.level == "L2" and ok.items == []


def test_not_addressed_is_counted():
    data, _, card = scored("weak")
    raw = sum(i["status"] == "not_addressed" for v in data["verdicts"] for i in v["items"])
    assert raw == 38 and card.not_addressed_count == raw
    assert card.model_dump()["not_addressed_count"] == raw
    d6 = card.dimensions["D6"]
    assert d6.level is None and all(i.status == "not_addressed" and i.correct is None for i in d6.items)
    est = level_estimate(card)
    assert est.levels["D6"] is None and est.level == "L1"

    _, session = fixture("weak")
    silent = {d: validate_score(session, score(d, abstain(ids))) for d, ids in expected_ids().items()}
    none = level_estimate(Scorecard(dimensions=silent))
    assert none.level is None and none.evidence == {} and list(none.levels) == DIMS
    assert Scorecard(dimensions=silent).not_addressed_count == 41

    # Lower middle of the assessed levels; abstentions are left out, not counted as L1.
    levels = {"D1": "L4", "D2": "L1", "D3": "L3", "D4": None, "D5": "L2", "D6": "L3", "D7": "L2"}
    mixed = {
        d: DimensionScore(dimension=d, level=lv, evidence=[{"turn_index": 1, "quote": d}] if lv else [])
        for d, lv in levels.items()
    }
    est = level_estimate(Scorecard(dimensions=mixed))
    assert est.level == "L2" and sorted(est.evidence) == ["D5", "D7"]
    assert est.evidence["D5"][0].quote == "D5"


@pytest.mark.parametrize("name", ["weak", "mid", "strong"])
def test_transcript_fixture_level(name):
    data, session, card = scored(name)
    est = level_estimate(card)
    assert est.level == data["expected_level"]
    assert est.levels == {v["dimension"]: v["level"] for v in data["verdicts"]}
    assert est.evidence and all(card.dimensions[d].level == est.level for d in est.evidence)
    if name == "strong":
        items = {i.item_id: i for s in card.dimensions.values() for i in s.items}
        assert items["id_generation.families"].volunteered is True  # turn 7 answers a non-probe question
        assert items["detail_probes.1"].volunteered is False  # turn 9 answers the 301/302 probe
        assert items["detail_probes.3"].volunteered is False
        assert items["detail_probes.6"].volunteered is True


def test_verbosity_does_not_raise_level():
    weak, weak_session, weak_card = scored("weak")
    strong, strong_session, strong_card = scored("strong")
    w, s = normalise(weak_session), normalise(strong_session)
    assert w.word_counts["candidate"] > s.word_counts["candidate"]
    assert [t.text for t in w.turns] == [t["text"] for t in weak["turns"]]  # verbatim
    assert w.word_counts["candidate"] == sum(len(t["text"].split()) for t in weak["turns"] if t["role"] == "candidate")
    assert level_estimate(weak_card).level < level_estimate(strong_card).level
    for d in DIMS:
        a, b = weak_card.dimensions[d].level, strong_card.dimensions[d].level
        assert a is None or a <= b, d
    q = load_question("url-shortener")
    for prompt in judge_prompts(weak_session, q, rubric_markdown()).values():
        assert "never raises a level" in prompt
        assert f"candidate {w.word_counts['candidate']}" in prompt


@pytest.mark.parametrize(
    "extra",
    [
        {"evidence": [{"turn_index": 99, "quote": "never said"}]},
        {"correct": True},
        {"alternative_considered": "an alternative"},
    ],
)
def test_abstention_carries_no_grade(extra):
    _, session = fixture("weak")
    ids = expected_ids()["D3"]
    items = [{**abstain(ids)[0], **extra}, *abstain(ids[1:])]
    with pytest.raises(ScoreError, match=f"D3 {ids[0]}: a not_addressed item"):
        validate_score(session, score("D3", items))


def test_escaped_pipe_keeps_level_anchors():
    _, session = fixture("weak")
    q = load_question("url-shortener")
    rubric = rubric_markdown().replace("| Designs before scoping. Assumes", r"| Designs before scoping \| Assumes")
    prompt = judge_prompts(session, q, rubric)["D1"]
    assert "- L1 Developing: Designs before scoping | Assumes requirements." in prompt
    assert "- L4 Staff+: Challenges the premise where warranted." in prompt
    # GFM makes the closing pipe optional; a row written without it still has all five cells.
    l4 = "binding constraint and designs from it."
    open_row = rubric_markdown().replace(f"{l4} |", l4)
    assert open_row != rubric_markdown()
    prompts = judge_prompts(session, q, open_row)
    assert len(prompts) == 7
    assert f"- L4 Staff+: Challenges the premise where warranted. Names which requirement is the {l4}" in prompts["D1"]
    short = rubric_markdown().replace(" Designs before scoping. Assumes requirements. |", "")
    with pytest.raises(ScoreError, match="D1"):
        judge_prompts(session, q, short)


def diagram(quote, **extra):
    return {"source": "diagram", "quote": quote, **extra}


def test_d3_only_uses_frozen_mermaid_and_abstains_without_diagram():
    q = load_question("url-shortener")
    assert [(k.dimension, k.kind) for k in q.diagram_items] == [("D3", "convergent")] * 3
    assert not any(row.id.startswith("diagram_items") for row in q.checklist())  # judge-only
    _, plain = fixture("strong")  # a CLI-only interview: nothing was drawn
    drawn = plain.model_copy(update={"diagram": MERMAID})
    rubric = rubric_markdown()
    before, after = judge_prompts(plain, q, rubric), judge_prompts(drawn, q, rubric)

    # Only D3 is shown the frozen diagram; the other six prompts are byte-identical either way.
    assert [d for d in DIMS if before[d] != after[d]] == ["D3"]
    assert "```mermaid\n" + MERMAID + "```" in after["D3"]
    for d in DIMS:
        if d != "D3":
            assert "diagram" not in after[d].lower(), d
    # D3 carries the rubric's diagram rules with or without a drawing: abstain on absence, ask on conflict.
    rules = rubric.split("## The diagram", 1)[1].split("\n## ", 1)[0].strip()
    assert "not_addressed" in rules and "diagram question" in rules
    assert rules in before["D3"] and rules in after["D3"]
    assert "drew no diagram" in before["D3"] and "drew no diagram" not in after["D3"]
    assert '"source": "diagram"' in after["D3"] and "diagram_questions" in after["D3"]

    d3 = expected_ids()["D3"]
    transcript = d3[: -len(DIAGRAM_IDS)]
    link = {**addressed("diagram_items.1", alt=None), "evidence": [diagram("n_client --> n_api")]}

    # No diagram: every diagram item abstains, and no diagram line can be cited.
    assert validate_score(plain, score("D3", abstain(d3))).items[-1].status == "not_addressed"
    with pytest.raises(ScoreError, match="no diagram was drawn"):
        validate_score(plain, score("D3", abstain(transcript) + [link] + abstain(DIAGRAM_IDS[1:])))

    # A drawn diagram: quote a whole frozen line; graph-only evidence has no volunteered signal.
    ok = validate_score(drawn, score("D3", abstain(transcript) + [link] + abstain(DIAGRAM_IDS[1:])))
    item = ok.items[len(transcript)]
    assert item.item_id == "diagram_items.1" and item.volunteered is None
    assert item.evidence[0].source == "diagram" and item.evidence[0].turn_index is None

    # Mixed evidence keeps both spans and takes volunteered from the transcript span.
    read_path = (5, "so the read path is separate from the write path")
    mixed = {**addressed("storage_and_reads.4", read_path, alt=None)}
    mixed["evidence"].append(diagram("n_api --> n_db"))
    i = transcript.index("storage_and_reads.4")
    items = abstain(transcript[:i]) + [mixed] + abstain(transcript[i + 1 :]) + abstain(DIAGRAM_IDS)
    got = validate_score(drawn, score("D3", items, "L2", [diagram("n_client --> n_api")])).items[i]
    assert [s.source for s in got.evidence] == ["transcript", "diagram"]
    assert got.volunteered is volunteered_map(drawn)[5]

    def d3_with(evidence):
        return score("D3", abstain(transcript) + [{**link, "evidence": evidence}] + abstain(DIAGRAM_IDS[1:]))

    bad = {
        # Graded against the frozen input only: a line drawn after the end, or part of a line, is not in it.
        "not a line of the frozen diagram": d3_with([diagram("n_api --> n_cache")]),
        "frozen diagram": d3_with([diagram("n_client")]),
        "no turn_index": d3_with([diagram("n_client --> n_api", turn_index=1)]),
        "needs its turn_index": d3_with([diagram("n_client --> n_api"), {"quote": "read path"}]),
        "quoted diagram line": d3_with([{"turn_index": 5, "quote": "read path"}]),
    }
    for message, verdict in bad.items():
        with pytest.raises(ScoreError, match=message):
            validate_score(drawn, verdict)
    # A whole line, trimmed at its ends only: Mermaid ids are case-sensitive and the inner spacing is kept.
    for quote in ("N_CLIENT --> N_API", "n_client  -->  n_api"):
        with pytest.raises(ScoreError, match="not a line of the frozen diagram"):
            validate_score(drawn, d3_with([diagram(quote)]))
    assert validate_score(drawn, d3_with([diagram("\tn_client --> n_api  ")]))

    # D3 isolation: no other dimension was shown the diagram, so none may cite it or ask about it.
    d1 = expected_ids()["D1"]
    with pytest.raises(ScoreError, match="D1: .*not shown the diagram"):
        validate_score(drawn, score("D1", abstain(d1), "L2", [diagram("n_client --> n_api")]))
    asks = {"dimension": "D1", "level": None, "items": abstain(d1), "diagram_questions": ["Is the DB the store?"]}
    with pytest.raises(ScoreError, match="D1: .*not shown the diagram"):
        validate_score(drawn, DimensionScore.model_validate(asks))

    # A conflict becomes a clarifying question grounded in both sources, never a penalty.
    question = "You said reads go through a cache, but the diagram has no cache. Which is it?"
    grounded = score("D3", items, "L2", [diagram("n_client --> n_api")]).model_copy(
        update={"diagram_questions": [question]}
    )
    assert validate_score(drawn, grounded).diagram_questions == [question]
    one_sided = score("D3", abstain(transcript) + [link] + abstain(DIAGRAM_IDS[1:]), "L2", [diagram("n_api --> n_db")])
    for questions, message in (([question], "both the diagram and the transcript"), (["  "], "empty diagram question")):
        with pytest.raises(ScoreError, match=message):
            validate_score(drawn, one_sided.model_copy(update={"diagram_questions": questions}))
