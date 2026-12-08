"""Turns validated ratings into scores and a verdict. Pure arithmetic: the same session
always produces the same result."""

from __future__ import annotations

from .session import expected_items
from .types import Question, RoundResult, RoundSpec, Session, epoch_ms, mean, round2

HINT_PENALTY = 0.25
SKIPPED_PHASE_SCORE = 1
ABOVE_BAR_MARGIN = 0.5
NEAR_BAR_GAP = 0.5
SLOW_PACE = 1.25
"""A phase (or round) is slow when it takes more than this share of its time budget."""


def score_round(session: Session, spec: RoundSpec, question: Question, ended_at: str) -> RoundResult:
    per_dimension: dict[str, list[float]] = {}  # one value per phase that assessed the dimension
    hints_used = 0
    minutes_taken = 0.0
    minutes_budget = 0.0
    slow_phases: list[str] = []
    reached: set[str] = set()
    level = session["level"]

    for record in session["records"]:
        phase = next(p for p in spec["phases"] if p["id"] == record["phase"])
        hints_used += record["hintsUsed"]
        assessed = len(record["ratings"]) > 0
        if not assessed and not record["skipped"]:
            continue  # live phase with no answer yet: not assessed
        reached.add(phase["id"])
        if assessed:
            taken = (epoch_ms(record["endedAt"] or ended_at) - epoch_ms(record["startedAt"])) / 60_000
            minutes_taken += taken
            minutes_budget += phase["minutes"]
            if taken > phase["minutes"] * SLOW_PACE:
                slow_phases.append(phase["id"])

        for dim in phase["dimensions"]:
            if assessed:
                raw = mean([rating["scores"][dim] for rating in record["ratings"]])
                value = max(1, raw - HINT_PENALTY * record["hintsUsed"])
            else:
                value = SKIPPED_PHASE_SCORE
            per_dimension.setdefault(dim, []).append(value)

    dimension_scores: dict[str, float | None] = {}
    weighted = 0.0
    weight_sum = 0.0
    bar_weighted = 0.0
    below_bar: list[str] = []
    worst_gap = 0.0

    for dim in spec["dimensions"]:
        values = per_dimension.get(dim["id"])
        if not values:
            dimension_scores[dim["id"]] = None
            continue
        score = round2(mean(values))
        dimension_scores[dim["id"]] = score
        weighted += score * dim["weight"]
        bar_weighted += dim["bar"][level] * dim["weight"]
        weight_sum += dim["weight"]
        gap = dim["bar"][level] - score
        if gap > 0:
            below_bar.append(dim["id"])
            worst_gap = max(worst_gap, gap)

    overall = round2(weighted / weight_sum) if weight_sum > 0 else None
    incomplete = any(score is None for score in dimension_scores.values())

    if incomplete or overall is None:
        verdict = "incomplete"
    elif not below_bar:
        verdict = "above_bar" if overall >= bar_weighted / weight_sum + ABOVE_BAR_MARGIN else "at_bar"
    elif len(below_bar) == 1 and worst_gap <= NEAR_BAR_GAP:
        verdict = "near_bar"
    else:
        verdict = "below_bar"

    # Coverage counts only phases the candidate actually reached.
    ratings = [rating for record in session["records"] for rating in record["ratings"]]
    covered = list(dict.fromkeys(item for rating in ratings for item in rating["covered"]))
    expected = [item for item in expected_items(question, level) if item["phase"] in reached]
    missed = [item["id"] for item in expected if item["id"] not in covered]

    by_topic: dict[str, list[int]] = {}  # topic -> [hit, total]
    for item in expected:
        entry = by_topic.setdefault(item["topic"], [0, 0])
        entry[1] += 1
        if item["id"] in covered:
            entry[0] += 1

    # Depth the grader saw on a topic directly (follow-ups, resume questions): 1-4 mapped to 0-1.
    direct: dict[str, list[float]] = {}
    for rating in ratings:
        for topic, depth in (rating.get("topics") or {}).items():
            direct.setdefault(topic, []).append((depth - 1) / 3)

    topic_ratios: dict[str, float] = {}
    for topic in dict.fromkeys([*by_topic, *direct]):
        signals: list[float] = []
        if topic in by_topic:
            hit, total = by_topic[topic]
            signals.append(hit / total)
        if topic in direct:
            signals.append(mean(direct[topic]))
        topic_ratios[topic] = round2(mean(signals))

    return {
        "dimensionScores": dimension_scores,
        "overall": overall,
        "verdict": verdict,  # type: ignore[typeddict-item]
        "belowBar": below_bar,
        "coveredItems": covered,
        "missedItems": missed,
        "topicRatios": topic_ratios,
        "hintsUsed": hints_used,
        "pace": round2(minutes_taken / minutes_budget) if minutes_taken > 0 else None,
        "slowPhases": slow_phases,
    }
