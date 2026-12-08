"""The phase machine for one round. Every function is pure: it takes a session and returns a
new one. Code, not the model, decides which phase is live and what counts."""

from __future__ import annotations

import re

from .types import ChecklistItem, Phase, PhaseRecord, Question, Rating, RoundSpec, Session, level_index

QUOTE_MIN = 10
QUOTE_MAX = 160
NOTE_MAX = 160
MAX_HINT_RUNG = 3


def _empty_record(phase: str, started_at: str) -> PhaseRecord:
    return {"phase": phase, "answers": [], "ratings": [], "hintsUsed": 0, "skipped": False, "startedAt": started_at, "endedAt": None}


def create_session(*, id: str, spec: RoundSpec, question: Question, level: str, mode: str, started_at: str) -> Session:
    return {
        "id": id,
        "round": spec["id"],
        "questionId": question["id"],
        "level": level,  # type: ignore[typeddict-item]
        "mode": mode,  # type: ignore[typeddict-item]
        "startedAt": started_at,
        "phaseIndex": 0,
        "records": [_empty_record(spec["phases"][0]["id"], started_at)],
    }


def current_phase(session: Session, spec: RoundSpec) -> Phase | None:
    """The live phase, or None once every phase has been passed."""
    index = session["phaseIndex"]
    return spec["phases"][index] if index < len(spec["phases"]) else None


def expected_items(question: Question, level: str) -> list[ChecklistItem]:
    """Checklist items this level is expected to cover."""
    return [item for item in question["checklist"] if level_index(item["fromLevel"]) <= level_index(level)]


def covered_ids(session: Session) -> set[str]:
    return {item for record in session["records"] for rating in record["ratings"] for item in rating["covered"]}


def _normalise(text: str) -> str:
    text = text.lower().replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


