"""The rounds and questions that exist, loaded once from the JSON files under `data/`.

Adding a round = add `data/rounds/<id>.json` and `data/questions/<id>.json`, then list the id
in ROUND_FILES. The files ship inside the package, so this is packaged data, not user disk I/O.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources

from .types import Question, RoundId, RoundSpec

# Order shown to the person and used in the skill map.
ROUND_FILES: tuple[RoundId, ...] = ("hld", "lld", "machine_coding", "dsa", "behavioural")


def _load(kind: str, round_id: str):
    path = resources.files("interview_agent") / "data" / kind / f"{round_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def _rounds() -> dict[str, RoundSpec]:
    return {round_id: _load("rounds", round_id) for round_id in ROUND_FILES}


@cache
def _questions() -> tuple[Question, ...]:
    return tuple(q for round_id in ROUND_FILES for q in _load("questions", round_id))


def available_rounds() -> list[RoundId]:
    return list(_rounds())  # type: ignore[arg-type]


def get_round(round_id: str) -> RoundSpec | None:
    return _rounds().get(round_id)


def all_rounds() -> list[RoundSpec]:
    return list(_rounds().values())


def questions_for(round_id: str) -> list[Question]:
    return [q for q in _questions() if q["round"] == round_id]


def get_question(question_id: str) -> Question | None:
    return next((q for q in _questions() if q["id"] == question_id), None)
