import importlib
import json

import pytest

from mock_interview_mcp.diagram import feed as feed_module
from mock_interview_mcp.diagram import lint, normalise
from mock_interview_mcp.diagram.feed import DiagramFeed
from mock_interview_mcp.session import SessionError


def box(id, label=None, x=0, y=0, type="rectangle", deleted=False, text_deleted=False, **kw):
    """An Excalidraw 0.18 shape, with its bound text element when it has a label."""
    shape = {"id": id, "type": type, "x": x, "y": y, "width": 100, "height": 60, "isDeleted": deleted,
             "groupIds": [], "frameId": None, "boundElements": None, **kw}
    if label is None:
        return [shape]
    shape["boundElements"] = [{"type": "text", "id": id + "-t"}]
    text = {"id": id + "-t", "type": "text", "x": x + 10, "y": y + 20, "width": 80, "height": 20,
            "text": label, "originalText": label, "containerId": id, "isDeleted": text_deleted,
            "groupIds": shape["groupIds"], "frameId": shape["frameId"]}
    return [shape, text]


def arrow(id, start, end, x=0, y=0, to=(100, 0), deleted=False, **kw):
    bind = lambda e: {"elementId": e, "focus": 0, "gap": 4} if e else None
    return {"id": id, "type": "arrow", "x": x, "y": y, "width": 100, "height": 0,
            "points": [[0, 0], list(to)], "startBinding": bind(start), "endBinding": bind(end),
            "startArrowhead": None, "endArrowhead": "arrow", "isDeleted": deleted, **kw}


def stable_scene(p="", dx=0, dy=0):
    return [
        *box(p + "a", "API Gateway", 0 + dx, 0 + dy),
        *box(p + "b", 'Cache "hot" <L1> & #1', 200 + dx, 0 + dy),
        *box(p + "c", "DB", 400 + dx, 0 + dy),
        *box(p + "d", "Old", 0 + dx, 200 + dy, deleted=True),
        *box(p + "e", "Gone", 200 + dx, 200 + dy, text_deleted=True),
        arrow(p + "ab", p + "a", p + "b", dx, dy),
        arrow(p + "ab2", p + "a", p + "b", dx, dy),  # duplicate edge
        arrow(p + "bc", p + "b", p + "c", dx, dy),
        arrow(p + "ad", p + "a", p + "d", dx, dy),  # to a deleted shape
        arrow(p + "ae", p + "a", p + "e", dx, dy),  # to a box whose text was deleted
        arrow(p + "ac", p + "a", p + "c", dx, dy, deleted=True),
        arrow(p + "ax", p + "a", p + "ghost", dx, dy),  # dangling binding
        arrow(p + "free", p + "a", None, 50 + dx, 30 + dy, to=(400, 0)),  # ends inside DB, unbound
    ]


def test_mermaid_is_stable_across_order_and_ids():
    expected = (
        "flowchart LR\n"
        '    n_apigateway["API Gateway"]\n'
        '    n_cachehotl11["Cache #34;hot#34; #60;L1#62; #38; #35;1"]\n'
        '    n_db["DB"]\n'
        "    n_apigateway --> n_cachehotl11\n"
        "    n_cachehotl11 --> n_db\n"
    ).encode()
    variants = [
        stable_scene(),
        stable_scene()[::-1],
        stable_scene(p="other-"),
        stable_scene(dx=513.5, dy=-90),
        stable_scene(p="z", dx=7)[::-1],
    ]
    for elements in variants:
        assert normalise(elements).mermaid().encode() == expected


def test_same_label_nodes_preserve_connectivity():
    def scene(swap=False):
        c1, c2 = (400, 0), (400, 200)
        if swap:
            c1, c2 = c2, c1
        return [
            *box("api", "API", 0, 0),
            *box("w", "Worker", 0, 200),
            *box("c1", "Cache", *c1),
            *box("c2", "Cache", *c2),
            *box("g1", "API Gateway", 0, 400),
            *box("g2", "api-gateway", 200, 400),
            arrow("x1", "api", "c1"),
            # drawn from the cache to the worker, with the head at the start: worker -> cache
            arrow("x2", "c2", "w", startArrowhead="arrow", endArrowhead=None),
            arrow("x3", "g1", "g2", startArrowhead="arrow"),  # both heads: both directions
        ]

    expected = (
        "flowchart LR\n"
        '    n_api["API"]\n'
        '    n_apigateway_1["API Gateway"]\n'
        '    n_apigateway_2["api-gateway"]\n'
        '    n_cache_1["Cache"]\n'
        '    n_cache_2["Cache"]\n'
        '    n_worker["Worker"]\n'
        "    n_api --> n_cache_1\n"
        "    n_apigateway_1 --> n_apigateway_2\n"
        "    n_apigateway_2 --> n_apigateway_1\n"
        "    n_worker --> n_cache_2\n"
    ).encode()
    assert normalise(scene()).mermaid().encode() == expected
    # Moving the two caches past each other keeps who connects to which.
    assert normalise(scene(swap=True)[::-1]).mermaid().encode() == expected
    graph = normalise(scene())
    assert len(graph.nodes) == 6 and len(graph.edges) == 4


