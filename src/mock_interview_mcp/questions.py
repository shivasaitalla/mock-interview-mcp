import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, Field, StrictInt, StrictStr, ValidationError, model_validator

from .paths import content_root

Level = Literal["L1", "L2", "L3", "L4"]
Kind = Literal["convergent", "divergent"]
Dimension = Literal["D1", "D2", "D3", "D4", "D5", "D6", "D7"]
NonEmpty = Annotated[str, Field(min_length=1)]

_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class QuestionError(ValueError):
    pass


class ChecklistItem(BaseModel):
    id: str
    item: str
    level: Level | None
    kind: Kind
    # Internal: persisted with the session for grading, never shown by interviewer_view.
    dimension: Dimension | None = None


class KeyItem(BaseModel):
    item: NonEmpty
    level: Level | None = None
    kind: Kind
    dimension: Dimension
    note: str | None = None
    citation: str | None = None


class Estimation(BaseModel):
    load_bearing: list[KeyItem]
    key_space: list[KeyItem]


class AcceptableFamily(BaseModel):
    name: NonEmpty
    level: Level
    costs: str
    senior_signal: str
    weak_answer: str | None = None


class IdGeneration(BaseModel):
    kind: Kind
    dimension: Dimension
    acceptable_families: list[AcceptableFamily]
    reject_with_reason: list[KeyItem]
    encoding: list[KeyItem]


class Probe(BaseModel):
    probe: NonEmpty
    kind: Kind
    dimension: Dimension
    level: Level | None = None
    levels: dict[Level, str] | None = None
    note: str | None = None
    acceptable: list[str] | None = None
    expected: str | None = None
    weak_answer: str | None = None
    trap: str | None = None
    staff_signal: str | None = None
    above_the_material: str | None = None

    @model_validator(mode="after")
    def _has_level(self) -> "Probe":
        if self.level is None and not self.levels:
            raise ValueError("needs a level or a nonempty levels mapping")
        return self

    @property
    def lowest_level(self) -> Level:
        return self.level or min(self.levels)


class FailureMode(BaseModel):
    item: NonEmpty
    dimension: Dimension


class Question(BaseModel):
    id: NonEmpty
    title: NonEmpty
    type: Literal["system-design"]
    duration_minutes: Annotated[StrictInt, Field(gt=0)]
    prompt: NonEmpty
    interviewer_facts: dict[str, StrictStr | StrictInt]
    scoping_questions: list[KeyItem]
    estimation: Estimation
    id_generation: IdGeneration
    storage_and_reads: list[KeyItem]
    detail_probes: list[Probe]
    failure_modes: list[FailureMode]
    # Judge-only items graded from the board frozen at end_interview, ids diagram_items.1..n; never in the checklist.
    diagram_items: list[KeyItem] = []

    def checklist(self) -> list[ChecklistItem]:
        sections = [
            ("scoping_questions.", self.scoping_questions),
            ("estimation.load-bearing-", self.estimation.load_bearing),
            ("estimation.key-space-", self.estimation.key_space),
            ("id_generation.reject-with-reason-", self.id_generation.reject_with_reason),
            ("id_generation.encoding-", self.id_generation.encoding),
            ("storage_and_reads.", self.storage_and_reads),
        ]
        rows = [
            ChecklistItem(id=f"{prefix}{i}", item=k.item, level=k.level, kind=k.kind, dimension=k.dimension)
            for prefix, items in sections
            for i, k in enumerate(items, 1)
        ]
        rows += [
            ChecklistItem(
                id=f"detail_probes.{i}", item=p.probe, level=p.lowest_level, kind=p.kind, dimension=p.dimension
            )
            for i, p in enumerate(self.detail_probes, 1)
        ]
        return rows

    def interviewer_view(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt,
            "duration_minutes": self.duration_minutes,
            "interviewer_facts": dict(self.interviewer_facts),
            "checklist": [row.model_dump(exclude={"dimension"}) for row in self.checklist()],
            "probes": [p.probe for p in self.detail_probes],
        }


def _questions_dir() -> Path:
    return content_root() / "questions"


def list_questions() -> list[str]:
    return sorted(p.stem for p in _questions_dir().glob("*.yaml") if p.is_file() and _ID.fullmatch(p.stem))


def load_question(question_id: str) -> Question:
    # The id pattern alone keeps lookups inside questions/: no slashes, dots or leading hyphens.
    if not _ID.fullmatch(question_id):
        raise QuestionError(f"invalid question id {question_id!r}: use lowercase letters, digits and hyphens")
    path = _questions_dir() / f"{question_id}.yaml"
    if not path.is_file():
        available = ", ".join(list_questions()) or "none"
        raise QuestionError(f"unknown question {question_id!r}; available: {available}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise QuestionError(f"{path.name}: {e}") from e
    try:
        question = Question.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(map(str, err['loc'])) or '<root>'}: {err['msg']}" for err in e.errors()
        )
        raise QuestionError(f"{path.name}: {problems}") from e
    if question.id != question_id:
        raise QuestionError(f"{path.name}: id {question.id!r} does not match the file name {question_id!r}")
    return question
