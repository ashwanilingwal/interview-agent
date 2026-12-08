"""Long-term memory. The profile is bounded: old sessions are folded into topic observations
and habit counts, then dropped. Nothing here stores answers or code."""

from __future__ import annotations

import re
from typing import TypedDict

from .session import expected_items
from .types import (
    Profile,
    Question,
    Resume,
    RoundResult,
    RoundSpec,
    Session,
    SessionDigest,
    Topic,
    TopicBucket,
    epoch_ms,
    level_index,
    number,
    round2,
)

MAX_SESSIONS = 20
MAX_OBSERVATIONS = 5
BUCKET_WINDOW = 3
STALE_DAYS = 30
MAX_STRENGTHS = 3
MAX_WEAKNESSES = 5
HABIT_WINDOW = 5
HABIT_RECURRING = 2
STRONG_RATIO = 0.75
DEVELOPING_RATIO = 0.4
COVERED_RATIO = 0.5
MAX_GAPS = 3
MAX_RESUME_SKILLS = 30
MAX_RESUME_PROJECTS = 6
MAX_PROJECT_TECH = 8
RESUME_TEXT_MAX = 200

LESSON_MINUTES: dict[str, int] = {"unseen": 15, "weak": 10, "stale": 5, "developing": 5, "strong": 5}
"""How long a lesson on a topic should take, from how well the person knows it."""
QUIZ_MIN = 3
QUIZ_MAX = 5


def new_profile(now: str, level: str = "mid", mode: str = "coach") -> Profile:
    return {
        "version": 1,
        "level": level,  # type: ignore[typeddict-item]
        "mode": mode,  # type: ignore[typeddict-item]
        "targetRole": None,
        "language": None,
        "createdAt": now,
        "updatedAt": now,
        "sessionsTotal": 0,
        "topics": {},
        "habitCounts": {},
        "questionsAsked": [],
        "sessions": [],
    }


def topic_key(round_id: str, topic: str) -> str:
    return f"{round_id}:{topic}"


def build_digest(*, session: Session, question: Question, result: RoundResult, date: str) -> SessionDigest:
    """Compacts a finished session into the few facts worth keeping."""
    ratings = [rating for record in session["records"] for rating in record["ratings"]]
    # The same quote is often cited for several answers; keep each once.
    seen: set[str] = set()
    evidence = []
    for item in (e for rating in ratings for e in rating["evidence"]):
        key = f"{item['kind']}:{item['quote'].strip().lower()}"
        if key not in seen:
            seen.add(key)
            evidence.append(item)

    def pick(kind: str, limit: int):
        return [e for e in evidence if e["kind"] == kind][:limit]

    topics = result["topicRatios"]
    return {
        "id": session["id"],
        "date": date,
        "round": session["round"],
        "questionId": question["id"],
        "questionTitle": question["title"],
        "level": session["level"],
        "mode": session["mode"],
        "overall": result["overall"],
        "verdict": result["verdict"],
        "dimensionScores": result["dimensionScores"],
        "strengths": pick("strength", MAX_STRENGTHS),
        "weaknesses": pick("weakness", MAX_WEAKNESSES),
        "habits": list(dict.fromkeys(h for rating in ratings for h in rating.get("habits") or [])),
        "topicsCovered": [t for t, ratio in topics.items() if ratio >= COVERED_RATIO],
        "topicsMissed": [t for t, ratio in topics.items() if ratio < COVERED_RATIO],
        "hintsUsed": result["hintsUsed"],
        "pace": result["pace"],
        "slowPhases": result["slowPhases"],
    }


def apply_digest(profile: Profile, digest: SessionDigest, result: RoundResult, question: Question, now: str) -> Profile:
    """Folds a session into the profile and applies the caps."""
    topics = dict(profile["topics"])
    for topic, ratio in result["topicRatios"].items():
        key = topic_key(digest["round"], topic)
        topics[key] = [*topics.get(key, []), {"date": digest["date"], "ratio": ratio}][-MAX_OBSERVATIONS:]

    # Per topic, remember the latest points missed; a point covered later is cleared.
    gaps = dict(profile.get("gaps") or {})
    for item in question["checklist"]:
        key = topic_key(digest["round"], item["topic"])
        kept = [text for text in gaps.get(key, []) if text != item["text"]]
        if item["id"] in result["missedItems"]:
            gaps[key] = [*kept, item["text"]][-MAX_GAPS:]
        elif item["id"] in result["coveredItems"]:
            gaps[key] = kept
        if key in gaps and not gaps[key]:
            del gaps[key]

    habit_counts = dict(profile["habitCounts"])
    for habit in digest["habits"]:
        habit_counts[habit] = habit_counts.get(habit, 0) + 1

    asked = [q for q in profile["questionsAsked"] if q != digest["questionId"]]
    return {
        **profile,
        "updatedAt": now,
        "sessionsTotal": profile["sessionsTotal"] + 1,
        "topics": topics,
        "gaps": gaps,
        "habitCounts": habit_counts,
        "questionsAsked": [*asked, digest["questionId"]],
        "sessions": [*profile["sessions"], digest][-MAX_SESSIONS:],
    }


def topics_for(spec: RoundSpec, language: str | None) -> list[Topic]:
    """Topics of a round, minus those tied to a coding language the person does not use."""
    lang = (language or "").strip().lower()
    return [t for t in spec["topics"] if not t.get("language") or not lang or t["language"] == lang]