def test_wired_twins_keep_the_same_mermaid_when_moved():
    def pairs(swap=False):  # a:API -> c:DB and b:API -> d:DB
        ya, yb = (200, 0) if swap else (0, 200)
        return [*box("a", "API", 0, ya), *box("b", "API", 0, yb), *box("c", "DB", 200, 0),
                *box("d", "DB", 200, 200), arrow("ac", "a", "c"), arrow("bd", "b", "d")]

    def cycle(swap=False):  # Cache 1 -> 2 -> 3 -> 1
        y1, y2 = (100, 0) if swap else (0, 100)
        return [*box("1", "Cache", 0, y1), *box("2", "Cache", 0, y2), *box("3", "Cache", 0, 200),
                arrow("12", "1", "2"), arrow("23", "2", "3"), arrow("31", "3", "1")]

    def mixed(swap=False):  # a lone twin beside a wired pair, plus a 2-cycle and a self-loop
        ys = (0, 100, 200) if swap else (200, 0, 100)
        return [*box("a", "S", 0, ys[0]), *box("b", "S", 0, ys[1]), *box("c", "S", 0, ys[2]),
                arrow("ab", "a", "b"), arrow("ba", "b", "a"), arrow("cc", "c", "c")]

    for scene in (pairs, cycle, mixed):
        assert normalise(scene()).mermaid().encode() == normalise(scene(swap=True)[::-1]).mermaid().encode()
    assert normalise(pairs()).edges == (("n_api_1", "n_db_1"), ("n_api_2", "n_db_2"))
    assert normalise(cycle()).edges == (("n_cache_1", "n_cache_3"), ("n_cache_2", "n_cache_1"),
                                        ("n_cache_3", "n_cache_2"))  # still one cycle


def replicas(n, swap=(), chain=False):
    """n wired API -> DB twins (API -> Cache -> DB chains behind one LB when chain), laid out in rows;
    swap exchanges the y of the listed API boxes only."""
    ys = list(range(0, 100 * n, 100))
    for i, j in swap:
        ys[i], ys[j] = ys[j], ys[i]
    elements = [*box("lb", "LB", -200, 0)] if chain else []
    for k in range(n):
        elements += [*box(f"a{k}", "API", 0, ys[k]), *box(f"d{k}", "DB", 400, 100 * k)]
        if chain:
            elements += [*box(f"c{k}", "Cache", 200, 100 * k), arrow(f"la{k}", "lb", f"a{k}"),
                         arrow(f"ac{k}", f"a{k}", f"c{k}"), arrow(f"cd{k}", f"c{k}", f"d{k}")]
        else:
            elements.append(arrow(f"ad{k}", f"a{k}", f"d{k}"))
    return elements


def test_many_interchangeable_twins_never_fall_back_to_geometry(monkeypatch):
    module = importlib.import_module("mock_interview_mcp.diagram.normalise")
    refine, calls = module._refine, []
    monkeypatch.setattr(module, "_refine", lambda *a: calls.append(1) or refine(*a))
    for n, chain in ((6, False), (9, False), (8, True)):
        moved = replicas(n, swap=[(0, 4), (1, n - 1)], chain=chain)
        assert normalise(moved[::-1]).mermaid() == normalise(replicas(n, chain=chain)).mermaid()
    # Eight chains are 8! = 40320 branches unpruned, far past the 720-branch budget.
    assert len(calls) < 200
    assert normalise(replicas(6)).edges == tuple((f"n_api_{k}", f"n_db_{k}") for k in range(1, 7))


