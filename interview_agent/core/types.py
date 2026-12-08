"""Shared shapes for the engine. Pure data: no I/O, no model calls.

Everything here is a plain JSON-compatible dict, described with TypedDict. The key names are
the ones used in the data files, in `profile.json` and in tool results, so they stay camelCase.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Literal, NotRequired, TypedDict

Level = Literal["fresher", "mid", "senior", "staff"]
RoundId = Literal["hld", "lld", "machine_coding", "dsa", "behavioural"]
Mode = Literal["coach", "exam"]
Verdict = Literal["above_bar", "at_bar", "near_bar", "below_bar", "incomplete"]
TopicBucket = Literal["strong", "developing", "weak", "unseen", "stale"]
LoopVerdict = Literal["ready", "close", "not_ready", "incomplete"]

LEVELS: tuple[Level, ...] = ("fresher", "mid", "senior", "staff")
ROUND_IDS: tuple[RoundId, ...] = ("hld", "lld", "machine_coding", "dsa", "behavioural")
MODES: tuple[Mode, ...] = ("coach", "exam")


def level_index(level: str) -> int:
    return LEVELS.index(level)  # type: ignore[arg-type]


def number(value: float) -> float | int:
    """A whole number as an int, so stored files read `2` and not `2.0`."""
    return int(value) if float(value).is_integer() else value


def round2(value: float) -> float | int:
    """Round half up to two decimals (Python's own round() rounds half to even)."""
    return number(math.floor(value * 100 + 0.5) / 100)


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def epoch_ms(iso: str) -> float:
    """Milliseconds since the epoch for an ISO date or date-time; no zone means UTC."""
    parsed = datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp() * 1000


class Dimension(TypedDict):
    """One scored axis of a round. Scores are 1-4; `bar` is the minimum expected per level."""

    id: str
    label: str
    bar: dict[str, int]
    weight: float
    workOn: str


class Phase(TypedDict):
    id: str
    label: str
    goal: str
    dimensions: list[str]
    nudge: str
    minutes: int
    expects: NotRequired[Literal["code"]]


class Topic(TypedDict):
    id: str
    label: str
    area: str
    workOn: str
    aliases: NotRequired[list[str]]
    language: NotRequired[Literal["java", "python"]]


class Habit(TypedDict):
    id: str
    label: str
    kind: Literal["good", "bad"]
    fix: NotRequired[str]


class RoundSpec(TypedDict):
    id: RoundId
    label: str
    phases: list[Phase]
    dimensions: list[Dimension]
    topics: list[Topic]
    habits: list[Habit]
    resumeRule: NotRequired[str]
    rules: NotRequired[list[str]]
    needsLanguage: NotRequired[bool]


class ChecklistItem(TypedDict):
    """Something a good answer contains. Expected only from `fromLevel` upwards."""

    id: str
    phase: str
    topic: str
    text: str
    fromLevel: Level


class Question(TypedDict):
    id: str
    round: RoundId
    title: str
    prompt: str
    minLevel: Level
    checklist: list[ChecklistItem]
    phasePrompts: NotRequired[dict[str, str]]


class Evidence(TypedDict):
    quote: str
    kind: Literal["strength", "weakness"]
    note: str


class Rating(TypedDict):
    """What the grader submits for one answer. Validated in `session.py` before it counts."""

    scores: dict[str, int]
    covered: list[str]
    evidence: list[Evidence]
    habits: list[str]
    topics: NotRequired[dict[str, int]]


class PhaseRecord(TypedDict):
    phase: str
    answers: list[str]  # live session only, for the evidence check; never persisted
    ratings: list[Rating]
    hintsUsed: int
    skipped: bool
    startedAt: str
    endedAt: str | None


class Session(TypedDict):
    id: str
    round: RoundId
    questionId: str
    level: Level
    mode: Mode
    startedAt: str
    phaseIndex: int
    records: list[PhaseRecord]


class RoundResult(TypedDict):
    dimensionScores: dict[str, float | None]
    overall: float | None
    verdict: Verdict
    belowBar: list[str]
    coveredItems: list[str]
    missedItems: list[str]
    topicRatios: dict[str, float]
    hintsUsed: int
    pace: float | None
    slowPhases: list[str]


class SessionDigest(TypedDict):
    id: str
    date: str
    round: RoundId
    questionId: str
    questionTitle: str
    level: Level
    mode: Mode
    overall: float | None
    verdict: Verdict
    dimensionScores: dict[str, float | None]
    strengths: list[Evidence]
    weaknesses: list[Evidence]
    habits: list[str]
    topicsCovered: list[str]
    topicsMissed: list[str]
    hintsUsed: int
    pace: NotRequired[float | None]
    slowPhases: NotRequired[list[str]]


class TopicObservation(TypedDict):
    date: str
    ratio: float


class ResumeProject(TypedDict):
    name: str
    what: str
    tech: list[str]


class Resume(TypedDict):
    """Compact facts taken from the resume. The resume text itself is never stored."""

    years: float | None
    skills: list[str]
    projects: list[ResumeProject]


class LoopRoundResult(TypedDict):
    round: RoundId
    date: str
    verdict: Verdict
    overall: float | None
    questionTitle: str


class Loop(TypedDict):
    """Several rounds taken as one interview loop, in separate sittings."""

    id: str
    startedOn: str
    rounds: list[RoundId]
    done: list[LoopRoundResult]


class LoopSummary(Loop):
    finishedOn: str
    overall: float | None
    verdict: LoopVerdict


class Profile(TypedDict):
    """The whole long-term memory. Bounded: see `memory.py` for the caps."""

    version: int
    level: Level
    mode: Mode
    targetRole: str | None
    language: str | None
    resume: NotRequired[Resume | None]  # absent = never asked; None = no resume to share
    createdAt: str
    updatedAt: str
    sessionsTotal: int
    topics: dict[str, list[TopicObservation]]  # key = "<round>:<topic id>"
    gaps: NotRequired[dict[str, list[str]]]
    habitCounts: dict[str, int]
    questionsAsked: list[str]
    sessions: list[SessionDigest]
    loop: NotRequired[Loop | None]
    loops: NotRequired[list[LoopSummary]]
