"""The full picture of one person: every graded parameter, habit and topic of every round,
how they have done on it so far, and what to do about it. Derived from the profile each time
it is saved; never edited by hand."""

from __future__ import annotations

from .memory import next_topics, recurring_habits, topic_key, topic_statuses, topics_for
from .scoring import SLOW_PACE
from .types import Profile, RoundSpec, mean, round2

PARAMETER_WINDOW = 5
TREND_STEP = 0.25
PACE_NOTE = "Time taken divided by the time budget (1 = on budget). Measured by the clock, so it includes typing."


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parameter(dim: dict, recent: list, level: str) -> dict:
    scores = [s["dimensionScores"].get(dim["id"]) for s in recent]
    scores = [s for s in scores if _is_number(s)]
    bar = dim["bar"][level]
    average = round2(mean(scores)) if scores else None
    change = scores[-1] - scores[0] if len(scores) > 1 else None

    status = "not_assessed"
    if average is not None:
        status = "below_bar" if average < bar else "above_bar" if average >= bar + 0.5 else "at_bar"
    trend = None
    if change is not None:
        trend = "improving" if change >= TREND_STEP else "declining" if change <= -TREND_STEP else "steady"

    return {
        "id": dim["id"],
        "label": dim["label"],
        "bar": bar,
        "average": average,
        "last": scores[-1] if scores else None,
        "trend": trend,
        "status": status,
        "workOn": dim["workOn"],
    }


def _round(profile: Profile, spec: RoundSpec, today: str, recurring: set[str]) -> dict:
    sessions = [s for s in profile["sessions"] if s["round"] == spec["id"]]
    recent = sessions[-PARAMETER_WINDOW:]

    paces = [s.get("pace") for s in recent if _is_number(s.get("pace"))]
    pace_average = round2(mean(paces)) if paces else None
    phase_label = {p["id"]: p["label"] for p in spec["phases"]}
    slow_counts: dict[str, int] = {}
    for s in recent:
        for phase_id in s.get("slowPhases") or []:
            slow_counts[phase_id] = slow_counts.get(phase_id, 0) + 1
    slowest = sorted(slow_counts, key=lambda phase_id: -slow_counts[phase_id])

    status_of = {s["topic"]: s for s in topic_statuses(profile, spec, today)}
    gaps = profile.get("gaps") or {}

    topics = []
    for topic in topics_for(spec, profile.get("language")):
        status = status_of[topic["id"]]
        topics.append(
            {
                "id": topic["id"],
                "label": topic["label"],
                "area": topic["area"],
                "status": status["bucket"],
                "score": status["average"],  # 0-1 over the last few times the topic came up
                "timesPractised": status["timesPractised"],
                "lastPractised": status["lastSeen"],
                "missed": gaps.get(topic_key(spec["id"], topic["id"]), []),
                "workOn": topic["workOn"],
            }
        )

    return {
        "round": spec["id"],
        "label": spec["label"],
        "sessions": len(sessions),
        "parameters": [_parameter(dim, recent, profile["level"]) for dim in spec["dimensions"]],  # type: ignore[arg-type]
        "pace": {
            "average": pace_average,
            "status": "not_measured" if pace_average is None else "slow" if pace_average > SLOW_PACE else "on_time",
            "slowPhases": [phase_label.get(phase_id, phase_id) for phase_id in slowest],
            "note": PACE_NOTE,
        },
        "habits": [
            {
                "id": h["id"],
                "label": h["label"],
                "kind": h["kind"],
                "timesSeen": profile["habitCounts"].get(h["id"], 0),
                "recurring": h["id"] in recurring,
                **({"fix": h["fix"]} if h.get("fix") else {}),
            }
            for h in spec["habits"]
        ],
        "topics": topics,
        "workOnNext": [s["label"] for s in next_topics(profile, spec, today)],
    }


def build_skill_map(profile: Profile, specs: list[RoundSpec], today: str) -> dict:
    recurring = set(recurring_habits(profile))
    return {
        "generated": today,
        "level": profile["level"],
        "targetRole": profile["targetRole"],
        "rounds": [_round(profile, spec, today, recurring) for spec in specs],
    }