def _clip(text: object, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def compact_resume(years: object = None, skills: list[str] | None = None, projects: list[dict] | None = None) -> Resume:
    """Trims a resume summary to the caps so the profile stays small."""
    valid_years = isinstance(years, (int, float)) and not isinstance(years, bool) and years >= 0
    clipped_skills = dict.fromkeys(_clip(s, 40) for s in skills or [])
    return {
        "years": number(years) if valid_years else None,  # type: ignore[arg-type]
        "skills": [s for s in clipped_skills if s][:MAX_RESUME_SKILLS],
        "projects": [
            {
                "name": _clip(p.get("name"), 60),
                "what": _clip(p.get("what"), RESUME_TEXT_MAX),
                "tech": [t for t in (_clip(t, 40) for t in p.get("tech") or []) if t][:MAX_PROJECT_TECH],
            }
            for p in (projects or [])[:MAX_RESUME_PROJECTS]
        ],
    }


def resume_claims(resume: Resume | None, spec: RoundSpec, language: str | None) -> list[Topic]:
    """Topics of this round that the resume claims experience with, matched on topic aliases."""
    if not resume:
        return []
    raw = [*resume["skills"], *(tech for project in resume["projects"] for tech in project["tech"])]
    terms = [f" {re.sub(r'[^a-z0-9+#]+', ' ', term.lower()).strip()} " for term in raw]
    return [
        topic
        for topic in topics_for(spec, language)
        if any(f" {alias} " in term for alias in topic.get("aliases") or [] for term in terms)
    ]


def apply_observation(profile: Profile, round_id: str, topic: str, ratio: float, date: str, now: str) -> Profile:
    """Records a quiz result as one more observation of a topic."""
    key = topic_key(round_id, topic)
    observations = [*profile["topics"].get(key, []), {"date": date, "ratio": ratio}][-MAX_OBSERVATIONS:]
    return {**profile, "topics": {**profile["topics"], key: observations}, "updatedAt": now}  # type: ignore[typeddict-item]


def _days_between(start: str, end: str) -> int:
    return int((epoch_ms(end) - epoch_ms(start)) // 86_400_000)


class TopicStatus(TypedDict):
    topic: str
    label: str
    area: str
    timesPractised: int
    bucket: TopicBucket
    average: float | None
    lastSeen: str | None


def topic_statuses(profile: Profile, spec: RoundSpec, today: str) -> list[TopicStatus]:
    statuses: list[TopicStatus] = []
    for topic in topics_for(spec, profile.get("language")):
        observations = profile["topics"].get(topic_key(spec["id"], topic["id"]), [])
        base = {"topic": topic["id"], "label": topic["label"], "area": topic["area"], "timesPractised": len(observations)}
        if not observations:
            statuses.append({**base, "bucket": "unseen", "average": None, "lastSeen": None})  # type: ignore[typeddict-item]
            continue
        recent = observations[-BUCKET_WINDOW:]
        average = round2(sum(o["ratio"] for o in recent) / len(recent))
        last_seen = observations[-1]["date"]

        if average < DEVELOPING_RATIO:
            bucket = "weak"
        elif _days_between(last_seen, today) > STALE_DAYS:
            bucket = "stale"
        else:
            bucket = "strong" if average >= STRONG_RATIO else "developing"
        statuses.append({**base, "bucket": bucket, "average": average, "lastSeen": last_seen})  # type: ignore[typeddict-item]
    return statuses


def recurring_habits(profile: Profile) -> list[str]:
    """Habits seen in at least HABIT_RECURRING of the last HABIT_WINDOW sessions."""
    counts: dict[str, int] = {}
    for session in profile["sessions"][-HABIT_WINDOW:]:
        for habit in session["habits"]:
            counts[habit] = counts.get(habit, 0) + 1
    return [habit for habit, count in counts.items() if count >= HABIT_RECURRING]


STUDY_ORDER: tuple[TopicBucket, ...] = ("weak", "stale", "developing", "unseen")


def next_topics(profile: Profile, spec: RoundSpec, today: str, limit: int = 5) -> list[TopicStatus]:
    """What to work on next, most urgent first."""
    statuses = topic_statuses(profile, spec, today)
    return [s for bucket in STUDY_ORDER for s in statuses if s["bucket"] == bucket][:limit]


NEED_WEIGHT: dict[str, int] = {"weak": 3, "stale": 2, "unseen": 1, "developing": 1, "strong": 0}


def pick_question(profile: Profile, questions: list[Question], spec: RoundSpec, level: str, today: str) -> Question | None:
    """Deterministic question choice: never-asked questions first, then the one that exercises
    the topics this person most needs. Ties keep question-bank order. When everything has been
    asked, the one asked longest ago comes back."""
    eligible = [q for q in questions if level_index(q["minLevel"]) <= level_index(level)]
    if not eligible:
        return None

    asked = profile["questionsAsked"]
    fresh = [q for q in eligible if q["id"] not in asked]
    if not fresh:
        return min(eligible, key=lambda q: asked.index(q["id"]))

    need = {s["topic"]: NEED_WEIGHT[s["bucket"]] for s in topic_statuses(profile, spec, today)}

    def score(question: Question) -> int:
        return sum(need.get(topic, 0) for topic in {item["topic"] for item in expected_items(question, level)})

    return max(fresh, key=score)  # max() keeps the first of equal scores
