import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import pytest

from mock_interview_mcp import session as session_module
from mock_interview_mcp.questions import load_question
from mock_interview_mcp.scorecard import render
from mock_interview_mcp.scoring import DimensionScore, validate_score
from mock_interview_mcp.session import Session, SessionError, Turn

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "transcripts"
TS = datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)
DIMS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7"]
HOSTILE = '<script>alert(1)</script><img src="https://evil.example/x.png"> see https://evil.example & "quotes"'
COMPOSITE_WORDS = ("composite", "total", "overall", "average", "mean", "weight", "sum")


@pytest.fixture(autouse=True)
def checkout_root(monkeypatch):
    monkeypatch.delenv("MOCK_INTERVIEW_CONTENT_ROOT", raising=False)


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.style, self._in_style = [], [], False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._in_style = tag == "style"

    def handle_endtag(self, tag):
        self._in_style = False

    def handle_data(self, data):
        if self._in_style:
            self.style.append(data)


def weak_session():
    """The weak fixture (D6 abstains) plus a hostile candidate turn that D7 cites."""
    data = json.loads((FIXTURES / "weak.json").read_text(encoding="utf-8"))
    q = load_question("url-shortener")
    turns = [*data["turns"], {"role": "candidate", "text": HOSTILE}]
    session = Session(
        id="url-shortener-20270101T090000Z",
        question_id=q.id,
        started_at=TS,
        ended_at=TS,
        checklist=q.checklist(),
        turns=[Turn(index=i, ts=TS, **{"is_probe": False, **t}) for i, t in enumerate(turns)],
    )
    verdicts = {v["dimension"]: v for v in data["verdicts"]}
    d7 = verdicts["D7"]
    d7["evidence"].append({"turn_index": len(turns) - 1, "quote": "<script>alert(1)</script>"})
    d7["rationale"] = "<b>judge</b> said </section>"
    session.scores = {d: validate_score(session, DimensionScore.model_validate(v)) for d, v in verdicts.items()}
    return data, session


def test_self_contained_scorecard_escapes_transcript():
    data, session = weak_session()
    page = render(session, load_question("url-shortener"))
    tags = Tags()
    tags.feed(page)

    assert page.startswith("<!DOCTYPE html>")
    assert ("meta", {"charset": "utf-8"}) in tags.tags
    # Self-contained: no scripts, no embeds, no stylesheets, every link stays in the page.
    names = {t for t, _ in tags.tags}
    assert not names & {"script", "img", "link", "iframe", "object", "embed", "video", "audio", "source", "base"}
    for tag, attrs in tags.tags:
        assert "src" not in attrs and not any(k.startswith("on") for k in attrs), (tag, attrs)
        assert attrs.get("href", "#").startswith("#"), (tag, attrs)
        assert "url(" not in attrs.get("style", "")
    assert not re.search(r"url\(|@import", "".join(tags.style))

    # Hostile content is inert text, wherever it appears.
    assert "<script>" not in page and "<b>judge</b>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "&lt;b&gt;judge&lt;/b&gt; said &lt;/section&gt;" in page
    assert page.count("<section") == page.count("</section>") == len(DIMS)

    # D1-D7, in order, each with its rubric name; D6 is an abstention.
    sections = {attrs["id"]: tag for tag, attrs in tags.tags if tag == "section"}
    assert list(sections) == DIMS
    assert "D1 Scope Discipline" in page and "D7 Collaboration Under Pushback" in page
    d6 = page[page.index('id="D6"') : page.index('id="D7"')]
    assert "Abstained" in d6 and "Abstained" not in page[page.index('id="D1"') : page.index('id="D2"')]
    not_addressed = sum(i["status"] == "not_addressed" for v in data["verdicts"] for i in v["items"])
    assert page.count("not addressed</") == not_addressed
    assert f"Items not addressed: {not_addressed}" in page

    # The level estimate, with its quotes linked to the turns they came from.
    estimate = page[page.index('id="estimate"') : page.index('id="D1"')]
    assert "Level estimate: L1" in estimate
    for d in DIMS:
        for span in session.scores[d].evidence if session.scores[d].level == "L1" else []:
            assert f'href="#turn-{span.turn_index}"' in estimate

    # Every quote links to its turn, and every turn is present, in order, with its probe mark.
    hrefs = [attrs["href"] for tag, attrs in tags.tags if tag == "a"]
    assert hrefs and all(re.fullmatch(r"#turn-\d+", h) for h in hrefs)
    turn_ids = [attrs["id"] for tag, attrs in tags.tags if tag == "li" and attrs.get("id", "").startswith("turn-")]
    assert turn_ids == [f"turn-{t.index}" for t in session.turns]
    assert {h[1:] for h in hrefs} <= set(turn_ids)
    probes = [attrs["id"] for tag, attrs in tags.tags if tag == "li" and "probe" in attrs.get("class", "")]
    assert probes == [f"turn-{t.index}" for t in session.turns if t.is_probe] and probes
    assert f'href="#turn-{len(session.turns) - 1}"' in page[page.index('id="D7"') :]

    # No composite score: no such word anywhere but the candidate's own turns and the stylesheet.
    outside = re.sub(r"<li[^>]*turn-.*?</li>|<style>.*?</style>", "", page, flags=re.S)
    for word in COMPOSITE_WORDS:
        assert not re.search(rf"\b{word}\b", outside, re.I), word