def test_diagram_lint_classes():
    scene = [
        *box("a", "API", 0, 0),
        *box("b", "Cache", 200, 0),
        *box("db", "DB", 400, 0),
        arrow("ab", "a", "b"),
        *box("u", None, 0, 200),
        arrow("au", "a", "u"),
        *box("o1", None, 200, 200, type="ellipse"),
        *box("o2", None, 400, 200, type="ellipse"),  # same question as o1: asked once
        *box("gone", None, 600, 200, deleted=True),
        arrow("free", "a", None, 50, 30, to=(400, 0)),  # ends inside DB
        arrow("lost", "ghost", "ghost2", 900, 900),
        arrow("old", None, None, deleted=True),
        {"id": "m", "type": "arrow", "startBinding": {"elementId": ["a"]}, "points": "bad"},
        {"type": "text", "containerId": {"a": 1}, "text": 5},
        *box("lb1", "Load Balancer", 0, 400),
        *box("lb2", "load-balancer", 200, 400),
        *box("q1", "Queue", 0, 600),
        *box("q2", "Queue", 30, 620),  # overlaps q1
        *box("q3", "Queue", 600, 600),
        *box("web", "Web", 0, 800, groupIds=["g1"]),
        *box("app", "App", 200, 800, groupIds=["g1", "outer"]),
        *box("auth", "Auth", 0, 1000, groupIds=["g2"], frameId="f1"),
        *box("users", "Users", 200, 1000, groupIds=["g2"], frameId="f1"),
        {"id": "f1", "type": "frame", "name": "Identity", "x": -20, "y": 980, "width": 400,
         "height": 120, "isDeleted": False},
        *box("p", "???", 800, 0),
    ]
    expected = [
        'An arrow from "API" ending near "DB" is not attached at its end. What does it connect?',
        "An arrow is not attached at either end. What does it connect?",
        'Are "Load Balancer" and "load-balancer" the same component?',
        'The boxes labelled "Queue" overlap. Is that one component or two?',
        'What is the component labelled "???"?',
        "What is the unlabeled ellipse?",
        'What is the unlabeled rectangle connected to "API"?',
        'You grouped "App" and "Web". What contains them?',
    ]
    assert lint(scene) == expected
    assert lint(scene[::-1]) == expected
    # The arrow ending near DB stays a question, never an edge.
    assert normalise(scene).edges == (("n_api", "n_cache"),)


SID = "url-shortener-20270102T120000Z"


@pytest.fixture
def sidecar(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))
    return tmp_path / "sessions" / SID


def log(sidecar):
    return [json.loads(line) for line in (sidecar / "changes.jsonl").read_text().splitlines()]


def saved(sidecar):
    return json.loads((sidecar / "graph.json").read_text())


def test_feed_debounces_and_ignores_layout_only_edits(sidecar):
    with pytest.raises(SessionError):
        DiagramFeed("../escape")
    feed = DiagramFeed(SID)
    assert feed.flush(0.0) is None  # nothing drawn yet
    feed.update(stable_scene(), 10.0)
    assert feed.flush(10.3) is None
    feed.update(stable_scene(), 10.3)  # a second edit restarts the 400 ms window
    assert feed.flush(10.6) is None and not sidecar.exists()
    graph = feed.flush(10.75)
    assert graph == normalise(stable_scene())
    first = [
        {"revision": 1, "op": "add", "node": ["n_apigateway", "API Gateway"]},
        {"revision": 1, "op": "add", "node": ["n_cachehotl11", 'Cache "hot" <L1> & #1']},
        {"revision": 1, "op": "add", "node": ["n_db", "DB"]},
        {"revision": 1, "op": "add", "edge": ["n_apigateway", "n_cachehotl11"]},
        {"revision": 1, "op": "add", "edge": ["n_cachehotl11", "n_db"]},
    ]
    assert log(sidecar) == first
    assert saved(sidecar) == {"revision": 1, "nodes": [list(n) for n in graph.nodes],
                              "edges": [list(e) for e in graph.edges]}
    assert feed.flush(11.0) is None  # nothing pending

    # Moving, reordering and re-identifying the same drawing is not a revision.
    before = (sidecar / "graph.json").stat().st_ino
    feed.update(stable_scene(p="moved-", dx=80, dy=40)[::-1], 12.0)
    assert feed.flush(12.4) is graph
    assert log(sidecar) == first and (sidecar / "graph.json").stat().st_ino == before  # not rewritten

    # A semantic edit logs only its sorted delta under the next revision.
    edited = [e for e in stable_scene() if e["id"] not in {"c", "c-t", "bc"}]
    edited += [*box("q", "Queue", 400, 0), arrow("bq", "b", "q")]
    feed.update(edited, 13.0)
    assert feed.flush(13.4) == normalise(edited)
    assert log(sidecar)[len(first):] == [
        {"revision": 2, "op": "remove", "node": ["n_db", "DB"]},
        {"revision": 2, "op": "add", "node": ["n_queue", "Queue"]},
        {"revision": 2, "op": "remove", "edge": ["n_cachehotl11", "n_db"]},
        {"revision": 2, "op": "add", "edge": ["n_cachehotl11", "n_queue"]},
    ]
    assert saved(sidecar)["revision"] == 2

    # Six interchangeable API -> DB pairs: moving one API past another is still layout only.
    feed.update(replicas(6), 14.0)
    pairs = feed.flush(14.4)
    feed.update(replicas(6, swap=[(0, 4)]), 15.0)
    assert feed.flush(15.4) is pairs and saved(sidecar)["revision"] == 3


