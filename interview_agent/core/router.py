"""Deterministic routing: an explicit round always wins; otherwise keyword rules over the
free-text request; otherwise ask. No model call decides which round runs."""

from __future__ import annotations

import re
from typing import Literal, TypedDict

from .types import ROUND_IDS, RoundId


class Route(TypedDict, total=False):
    kind: Literal["round", "ask"]
    round: RoundId
    via: Literal["explicit", "rules", "loop"]
    candidates: list[RoundId]


ALIASES: dict[str, RoundId] = {
    "hld": "hld",
    "high level design": "hld",
    "system design": "hld",
    "lld": "lld",
    "low level design": "lld",
    "object oriented design": "lld",
    "ood": "lld",
    "machine coding": "machine_coding",
    "dsa": "dsa",
    "data structures and algorithms": "dsa",
    "coding": "dsa",
    "behavioural": "behavioural",
    "behavioral": "behavioural",
    "hr": "behavioural",
}

RULES: list[tuple[RoundId, re.Pattern[str]]] = [
    ("hld", re.compile(r"\b(hld|high[\s-]?level design|system design|distributed systems?|scalab\w*)\b")),
    ("lld", re.compile(r"\b(lld|low[\s-]?level design|object[\s-]?oriented|ood|class design|class diagram|design patterns?)\b")),
    ("machine_coding", re.compile(r"\bmachine[\s-]?coding\b")),
    ("dsa", re.compile(r"\b(dsa|data structures?|algorithms?|leetcode|arrays?|linked lists?|trees?|graphs?|dynamic programming)\b")),
    ("behavioural", re.compile(r"\b(behaviou?ral|hr round|star (method|format)|tell me about a time|leadership principles?|culture fit)\b")),
]


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", text.lower())).strip()


def resolve_round(round: str | None = None, request: str | None = None) -> Route:
    if round:
        key = _normalise(round)
        direct = ALIASES.get(key) or ALIASES.get(re.sub(r" round$", "", key))
        if direct:
            return {"kind": "round", "round": direct, "via": "explicit"}

    text = _normalise(f"{round or ''} {request or ''}")
    if not text:
        return {"kind": "ask", "candidates": list(ROUND_IDS)}

    matches = [round_id for round_id, pattern in RULES if pattern.search(text)]
    if len(matches) == 1:
        return {"kind": "round", "round": matches[0], "via": "rules"}
    return {"kind": "ask", "candidates": matches if len(matches) > 1 else list(ROUND_IDS)}
