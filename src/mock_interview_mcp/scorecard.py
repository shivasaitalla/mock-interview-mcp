"""The offline scorecard: one UTF-8 HTML file with inline styles, no scripts and nothing fetched.

Every piece of transcript and judge text is escaped, so a candidate's HTML or URL shows as inert text.
"""

import contextlib
import os
import tempfile
from html import escape
from pathlib import Path

from .questions import Question
from .rubric import rubric_markdown
from .scoring import DIMENSIONS, FAMILIES_ID, EvidenceSpan, _cells
from .session import Session, SessionError, scorecard

STYLE = """\
body { font: 15px/1.5 system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; color: #222; }
section, #estimate { border-top: 1px solid #ccc; padding-top: .5rem; }
.level { font-weight: bold; }
.abstain, .not-addressed { color: #777; }
blockquote { margin: .25rem 0 .25rem 1rem; padding-left: .5rem; border-left: 3px solid #ccc; }
ol.transcript li { margin: .5rem 0; white-space: pre-wrap; }
.probe { background: #fff6d6; }
.tag { font-size: .8em; color: #555; margin-right: .5rem; }
"""


def _quote(s: EvidenceSpan) -> str:
    if s.source == "diagram":  # a line of the frozen board: no turn to link to, so plain text
        return f'<blockquote><span class="tag">diagram</span>{escape(s.quote)}</blockquote>'
    return f'<blockquote><a href="#turn-{s.turn_index}">turn {s.turn_index}</a>: {escape(s.quote)}</blockquote>'


def _quotes(spans: list[EvidenceSpan]) -> str:
    return "".join(_quote(s) for s in spans)


def render(session: Session, question: Question) -> str:
    """The scorecard page. Refuses, as get_scorecard does, while any dimension is unscored."""
    card = scorecard(session)
    estimate = card.level_estimate
    rubric = rubric_markdown()
    # A label shows only where the checklist saved at start and the key the judge saw still agree.
    judged = {row.id: row.item for row in question.checklist()}
    items = {row.id: row.item for row in session.checklist if judged.get(row.id) == row.item}
    items[FAMILIES_ID] = "ID generation scheme"
    e = escape
    out = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>Scorecard: {e(question.title)}</title><style>{STYLE}</style></head><body>",
        f"<h1>Scorecard: {e(question.title)}</h1>",
        f"<p>Session {e(session.id)}, started {e(session.started_at.isoformat())}. "
        "Practice feedback from your own judge, one verdict per dimension; there is no combined score.</p>",
        '<div id="estimate">',
        f'<h2>Level estimate: {e(estimate.level or "none, every dimension abstained")}</h2>',
        "<p>The lower middle of the assessed dimension levels. Evidence from the dimensions at that level:</p>",
        *(f"<h3>{d}</h3>{_quotes(spans)}" for d, spans in estimate.evidence.items()),
        f"<p>Items not addressed: {card.not_addressed_count}</p></div>",
    ]
    for d in DIMENSIONS:
        score = card.dimensions[d]
        name = _cells(rubric, f"| {d} |", d, 3)[1]
        level = (
            f'<p class="level">{e(score.level)}</p>'
            if score.level
            else '<p class="abstain">Abstained: the judge assigned no level.</p>'
        )
        out += [f'<section id="{d}"><h2>{d} {e(name)}</h2>', level, _quotes(score.evidence)]
        out.append(f"<p>{e(score.rationale)}</p>" if score.rationale else "")
        out.append("<ul>" if score.items else "")
        for it in score.items:
            label = e(f"{it.item_id}: {items[it.item_id]}" if it.item_id in items else it.item_id)
            if it.status == "not_addressed":
                out.append(f'<li class="not-addressed">{label} <em>not addressed</em></li>')
                continue
            verdict = "correct" if it.correct else "incorrect"
            how = {True: "volunteered", False: "extracted by a probe", None: "from the diagram"}[it.volunteered]
            alt = f"<br>Alternative scored equally: {e(it.alternative_considered)}" if it.alternative_considered else ""
            note = f"<br>{e(it.rationale)}" if it.rationale else ""
            out.append(f"<li>{label} <strong>{verdict}</strong>, {how}{alt}{note}{_quotes(it.evidence)}</li>")
        out.append("</ul>" if score.items else "")
        out.append("</section>")
    out.append('<h2>Transcript</h2><ol class="transcript" start="0">')
    for t in session.turns:
        probe = ' class="probe"' if t.is_probe else ""
        mark = '<span class="tag">probe</span>' if t.is_probe else ""
        out.append(
            f'<li id="turn-{t.index}"{probe}><span class="tag">turn {t.index}</span>'
            f'<span class="tag">{t.role}</span>{mark}{e(t.text)}</li>'
        )
    out.append("</ol></body></html>\n")
    return "\n".join(s for s in out if s)


def publish(path: Path, text: str) -> None:
    """Write text to path atomically: a reader sees the old file or the new one, never half of one."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        raise SessionError(f"cannot write {path.name}: {e}") from e
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                Path(tmp).unlink(missing_ok=True)
