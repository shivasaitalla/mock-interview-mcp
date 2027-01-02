"""Interviewer questions about what a scene leaves unsaid: unlabeled or ambiguously named
components, loose arrows and groups without an explicit container."""

from itertools import combinations
from typing import Any

from .normalise import FRAMES, Scene, _str, bound, canonical, num, read

NEAR = 20  # ponytail: fixed px tolerance for "ends near"; scale by zoom if hints misfire


def _names(labels: list[str]) -> str:
    quoted = [f'"{label}"' for label in labels]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _box(e: dict[str, Any], pad: float = 0) -> tuple[float, float, float, float]:
    x, y = num(e.get("x")), num(e.get("y"))
    return x - pad, y - pad, x + num(e.get("width")) + pad, y + num(e.get("height")) + pad


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ax0, ay0, ax1, ay1 = _box(a)
    bx0, by0, bx1, by1 = _box(b)
    return ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1


def _near(scene: Scene, arrow: dict[str, Any], index: int) -> str | None:
    """The one labelled shape an unbound arrow end lies in, for the question only."""
    try:
        px, py = arrow["points"][index]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    x, y = num(arrow.get("x")) + num(px), num(arrow.get("y")) + num(py)
    hits = set()
    for i, label in scene.labels.items():
        x0, y0, x1, y1 = _box(scene.shapes[i], NEAR)
        if x0 <= x <= x1 and y0 <= y <= y1:
            hits.add(label)
    return hits.pop() if len(hits) == 1 else None


def _arrow_question(scene: Scene, arrow: dict[str, Any]) -> str | None:
    parts, loose = [], []
    for end, word, index in (("start", "from", 0), ("end", "to", -1)):
        target = bound(arrow, end, scene.shapes)
        if target:
            name = scene.labels.get(target)
            parts.append(f'{word} "{name}"' if name else f"{word} an unlabeled {scene.shapes[target]['type']}")
            continue
        loose.append(end)
        hint = _near(scene, arrow, index)
        if hint:
            parts.append(f'{end}ing near "{hint}"')
    if not loose:
        return None
    where = "either end" if len(loose) == 2 else f"its {loose[0]}"
    return f"An arrow{''.join(' ' + p for p in parts)} is not attached at {where}. What does it connect?"


def lint(elements: list[dict[str, Any]]) -> list[str]:
    scene = read(elements)
    labels = scene.labels
    questions: set[str] = set()

    for i, shape in scene.shapes.items():
        if i not in labels:
            around = sorted({labels[b] for a, b in scene.links if a == i and b in labels}
                            | {labels[a] for a, b in scene.links if b == i and a in labels})
            tail = f" connected to {_names(around)}" if around else ""
            questions.add(f"What is the unlabeled {shape['type']}{tail}?")

    for e in scene.live.values():
        if e.get("type") == "arrow":
            q = _arrow_question(scene, e)
            if q:
                questions.add(q)

    by_name: dict[str, list[str]] = {}
    for i, label in labels.items():
        by_name.setdefault(canonical(label), []).append(i)
    for name, ids in by_name.items():
        if not name:
            questions.update(f'What is the component labelled "{labels[i]}"?' for i in ids)
            continue
        spellings = sorted({labels[i] for i in ids})
        if len(spellings) > 1:
            questions.add(f"Are {_names(spellings)} the same component?")
        for a, b in combinations(ids, 2):
            if _overlap(scene.shapes[a], scene.shapes[b]):
                both = _names(sorted({labels[a], labels[b]}))
                questions.add(f"The boxes labelled {both} overlap. Is that one component or two?")

    groups: dict[str, set[str]] = {}
    for i in labels:
        ids = scene.shapes[i].get("groupIds")
        for g in ids if isinstance(ids, list) else []:
            if _str(g):
                groups.setdefault(g, set()).add(i)
    frames = {i for i, e in scene.live.items() if e.get("type") in FRAMES}
    for members in groups.values():
        inside = {_str(scene.shapes[i].get("frameId")) for i in members}
        # An explicit frame already says what contains the group.
        if len(members) > 1 and not (len(inside) == 1 and inside <= frames):
            questions.add(f"You grouped {_names(sorted(labels[i] for i in members))}. What contains them?")

    return sorted(questions)
