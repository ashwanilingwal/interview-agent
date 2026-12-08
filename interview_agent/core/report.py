"""Renders the readable report from the profile. Generated, never edited by hand."""

from __future__ import annotations

from .loop import LOOP_VERDICT_LABEL, pending_rounds
from .memory import recurring_habits
from .skillmap import build_skill_map
from .types import Profile, RoundSpec, number

BUCKET_LABEL: dict[str, str] = {
    "strong": "Strong",
    "developing": "Developing",
    "weak": "Weak",
    "stale": "Stale (not practised recently)",
    "unseen": "Not yet covered",
}

VERDICT_LABEL: dict[str, str] = {
    "above_bar": "Above the bar",
    "at_bar": "At the bar",
    "near_bar": "Just under the bar",
    "below_bar": "Below the bar",
    "incomplete": "Incomplete round",
}


def _score(value: float | None) -> str:
    return "n/a" if value is None else f"{number(value)}/4"


def _round_section(round_map: dict) -> list[str]:
    lines = [f"## {round_map['label']}", "", "### What the interview grades", ""]
    for p in round_map["parameters"]:
        if p["average"] is None:
            lines.append(f"- {p['label']}: not assessed yet")
            continue
        trend = f", {p['trend']}" if p["trend"] and p["trend"] != "steady" else ""
        tail = f" - below the bar. {p['workOn']}" if p["status"] == "below_bar" else ""
        lines.append(f"- {p['label']}: {number(p['average'])}/4 against a bar of {p['bar']}{trend}{tail}")

    pace = round_map["pace"]
    if pace["average"] is not None:
        slow = f" Slowest: {', '.join(pace['slowPhases'])}." if pace["slowPhases"] else ""
        status = "slow" if pace["status"] == "slow" else "on time"
        lines.append(f"- Pace: {number(pace['average'])}x the time budget ({status}; includes typing).{slow}")

    lines += ["", "### Topics", ""]
    topics = round_map["topics"]
    for bucket in ("strong", "developing", "weak", "stale"):
        in_bucket = [t["label"] for t in topics if t["status"] == bucket]
        if in_bucket:
            lines.append(f"- **{BUCKET_LABEL[bucket]}:** {', '.join(in_bucket)}")
    unseen = [t for t in topics if t["status"] == "unseen"]
    if unseen:
        lines.append(f"- **{BUCKET_LABEL['unseen']}:**")
        for area in dict.fromkeys(t["area"] for t in unseen):
            lines.append(f"  - {area}: {', '.join(t['label'] for t in unseen if t['area'] == area)}")

    by_label = {t["label"]: t for t in topics}
    if round_map["workOnNext"]:
        lines += ["", "### Work on next", ""]
        for i, label in enumerate(round_map["workOnNext"], start=1):
            t = by_label[label]
            lines.append(f"{i}. {t['label']} ({BUCKET_LABEL[t['status']].lower()}): {t['workOn']}")
            lines += [f"   - Missed: {point}" for point in t["missed"]]
    lines.append("")
    return lines


def render_report(profile: Profile, specs: list[RoundSpec], today: str) -> str:
    lines = [
        "# Interview practice report",
        "",
        f"Generated {today} from profile.json. Do not edit: it is rewritten after every session.",
        "",
        f"- Level: {profile['level']}",
        f"- Target role: {profile['targetRole'] or 'not set'}",
        f"- Sessions completed: {profile['sessionsTotal']}",
        "- Every topic and graded parameter, with its status: skills.json (same folder)",
        "",
    ]

    for round_map in build_skill_map(profile, specs, today)["rounds"]:
        if round_map["sessions"] > 0:
            lines += _round_section(round_map)

    habits = {h["id"]: h for spec in specs for h in spec["habits"]}
    recurring = recurring_habits(profile)
    if recurring:
        lines += ["## Recurring habits", ""]
        for habit_id in recurring:
            habit = habits.get(habit_id) or {}
            verb = "Keep" if habit.get("kind") == "good" else "Fix"
            fix = f" - {habit['fix']}" if habit.get("fix") else ""
            lines.append(f"- {verb}: {habit.get('label', habit_id)}{fix}")
        lines.append("")

    live = profile.get("loop")
    past = list(reversed(profile.get("loops") or []))
    if live or past:
        lines += ["## Interview loops", ""]
        if live:
            done = ", ".join(d["round"] for d in live["done"]) or "none"
            lines.append(f"- In progress since {live['startedOn']}: done {done}; still to do {', '.join(pending_rounds(live))}")
        for loop in past:
            lines.append(
                f"- {loop['startedOn']} to {loop['finishedOn']}: {LOOP_VERDICT_LABEL[loop['verdict']]} (average {_score(loop['overall'])})"
            )
            for d in loop["done"]:
                overall = "" if d["overall"] is None else f", {number(d['overall'])}/4"
                lines.append(f"  - {d['round']}: {VERDICT_LABEL[d['verdict']]}{overall} ({d['questionTitle']})")
            not_done = pending_rounds(loop)
            if not_done:
                lines.append(f"  - Not done: {', '.join(not_done)}")
        lines.append("")

    if profile["sessions"]:
        lines += ["## Recent sessions", ""]
        for session in reversed(profile["sessions"]):
            lines += [
                f"### {session['date']} - {session['questionTitle']} ({session['round']}, {session['level']})",
                "",
                f"{VERDICT_LABEL[session['verdict']]}, overall {_score(session['overall'])}, hints used {session['hintsUsed']}.",
                "",
            ]
            lines += [f'- Strength: {item["note"]} ("{item["quote"]}")' for item in session["strengths"]]
            lines += [f'- Weakness: {item["note"]} ("{item["quote"]}")' for item in session["weaknesses"]]
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