def test_render_refuses_a_partial_scorecard():
    _, session = weak_session()
    del session.scores["D3"]
    with pytest.raises(SessionError, match="missing scores for D3"):
        render(session, load_question("url-shortener"))


def section(page, d):
    start = page.index(f'id="{d}"')
    return page[start : page.index("</section>", start)]


def test_abstention_keeps_its_evidence():
    _, session = weak_session()
    d7 = session.scores["D7"]
    session.scores["D7"] = d7.model_copy(update={"level": None, "rationale": "Evidence did not support a level."})
    d7_html = section(render(session, load_question("url-shortener")), "D7")
    assert "Abstained" in d7_html and "no evidence" not in d7_html
    assert "Evidence did not support a level." in d7_html
    assert all(f'href="#turn-{s.turn_index}"' in d7_html for s in d7.evidence) and d7.evidence


def test_dimension_level_is_escaped(monkeypatch):
    _, session = weak_session()

    # Level is a validated Literal; swap in an unvetted one after validation to prove render escapes it anyway.
    def hostile_card(s):
        card = session_module.scorecard(s)
        card.dimensions["D1"] = card.dimensions["D1"].model_copy(update={"level": "<b>L1</b>"})
        return card

    monkeypatch.setattr("mock_interview_mcp.scorecard.scorecard", hostile_card)
    d1 = section(render(session, load_question("url-shortener")), "D1")
    assert '<p class="level">&lt;b&gt;L1&lt;/b&gt;</p>' in d1 and "<b>" not in d1


def test_item_label_only_when_the_judge_saw_it():
    _, session = weak_session()
    q = load_question("url-shortener")
    first = session.checklist[0]
    assert first.id == "scoping_questions.1"
    session.checklist[0] = first.model_copy(update={"item": "Label saved at start"})
    d1 = section(render(session, q), "D1")
    assert re.search(r">scoping_questions\.1 <", d1)  # the id alone: saved label and current key disagree
    assert "Label saved at start" not in d1 and first.item not in d1
    assert f"scoping_questions.2: {session.checklist[1].item}" in d1


def test_diagram_citation_is_inert():
    """A quote from the frozen diagram has no turn to link to: it shows as plain text, tagged as the diagram's."""
    _, session = weak_session()
    line = '    n_cache["Cache #60;b#62; &"]'
    session.diagram = f'flowchart LR\n{line}\n    n_client["Client"]\n    n_client --> n_cache\n'
    d3 = session.scores["D3"].model_dump()
    d3["evidence"].append({"source": "diagram", "quote": line.strip()})
    first = d3["items"][-3]  # diagram_items.1
    first.update(status="addressed", correct=True, evidence=[{"source": "diagram", "quote": "n_client --> n_cache"}])
    session.scores["D3"] = validate_score(session, DimensionScore.model_validate(d3))
    page = render(session, load_question("url-shortener"))
    html = section(page, "D3")
    tags = Tags()
    tags.feed(page)
    assert all(attrs.get("href", "#").startswith("#turn-") for tag, attrs in tags.tags if tag == "a")
    assert '<blockquote><span class="tag">diagram</span>n_cache[&quot;Cache #60;b#62; &amp;&quot;]</blockquote>' in html
    assert '<span class="tag">diagram</span>n_client --&gt; n_cache' in html
    assert "diagram_items.1 <strong>correct</strong>, from the diagram" in html
