"""Debounced semantic revisions of one session's diagram, beside its record in sessions/<id>/.

changes.jsonl gets one line per node or edge added or removed, tagged with its revision; graph.json holds the
latest revision. Layout-only edits make no revision. The caller holds the session lock around update and flush.
"""

import json
from typing import Any

from ..scorecard import publish
from ..session import SessionError, session_path
from .normalise import Graph, normalise

DEBOUNCE = 0.4  # seconds of quiet after the last scene before it becomes a revision


class DiagramFeed:
    def __init__(self, session_id: str):
        self.dir = session_path(session_id).parent / session_id  # session_path validates the id
        self.graph: Graph | None = None  # the latest revision, None before any scene
        self.revision = 0
        self._saved = 0  # the revision graph.json holds
        self._scene: list[dict[str, Any]] | None = None
        self._due = 0.0

    def update(self, elements: list[dict[str, Any]], now: float) -> None:
        """Keep the latest scene; now is a monotonic clock reading."""
        self._scene, self._due = elements, now + DEBOUNCE

    def flush(self, now: float, *, force: bool = False) -> Graph | None:
        """Commit the pending scene once it is due, or now if forced, and return the latest graph.

        None means nothing was due, or no scene ever arrived. A failed write raises SessionError and keeps the
        scene pending; the retry writes only what is missing, so a revision is never logged twice.
        """
        if self._scene is None or not (force or now >= self._due):
            return self.graph if force else None
        new = normalise(self._scene)
        old = self.graph or Graph((), ())
        lines = [
            json.dumps({"revision": self.revision + 1, "op": op, kind: list(item)})
            for kind, before, after in (("node", old.nodes, new.nodes), ("edge", old.edges, new.edges))
            for op, items in (("remove", set(before) - set(after)), ("add", set(after) - set(before)))
            for item in sorted(items)
        ]
        if lines:
            try:
                self.dir.mkdir(exist_ok=True)
                # ponytail: no reader replays this log, so a torn line from a crash is left as it is.
                with open(self.dir / "changes.jsonl", "a", encoding="utf-8") as f:
                    f.write("".join(line + "\n" for line in lines))
            except OSError as e:
                raise SessionError(f"cannot write the diagram log in {self.dir.name}: {e}") from e
            self.revision += 1
        if lines or self.graph is None:
            self.graph = new  # else the committed graph is reused as it is
        if self._saved < self.revision:
            graph = {"revision": self.revision, "nodes": [list(n) for n in self.graph.nodes],
                     "edges": [list(e) for e in self.graph.edges]}
            publish(self.dir / "graph.json", json.dumps(graph, indent=2) + "\n")
            self._saved = self.revision
        self._scene = None
        return self.graph
