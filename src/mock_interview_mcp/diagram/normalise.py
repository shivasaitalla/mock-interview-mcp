"""Canonical graph of an Excalidraw scene: labelled shapes and the arrows bound to them.

Elements arrive from the browser, so every field is read defensively. Only bindings make labels and
edges; geometry never does.
"""

import re
from dataclasses import dataclass
from typing import Any

SHAPES = {"rectangle", "ellipse", "diamond"}
FRAMES = {"frame", "magicframe"}


@dataclass(frozen=True)
class Graph:
    nodes: tuple[tuple[str, str], ...]  # (id, label), sorted by id
    edges: tuple[tuple[str, str], ...]  # (source id, target id), sorted and unique

    def mermaid(self) -> str:
        lines = ["flowchart LR"]
        lines += [f'    {i}["{_escape(label)}"]' for i, label in self.nodes]
        lines += [f"    {a} --> {b}" for a, b in self.edges]
        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Scene:
    live: dict[str, dict[str, Any]]  # active elements by id
    shapes: dict[str, dict[str, Any]]  # active shapes by id
    labels: dict[str, str]  # shape id -> label from its bound text
    links: frozenset[tuple[str, str]]  # directed shape-id pairs of fully bound arrows


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def num(v: Any) -> float:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def canonical(label: str) -> str:
    return re.sub(r"[\W_]+", "", label.casefold())


def _escape(label: str) -> str:
    return "".join(f"#{ord(c)};" if c in '#"&<>`' else c for c in label)


def bound(arrow: dict[str, Any], end: str, shapes: dict[str, Any]) -> str | None:
    binding = arrow.get(f"{end}Binding")
    target = _str(binding.get("elementId")) if isinstance(binding, dict) else ""
    return target if target in shapes else None


def read(elements: list[dict[str, Any]]) -> Scene:
    live = {e["id"]: e for e in elements if isinstance(e, dict) and _str(e.get("id")) and not e.get("isDeleted")}
    shapes = {i: e for i, e in live.items() if e.get("type") in SHAPES}
    texts: dict[str, list[str]] = {}
    for e in live.values():
        container = _str(e.get("containerId"))
        label = " ".join((_str(e.get("originalText")) or _str(e.get("text"))).split())
        if e.get("type") == "text" and container in shapes and label:
            texts.setdefault(container, []).append(label)
    links: set[tuple[str, str]] = set()
    for a in live.values():
        s, t = (bound(a, end, shapes) for end in ("start", "end"))
        if a.get("type") == "arrow" and s and t:
            head_s, head_t = a.get("startArrowhead"), a.get("endArrowhead")
            if head_t or not head_s:
                links.add((s, t))
            if head_s:
                links.add((t, s))
    # ponytail: Excalidraw binds one text per container; min() only keeps malformed input deterministic.
    return Scene(live, shapes, {i: min(ts) for i, ts in texts.items()}, frozenset(links))


def _refine(colour: dict[str, Any], out: dict[str, list[str]], into: dict[str, list[str]]) -> dict[str, int]:
    """Colour refinement: split each colour by its neighbours' colours until stable. Colours are ranks
    of canonical signatures, so they never depend on coordinates, element order or input ids."""
    while True:
        sig = {i: (colour[i], sorted(colour[j] for j in out[i]), sorted(colour[j] for j in into[i]))
               for i in colour}
        rank = {s: n for n, s in enumerate(sorted(set(map(repr, sig.values()))))}
        new = {i: rank[repr(s)] for i, s in sig.items()}
        if len(set(new.values())) == len(set(colour.values())):
            return new
        colour = new