def _is_score(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return float(value).is_integer() and 1 <= value <= 4


def _replace_record(session: Session, phase_id: str, **changes: object) -> list[PhaseRecord]:
    return [{**record, **changes} if record["phase"] == phase_id else record for record in session["records"]]  # type: ignore[misc]


def validate_rating(*, spec: RoundSpec, question: Question, phase: Phase, answers: list[str], rating: Rating) -> list[str]:
    """Returns the reasons a rating is not acceptable; empty means valid.

    `answers` is every answer given so far in the session, including the one being rated.
    """
    errors: list[str] = []
    scores = rating.get("scores") or {}

    for dim in phase["dimensions"]:
        if not _is_score(scores.get(dim)):
            errors.append(f"scores.{dim} must be an integer from 1 to 4")
    for dim in scores:
        if dim not in phase["dimensions"]:
            errors.append(f'scores.{dim} is not rated in phase "{phase["id"]}" (rate only: {", ".join(phase["dimensions"])})')

    item_ids = {item["id"] for item in question["checklist"]}
    for item_id in rating.get("covered") or []:
        if item_id not in item_ids:
            errors.append(f'covered: "{item_id}" is not a checklist id of this question')

    habit_ids = {habit["id"] for habit in spec["habits"]}
    for habit_id in rating.get("habits") or []:
        if habit_id not in habit_ids:
            errors.append(f'habits: "{habit_id}" is not a known habit id')

    topic_ids = {topic["id"] for topic in spec["topics"]}
    for topic_id, depth in (rating.get("topics") or {}).items():
        if topic_id not in topic_ids:
            errors.append(f'topics: "{topic_id}" is not a topic id of this round')
        elif not _is_score(depth):
            errors.append(f"topics.{topic_id} must be an integer from 1 to 4")

    evidence = rating.get("evidence") or []
    if not evidence:
        errors.append("evidence: at least one quote is required")
    haystack = [_normalise(answer) for answer in answers]
    for i, item in enumerate(evidence):
        quote = str(item.get("quote", "")).strip()
        if "\n" in quote:
            errors.append(f"evidence[{i}].quote must be a single line")
        if not QUOTE_MIN <= len(quote) <= QUOTE_MAX:
            errors.append(f"evidence[{i}].quote must be {QUOTE_MIN}-{QUOTE_MAX} characters")
        if not any(_normalise(quote) in answer for answer in haystack):
            errors.append(f"evidence[{i}].quote is not a verbatim excerpt of the candidate's answer")
        if len(str(item.get("note", ""))) > NOTE_MAX:
            errors.append(f"evidence[{i}].note must be at most {NOTE_MAX} characters")

    return errors


def record_answer(*, session: Session, spec: RoundSpec, question: Question, answer: str, rating: Rating) -> tuple[Session | None, list[str]]:
    """Returns (new session, []) when the rating is accepted, or (None, errors)."""
    phase = current_phase(session, spec)
    if phase is None:
        return None, ["all phases are complete; call end_round"]
    if not answer.strip():
        return None, ["answer is empty"]

    answers = [a for record in session["records"] for a in record["answers"]] + [answer]
    errors = validate_rating(spec=spec, question=question, phase=phase, answers=answers, rating=rating)
    if errors:
        return None, errors

    records = [
        {**record, "answers": [*record["answers"], answer], "ratings": [*record["ratings"], rating]}
        if record["phase"] == phase["id"]
        else record
        for record in session["records"]
    ]
    return {**session, "records": records}, []  # type: ignore[typeddict-item]


def attach_text(session: Session, spec: RoundSpec, text: str) -> Session | None:
    """Adds text the candidate produced outside an answer (a whiteboard summary) to the live
    phase, so it can be quoted as evidence. It carries no rating of its own."""
    phase = current_phase(session, spec)
    if phase is None or not text.strip():
        return None
    records = [
        {**record, "answers": [*record["answers"], text]} if record["phase"] == phase["id"] else record
        for record in session["records"]
    ]
    return {**session, "records": records}  # type: ignore[typeddict-item]


def take_hint(session: Session, spec: RoundSpec, question: Question) -> tuple[Session, int, str] | None:
    """Hint ladder for the live phase: (new session, rung, hint).

    Rung 1 is a nudge, rung 2 names a topic the candidate has not touched, rung 3 states what
    a strong answer contains.
    """
    phase = current_phase(session, spec)
    if phase is None:
        return None
    record = next(r for r in session["records"] if r["phase"] == phase["id"])
    rung = min(record["hintsUsed"] + 1, MAX_HINT_RUNG)

    covered = covered_ids(session)
    open_item = next(
        (item for item in expected_items(question, session["level"]) if item["phase"] == phase["id"] and item["id"] not in covered),
        None,
    )

    if rung == 1:
        hint = phase["nudge"]
    elif open_item is None:
        hint = "You have covered what this phase expects. Consider moving on."
    elif rung == 2:
        topic = next((t for t in spec["topics"] if t["id"] == open_item["topic"]), None)
        hint = f"Think about {(topic['label'] if topic else open_item['topic']).lower()}."
    else:
        hint = f"A strong answer here: {open_item['text']}."

    records = _replace_record(session, phase["id"], hintsUsed=record["hintsUsed"] + 1)
    return {**session, "records": records}, rung, hint  # type: ignore[typeddict-item]


def advance_phase(session: Session, spec: RoundSpec, now: str) -> tuple[Session, bool, bool] | None:
    """Moves to the next phase: (new session, skipped, finished).

    `skipped` is True when the phase that was just left had no rated answer.
    """
    phase = current_phase(session, spec)
    if phase is None:
        return None
    leaving = next(r for r in session["records"] if r["phase"] == phase["id"])
    skipped = len(leaving["ratings"]) == 0

    next_index = session["phaseIndex"] + 1
    has_next = next_index < len(spec["phases"])
    records = _replace_record(session, phase["id"], skipped=skipped, endedAt=now)
    if has_next:
        records.append(_empty_record(spec["phases"][next_index]["id"], now))

    return {**session, "phaseIndex": next_index, "records": records}, skipped, not has_next  # type: ignore[typeddict-item]
