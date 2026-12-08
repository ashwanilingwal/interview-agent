"""An interview loop: several rounds chosen by the person, taken in separate sittings.

The loop only records which rounds are done and their results; each round is still an ordinary
session. The combined verdict is arithmetic, never a model's opinion.
"""

from __future__ import annotations

from .types import Loop, LoopSummary, RoundId, SessionDigest, mean, round2

MAX_LOOPS = 5

LOOP_ORDER: tuple[RoundId, ...] = ("dsa", "lld", "machine_coding", "hld", "behavioural")
"""The order a full loop runs in when the person asks for "all"."""

LOOP_VERDICT_LABEL: dict[str, str] = {
    "ready": "Ready: every round at or above the bar",
    "close": "Close: one weak round or only near misses",
    "not_ready": "Not ready yet: more than one round under the bar",
    "incomplete": "Incomplete: not every round was finished",
}


def new_loop(id: str, rounds: list[RoundId], date: str) -> Loop:
    return {"id": id, "startedOn": date, "rounds": list(dict.fromkeys(rounds)), "done": []}


def pending_rounds(loop: Loop) -> list[RoundId]:
    done = {entry["round"] for entry in loop["done"]}
    return [round_id for round_id in loop["rounds"] if round_id not in done]


def record_round(loop: Loop, digest: SessionDigest) -> Loop:
    """Adds a finished round. A round taken twice keeps only its latest result."""
    if digest["round"] not in loop["rounds"]:
        return loop
    entry = {
        "round": digest["round"],
        "date": digest["date"],
        "verdict": digest["verdict"],
        "overall": digest["overall"],
        "questionTitle": digest["questionTitle"],
    }
    others = [d for d in loop["done"] if d["round"] != digest["round"]]
    return {**loop, "done": [*others, entry]}  # type: ignore[typeddict-item]


def summarise_loop(loop: Loop, date: str) -> LoopSummary:
    """ready: every round at or above the bar. close: one round under the bar, or only near
    misses. not_ready: more than that. incomplete: a round was not finished."""
    scores = [d["overall"] for d in loop["done"] if d["overall"] is not None]
    overall = round2(mean(scores)) if scores else None

    below = sum(1 for d in loop["done"] if d["verdict"] == "below_bar")
    near = sum(1 for d in loop["done"] if d["verdict"] == "near_bar")
    if pending_rounds(loop) or any(d["verdict"] == "incomplete" for d in loop["done"]):
        verdict = "incomplete"
    elif below == 0 and near == 0:
        verdict = "ready"
    elif below == 0 or (below == 1 and near == 0):
        verdict = "close"
    else:
        verdict = "not_ready"

    return {**loop, "finishedOn": date, "overall": overall, "verdict": verdict}  # type: ignore[typeddict-item]