def test_feed_retries_a_failed_write_without_a_duplicate_revision(sidecar, monkeypatch):
    feed = DiagramFeed(SID)
    feed.update(stable_scene(), 0.0)
    sidecar.mkdir(parents=True)
    (sidecar / "changes.jsonl").mkdir()  # the log cannot be appended: nothing is committed
    with pytest.raises(SessionError):
        feed.flush(1.0)
    (sidecar / "changes.jsonl").rmdir()

    real = feed_module.publish

    def broken(path, text):
        raise SessionError("disk full")

    monkeypatch.setattr(feed_module, "publish", broken)
    with pytest.raises(SessionError):
        feed.flush(1.0)  # logged, but graph.json failed
    assert {line["revision"] for line in log(sidecar)} == {1} and len(log(sidecar)) == 5
    assert not (sidecar / "graph.json").exists()

    monkeypatch.setattr(feed_module, "publish", real)
    assert feed.flush(1.0) == normalise(stable_scene())
    assert len(log(sidecar)) == 5  # the retry only rewrites graph.json
    assert saved(sidecar)["revision"] == 1


def test_force_flush_keeps_latest_scene(sidecar):
    assert DiagramFeed(SID).flush(0.0, force=True) is None  # no diagram at all
    feed = DiagramFeed(SID)
    feed.update(box("a", "Draft"), 0.0)
    feed.update(stable_scene(), 0.1)
    graph = feed.flush(0.2, force=True)  # inside the window: forced, and only the latest scene
    assert graph == normalise(stable_scene())
    assert {line["revision"] for line in log(sidecar)} == {1}
    assert "Draft" not in (sidecar / "changes.jsonl").read_text()
    assert feed.flush(0.3, force=True) is graph  # nothing pending: the committed graph
    feed.update(stable_scene(dx=5), 0.4)
    assert feed.flush(0.5, force=True) is graph and saved(sidecar)["revision"] == 1


def fan_out(n, hub="LB", leaf="API", p=""):
    """One hub pointing to n identically labelled leaves."""
    elements = [*box(p + "hub", hub, 0, 0)]
    for k in range(n):
        elements += [*box(f"{p}l{k}", leaf, 200, 100 * k), arrow(f"{p}h{k}", p + "hub", f"{p}l{k}")]
    return elements


def test_large_fan_out_normalises_without_recursing_past_the_budget():
    graph = normalise(fan_out(1000))  # a frame of about 680 kB, inside the 1 MiB limit
    assert len(graph.nodes) == 1001 and len(graph.edges) == 1000


def test_feed_keeps_the_revision_when_disconnected_components_swap(sidecar):
    # A router to seven Caches on directed rings of four and three: twins that are not interchangeable.
    caches = [box(f"c{k}", "Cache", 400, 100 * k) for k in range(7)]
    rings = [arrow(f"r{a}{b}", f"c{a}", f"c{b}") for a, b in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 4))]
    router = [e for c in caches for e in c] + box("hub", "Router") + rings
    router += [arrow(f"hc{k}", "hub", f"c{k}") for k in range(7)]
    lb = fan_out(40, p="lb-")  # spends the search budget on its own interchangeable twins
    feed = DiagramFeed(SID)
    feed.update(lb + router, 0.0)
    graph = feed.flush(1.0)
    feed.update(router + lb, 2.0)
    assert feed.flush(3.0) is graph and saved(sidecar)["revision"] == 1