def _orbit_met(c: str, tried: list[str], autos: list[dict[str, str]]) -> bool:
    """Whether c shares an orbit with a tried node under the group the automorphisms generate."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    for sigma in autos:
        for a, b in sigma.items():
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
    return any(find(c) == find(t) for t in tried)


def _canon(nodes: list[str], labels: dict[str, str], out: dict[str, list[str]],
           into: dict[str, list[str]], budget: list[int]) -> tuple[Any, dict[str, int]]:
    """Canonical form of one connected component, and each node's position in it.

    Twins that refinement cannot tell apart are individualised in turn and the smallest form is kept.
    A leaf with the best form so far reveals an automorphism onto the best leaf. It maps the branch
    where the two paths split onto the best one, so the rest of that branch is abandoned, and a twin in
    the orbit of one already tried, under automorphisms that fix the current prefix, is cut."""
    best: list[Any] = []  # [form, order, path]
    abort: list[int] = []  # depth to unwind to

    def first_tied(colour: dict[str, int]) -> list[str] | None:
        cells: dict[int, list[str]] = {}
        for i in nodes:
            cells.setdefault(colour[i], []).append(i)
        return next((m for _, m in sorted(cells.items()) if len(m) > 1), None)

    def search(colour: dict[str, int], prefix: list[str]) -> list[dict[str, str]]:
        tied = first_tied(colour)
        while tied and budget[0] <= 0:
            # ponytail: past the budget each cell tries only its first twin, in a loop so a large fan-out
            # never recurses. Labels and neighbour structure cannot split a cell, so this reads neither
            # geometry nor anything else, and only twins that are not interchangeable and survived
            # pruning can still move this component's Mermaid.
            colour = _refine({j: (colour[j], j != tied[0]) for j in nodes}, out, into)
            prefix = prefix + [tied[0]]
            tied = first_tied(colour)
        if tied is None:
            order = sorted(nodes, key=lambda i: (labels[i], colour[i]))
            pos = {i: n for n, i in enumerate(order)}
            form = (tuple(labels[i] for i in order), tuple(sorted((pos[a], pos[b]) for a in nodes for b in out[a])))
            if not best or form < best[0]:
                best[:] = [form, order, prefix]
            elif form == best[0]:
                split = next((d for d, (a, b) in enumerate(zip(prefix, best[2])) if a != b), len(prefix))
                abort[:] = [split]
                return [{i: best[1][pos[i]] for i in nodes}]
            return []
        found: list[dict[str, str]] = []
        tried: list[str] = []
        for c in tied:
            if tried and budget[0] <= 0:
                break
            if tried and _orbit_met(c, tried, [s for s in found if all(s[p] == p for p in prefix)]):
                continue
            budget[0] -= 1
            found += search(_refine({j: (colour[j], j != c) for j in nodes}, out, into), prefix + [c])
            tried.append(c)
            if abort:
                if abort[0] < len(prefix):
                    break
                abort.clear()
        return found

    search(_refine({i: labels[i] for i in nodes}, out, into), [])
    return best[0], {i: n for n, i in enumerate(best[1])}


def normalise(elements: list[dict[str, Any]]) -> Graph:
    scene = read(elements)
    labels = scene.labels
    links = {(a, b) for a, b in scene.links if a in labels and b in labels}
    out: dict[str, list[str]] = {i: [] for i in labels}
    into: dict[str, list[str]] = {i: [] for i in labels}
    for a, b in links:
        out[a].append(b)
        into[b].append(a)
    bases = {i: "n_" + (re.sub(r"[^0-9a-z]", "", canonical(label)) or "node") for i, label in labels.items()}

    # Each connected component gets its own canonical form, so repeated components (six API -> DB
    # pairs) cost one small search each, and sorting the forms orders the components. Identical forms
    # are interchangeable, so which of them comes first never changes the Mermaid. Each search spends
    # only its own budget, so a component visited earlier never changes how a later one is normalised.
    seen, forms = set(), []
    for i in labels:
        if i not in seen:
            seen.add(i)
            comp, stack = [], [i]
            while stack:
                j = stack.pop()
                comp.append(j)
                for k in out[j] + into[j]:
                    if k not in seen:
                        seen.add(k)
                        stack.append(k)
            forms.append(_canon(comp, labels, out, into, [720]))  # a budget of its own
    forms.sort(key=lambda f: f[0])
    rank = {i: (r, n) for r, (_, pos) in enumerate(forms) for i, n in pos.items()}

    ids: dict[str, str] = {}
    for base in set(bases.values()):
        members = sorted((i for i in labels if bases[i] == base), key=lambda i: (labels[i], rank[i]))
        for n, i in enumerate(members, 1):
            ids[i] = base if len(members) == 1 else f"{base}_{n}"
    return Graph(tuple(sorted((ids[i], labels[i]) for i in ids)), tuple(sorted({(ids[a], ids[b]) for a, b in links})))
