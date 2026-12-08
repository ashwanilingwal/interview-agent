"""Orchestrates one person's practice: routes to a round, runs the phase machine, scores, and
updates the memory file. Every result tells the host model what to do next, so the flow stays
the same whichever AI app is driving."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from .core import session as phases
from .core.catalog import all_rounds, available_rounds, get_question, get_round, questions_for
from .core.loop import LOOP_ORDER, LOOP_VERDICT_LABEL, MAX_LOOPS, new_loop, pending_rounds, record_round, summarise_loop
from .core.memory import (
    LESSON_MINUTES,
    QUIZ_MAX,
    QUIZ_MIN,
    apply_digest,
    apply_observation,
    build_digest,
    compact_resume,
    new_profile,
    next_topics,
    pick_question,
    recurring_habits,
    resume_claims,
    topic_key,
    topic_statuses,
    topics_for,
)
from .core.report import VERDICT_LABEL, render_report
from .core.router import resolve_round
from .core.scoring import score_round
from .core.skillmap import build_skill_map
from .core.types import LoopSummary, Phase, Profile, Question, RoundSpec, Session, number, round2
from .core.whiteboard import board_as_text, summarise_scene
from .store import REPORT_FILE, SKILLS_FILE, Store, read_scene_file

Result = dict[str, Any]

SCALE = "1 missing or wrong, 2 partial or only after prompting, 3 solid and unprompted, 4 exceptional depth"
TOPIC_SCALE = "1 does not know it, 2 surface only, 3 working knowledge, 4 deep"

RESUME_ASK = (
    "Ask the candidate to paste their resume. Extract years of experience, skills, and up to 6 projects "
    "(name, one line on what they built, tech used). Leave out name, contact details and employers. "
    "Call set_profile with `resume`; if they have no resume, call it with `noResume: true`."
)

DEFAULT_RESUME_RULE = (
    "In the deep dive, ask at least one follow-up tied to a project or claimed topic under `private.resume` "
    "(how they did it there, and why), and rate it under `topics`."
)

INTERVIEWER_RULES = [
    "You are the interviewer. Ask one thing at a time, in 1-3 sentences. Never lecture.",
    "Never reveal the checklist, scores for future phases, or the model answer before end_round.",
    "After every candidate answer call submit_answer with their words verbatim and your rating.",
    "Evidence quotes must be copied exactly from the candidate. Invented quotes are rejected.",
    "Ask at most two follow-ups per phase, then call advance_phase.",
    "If the candidate asks for help, call request_hint and give that hint in your own words.",
    "When a follow-up shows how deep the candidate is on any id in `private.topics`, add it to the rating as `topics: {id: 1-4}`.",
]

ALL_ROUNDS = re.compile(r"^(all|full|full loop|everything)$", re.IGNORECASE)
UNKNOWN_SESSION: Result = {"status": "error", "message": "Unknown sessionId. Sessions do not survive a restart; call start_session."}
ROUND_OVER: Result = {"status": "error", "message": "All phases are complete. Call end_round."}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


class Engine:
    def __init__(self, store: Store, clock: Callable[[], datetime] = _utc_now, new_id: Callable[[], str] = _new_id) -> None:
        self._store = store
        self._clock = clock
        self._new_id = new_id
        self._sessions: dict[str, Session] = {}
        self._lessons: dict[str, tuple[str, str]] = {}  # lesson id -> (round, topic)

    def _now(self) -> str:
        return self._clock().astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _today(self) -> str:
        """Calendar date where the person is, not UTC: this is a local tool."""
        return self._clock().astimezone().date().isoformat()

    def _persist(self, profile: Profile) -> None:
        specs = all_rounds()
        today = self._today()
        skills = json.dumps(build_skill_map(profile, specs, today), indent=2, ensure_ascii=False) + "\n"
        self._store.save(profile, render_report(profile, specs, today), skills)

    def _path(self, name: str) -> str:
        return str(self._store.dir / name)

    # ---- profile ---------------------------------------------------------------------------

    def set_profile(
        self,
        level: str | None = None,
        mode: str | None = None,
        target_role: str | None = None,
        language: str | None = None,
        resume: dict | None = None,
        no_resume: bool = False,
    ) -> Result:
        profile: Profile = dict(self._store.load() or new_profile(self._now()))  # type: ignore[assignment]
        if level:
            profile["level"] = level  # type: ignore[typeddict-item]
        if mode:
            profile["mode"] = mode  # type: ignore[typeddict-item]
        if target_role is not None:
            profile["targetRole"] = target_role
        if language is not None:
            profile["language"] = language
        if resume:
            profile["resume"] = compact_resume(resume.get("years"), resume.get("skills"), resume.get("projects"))
        elif no_resume:
            profile["resume"] = None
        profile["updatedAt"] = self._now()
        self._persist(profile)

        if "resume" not in profile:
            resume_view: Any = "missing"
        elif profile["resume"] is None:
            resume_view = "none"
        else:
            resume_view = {"skills": len(profile["resume"]["skills"]), "projects": len(profile["resume"]["projects"])}
        return {
            "status": "ok",
            "profile": {
                "level": profile["level"],
                "mode": profile["mode"],
                "targetRole": profile["targetRole"],
                "language": profile["language"],
                "resume": resume_view,
            },
            "next": RESUME_ASK if "resume" not in profile else "Call start_session with the round the candidate wants.",
        }

    # ---- a round ---------------------------------------------------------------------------

    def start_session(
        self,
        round: str | None = None,
        request: str | None = None,
        rounds: list[str] | None = None,
        level: str | None = None,
        mode: str | None = None,
    ) -> Result:
        profile = self._store.load()

        # A list of rounds starts a loop; no round at all continues the loop in progress.
        loop_rounds: list | None = None
        if rounds:
            resolved: list = []
            if any(ALL_ROUNDS.match(name.strip()) for name in rounds):
                resolved = list(LOOP_ORDER)
            else:
                for name in rounds:
                    one = resolve_round(round=name)
                    if one["kind"] != "round":
                        return {"status": "error", "message": f'Unknown round "{name}". Use: {", ".join(LOOP_ORDER)}, or "all".'}
                    if one["round"] not in resolved:
                        resolved.append(one["round"])
            if len(resolved) > 1:
                loop_rounds = resolved
            route: dict = {"kind": "round", "round": resolved[0], "via": "loop" if loop_rounds else "explicit"}
        elif not round and not request and profile and profile.get("loop") and pending_rounds(profile["loop"]):
            route = {"kind": "round", "round": pending_rounds(profile["loop"])[0], "via": "loop"}
        else:
            route = dict(resolve_round(round=round, request=request))

        if route["kind"] == "ask":
            return {
                "status": "ask",
                "candidates": route["candidates"],
                "available": available_rounds(),
                "next": "Ask the candidate which round they want, then call start_session with `round`.",
            }
        spec = get_round(route["round"])
        if spec is None:
            return {
                "status": "unavailable",
                "round": route["round"],
                "available": available_rounds(),
                "next": "Tell the candidate this round is not built yet and offer the available ones.",
            }

        if profile is None and not level:
            return {
                "status": "needs_profile",
                "next": f"Ask the candidate their level (fresher, mid, senior, staff), target role and coding language. {RESUME_ASK} Then call start_session again.",
            }
        base = profile or new_profile(self._now(), level or "mid")
        if "resume" not in base:
            return {"status": "needs_resume", "next": f"{RESUME_ASK} Then call start_session again."}
        if spec.get("needsLanguage") and not base["language"]:
            return {
                "status": "needs_language",
                "next": "Ask which language the candidate will code in (Java or Python), call set_profile with `language`, then start_session again.",
            }
        level = level or base["level"]
        mode = mode or base["mode"]
        today = self._today()

        question = pick_question(base, questions_for(spec["id"]), spec, level, today)
        if question is None:
            return {"status": "unavailable", "round": spec["id"], "next": "No question exists for this level yet."}

        session = phases.create_session(id=self._new_id(), spec=spec, question=question, level=level, mode=mode, started_at=self._now())
        self._sessions[session["id"]] = session

        loop = base.get("loop")
        if loop_rounds:
            # A new loop replaces one in progress; what was done of the old one is kept as closed early.
            closed = [summarise_loop(loop, today)] if loop and loop["done"] else []
            loop = new_loop(self._new_id(), loop_rounds, today)
            loops = [*(base.get("loops") or []), *closed][-MAX_LOOPS:]
            self._persist({**base, "loop": loop, "loops": loops, "updatedAt": self._now()})  # type: ignore[typeddict-item]

        habit_label = {h["id"]: h["label"] for h in spec["habits"]}
        resume = base["resume"]
        resume_view = None
        if resume:
            # Rotate through the projects so each session digs into a different one.
            count = len(resume["projects"])
            picks = list(dict.fromkeys((base["sessionsTotal"] + i) % count for i in (0, 1))) if count else []
            resume_view = {
                "years": resume["years"],
                "projects": [resume["projects"][i] for i in picks],
                "claims": [t["id"] for t in resume_claims(resume, spec, base["language"])],
            }

        private: Result = {
            "note": "For your grading only. Never show to the candidate.",
            "checklist": [{"id": item["id"], "phase": item["phase"], "text": item["text"]} for item in question["checklist"]],
            "habits": [h["id"] for h in spec["habits"]],
            "topics": [t["id"] for t in topics_for(spec, base["language"])],
            "topicScale": TOPIC_SCALE,
        }
        if resume_view:
            private["resume"] = resume_view
        private["watchFor"] = [habit_label.get(h, h) for h in recurring_habits(base)]
        private["probeTopics"] = [s["label"] for s in next_topics(base, spec, today, 3) if s["bucket"] in ("weak", "stale")]

        result: Result = {"status": "ok", "sessionId": session["id"], "round": spec["id"], "level": level, "mode": mode}
        if spec.get("needsLanguage"):
            result["language"] = base["language"]
        result["routedBy"] = route["via"]
        if loop and spec["id"] in pending_rounds(loop):
            result["loop"] = {"rounds": loop["rounds"], "done": [d["round"] for d in loop["done"]], "thisRound": spec["id"]}
        result |= {
            "question": {"title": question["title"], "prompt": question["prompt"]},
            "phases": [{"id": p["id"], "label": p["label"], "minutes": p["minutes"]} for p in spec["phases"]],
            "phase": self._phase_view(spec["phases"][0], question),
            "scale": SCALE,
            "private": private,
            "rules": [
                *INTERVIEWER_RULES,
                *(spec.get("rules") or []),
                *([spec.get("resumeRule") or DEFAULT_RESUME_RULE] if resume_view else []),
                "Coach mode: after each submit_answer, give the candidate the one-line feedback it returns."
                if mode == "coach"
                else "Exam mode: give no feedback or scores until end_round.",
            ],
            "next": "Present the question, then begin the first phase.",
        }
        return result

    @staticmethod
    def _phase_view(phase: Phase, question: Question) -> Result:
        view: Result = {"id": phase["id"], "label": phase["label"], "goal": phase["goal"], "rate": phase["dimensions"]}
        ask = (question.get("phasePrompts") or {}).get(phase["id"])
        if ask:
            view["ask"] = ask
        if phase.get("expects"):
            view["expects"] = phase["expects"]
        return view

    def _find(self, session_id: str) -> tuple[Session, RoundSpec] | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        return session, get_round(session["round"])  # type: ignore[return-value]

    def submit_answer(self, session_id: str, answer: str, rating: dict) -> Result:
        found = self._find(session_id)
        if found is None:
            return UNKNOWN_SESSION
        session, spec = found
        question = get_question(session["questionId"])

        updated, errors = phases.record_answer(session=session, spec=spec, question=question, answer=answer, rating=rating)  # type: ignore[arg-type]
        if updated is None:
            return {"status": "rejected", "errors": errors, "next": "Fix the rating and call submit_answer again."}
        self._sessions[session["id"]] = updated

        phase = phases.current_phase(session, spec)
        assert phase is not None
        if session["mode"] == "exam":
            return {"status": "ok", "phase": phase["id"], "next": "Ask a follow-up or call advance_phase. Give no feedback."}
        feedback = []
        for dim_id in phase["dimensions"]:
            dim = next(d for d in spec["dimensions"] if d["id"] == dim_id)
            score = number(rating["scores"][dim_id])
            bar = dim["bar"][session["level"]]
            feedback.append({"dimension": dim["label"], "score": score, "bar": bar, "met": score >= bar})
        return {
            "status": "ok",
            "phase": phase["id"],
            "feedback": feedback,
            "next": "Give this feedback in one line, then ask a follow-up or call advance_phase.",
        }

    def submit_whiteboard(self, session_id: str, path: str) -> Result:
        """Reads a saved Excalidraw file and hands the interviewer its boxes and arrows."""
        found = self._find(session_id)
        if found is None:
            return UNKNOWN_SESSION
        session, spec = found

        try:
            scene = read_scene_file(path)
        except ValueError as error:
            return {"status": "rejected", "errors": [str(error)], "next": "Tell the candidate, then try again or carry on without the drawing."}
        board, error = summarise_scene(scene)
        if board is None:
            return {"status": "rejected", "errors": [error], "next": "Ask for the .excalidraw file saved from Excalidraw."}
        if not board["components"] and not board["notes"]:
            return {"status": "rejected", "errors": ["The drawing is empty."], "next": "Ask the candidate to save the drawing and give the path again."}

        updated = phases.attach_text(session, spec, board_as_text(board))
        if updated is None:
            return ROUND_OVER
        self._sessions[session["id"]] = updated
        return {
            "status": "ok",
            "board": board,
            "next": "Treat the drawing as part of the answer: ask about a missing or unclear part, and rate it with the next submit_answer. Its lines may be quoted as evidence.",
        }

    def request_hint(self, session_id: str) -> Result:
        found = self._find(session_id)
        if found is None:
            return UNKNOWN_SESSION
        session, spec = found
        taken = phases.take_hint(session, spec, get_question(session["questionId"]))  # type: ignore[arg-type]
        if taken is None:
            return ROUND_OVER
        updated, rung, hint = taken
        self._sessions[session["id"]] = updated
        return {"status": "ok", "rung": rung, "hint": hint, "next": "Give this hint in your own words. Hints lower the score for this phase."}

    def advance_phase(self, session_id: str) -> Result:
        found = self._find(session_id)
        if found is None:
            return UNKNOWN_SESSION
        session, spec = found
        moved = phases.advance_phase(session, spec, self._now())
        if moved is None:
            return ROUND_OVER
        updated, skipped, finished = moved
        self._sessions[session["id"]] = updated

        if finished:
            return {"status": "ok", "finished": True, "skippedPrevious": skipped, "next": "Call end_round."}
        phase = phases.current_phase(updated, spec)
        return {
            "status": "ok",
            "finished": False,
            "skippedPrevious": skipped,
            "phase": self._phase_view(phase, get_question(session["questionId"])),  # type: ignore[arg-type]
            "next": "Move the candidate into this phase with one question.",
        }

    def end_round(self, session_id: str) -> Result:
        found = self._find(session_id)
        if found is None:
            return UNKNOWN_SESSION
        session, spec = found
        question = get_question(session["questionId"])
        assert question is not None

        if all(not record["ratings"] for record in session["records"]):
            del self._sessions[session["id"]]
            return {"status": "discarded", "next": "Nothing was answered, so nothing was saved."}

        today = self._today()
        result = score_round(session, spec, question, self._now())
        digest = build_digest(session=session, question=question, result=result, date=today)
        stored = self._store.load() or new_profile(self._now(), session["level"], session["mode"])
        profile = apply_digest(stored, digest, result, question, self._now())

        loop_result: Result | None = None
        loop = profile.get("loop")
        if loop and session["round"] in pending_rounds(loop):
            updated = record_round(loop, digest)
            remaining = pending_rounds(updated)
            if not remaining:
                summary = summarise_loop(updated, today)
                profile = {**profile, "loop": None, "loops": [*(profile.get("loops") or []), summary][-MAX_LOOPS:]}  # type: ignore[typeddict-item]
                loop_result = self._loop_view(summary)
            else:
                profile = {**profile, "loop": updated}  # type: ignore[typeddict-item]
                loop_result = {"status": "in_progress", "done": [d["round"] for d in updated["done"]], "remaining": remaining}
        self._persist(profile)
        # The transcript lived only in this dict. Dropping it is the compaction.
        del self._sessions[session["id"]]

        topic_label = {t["id"]: t["label"] for t in spec["topics"]}
        topic_work = {t["id"]: t["workOn"] for t in spec["topics"]}
        phase_label = {p["id"]: p["label"] for p in spec["phases"]}
        habits = {h["id"]: h for h in spec["habits"]}
        gaps = profile.get("gaps") or {}

        next_step = "Present the debrief: verdict, scores against the bar, pace, strengths, what was missed, and what to study next and how."
        if loop_result and loop_result["status"] == "in_progress":
            next_step += " Then say which loop rounds remain; start_session with no arguments begins the next one, now or another day."
        elif loop_result:
            next_step += " Then give the combined loop result."

        out: Result = {
            "status": "ok",
            "verdict": VERDICT_LABEL[result["verdict"]],
            "overall": result["overall"],
            "level": session["level"],
            "dimensions": [
                {"dimension": dim["label"], "score": result["dimensionScores"][dim["id"]], "bar": dim["bar"][session["level"]]}
                for dim in spec["dimensions"]
            ],
            "hintsUsed": result["hintsUsed"],
            "pace": result["pace"],
            "slowPhases": [phase_label.get(p, p) for p in result["slowPhases"]],
            "strengths": digest["strengths"],
            "weaknesses": digest["weaknesses"],
            "missed": [item["text"] for item in question["checklist"] if item["id"] in result["missedItems"]],
            "topicsCovered": [topic_label.get(t, t) for t in digest["topicsCovered"]],
            "topicsMissed": [topic_label.get(t, t) for t in digest["topicsMissed"]],
            "habits": [{"habit": habits[h]["label"] if h in habits else h, "kind": habits[h]["kind"] if h in habits else None} for h in digest["habits"]],
            "studyNext": [
                {"topic": s["label"], "status": s["bucket"], "how": topic_work[s["topic"]], "missed": gaps.get(topic_key(spec["id"], s["topic"]), [])}
                for s in next_topics(profile, spec, today)
            ],
            "correctnessNote": "Scores come from reviewing what the candidate said. Nothing was executed.",
        }
        if loop_result:
            out["loop"] = loop_result
        out |= {"reportPath": self._path(REPORT_FILE), "skillsPath": self._path(SKILLS_FILE), "next": next_step}
        return out

    # ---- learn mode ------------------------------------------------------------------------

    def start_lesson(self, round: str | None = None, topic: str | None = None) -> Result:
        """Picks what to learn next (or the named topic) and tells the host how to teach it."""
        profile = self._store.load()
        if profile is None:
            return {"status": "needs_profile", "next": "Ask the candidate their level (fresher, mid, senior, staff), call set_profile, then start_lesson again."}
        route = resolve_round(round=round) if round else None
        named = (topic or "").strip().lower()
        # With no round given, a named topic is looked up in every round.
        if route and route["kind"] == "round":
            specs = [s for s in [get_round(route["round"])] if s is not None]
        else:
            specs = all_rounds() if named and not route else []
        if not specs:
            return {"status": "ask", "available": available_rounds(), "next": "Ask which round they want to study for, then call start_lesson with `round`."}

        spec = specs[0]
        topic_id: str | None = None
        if named:
            as_id = re.sub(r"[\s-]+", "_", named)
            for candidate in specs:
                hit = next((t for t in topics_for(candidate, profile["language"]) if t["id"] == as_id or named in t["label"].lower()), None)
                if hit:
                    spec, topic_id = candidate, hit["id"]
                    break
            if topic_id is None:
                return {
                    "status": "not_found",
                    "areas": list(dict.fromkeys(t["area"] for s in specs for t in s["topics"])),
                    "next": "No topic matches. Offer these areas, or call start_lesson with only `round` to get the recommended topic.",
                }

        today = self._today()
        upcoming = next_topics(profile, spec, today)
        if topic_id:
            status = next(s for s in topic_statuses(profile, spec, today) if s["topic"] == topic_id)
        elif upcoming:
            status = upcoming[0]
        else:
            return {"status": "empty", "next": "Every topic of this round is strong. Suggest a practice round instead."}
        chosen = next(t for t in spec["topics"] if t["id"] == status["topic"])

        lesson_id = self._new_id()
        self._lessons[lesson_id] = (spec["id"], chosen["id"])
        minutes = LESSON_MINUTES[status["bucket"]]
        return {
            "status": "ok",
            "lessonId": lesson_id,
            "round": spec["id"],
            "level": profile["level"],
            "topic": {"id": chosen["id"], "label": chosen["label"], "area": chosen["area"]},
            "knownAs": status["bucket"],
            "minutes": minutes,
            "focus": chosen["workOn"],
            "missedBefore": (profile.get("gaps") or {}).get(topic_key(spec["id"], chosen["id"]), []),
            "plan": [{"topic": s["label"], "status": s["bucket"], "minutes": LESSON_MINUTES[s["bucket"]]} for s in upcoming],
            "teach": [
                f"Teach this topic in about {minutes} minutes of reading, pitched at a {profile['level']} candidate. Say the time estimate first.",
                "Cover: what it is and when it comes up in interviews, one worked example, the two or three mistakes candidates make, and anything listed in `missedBefore`.",
                "Do not give links unless you have opened and checked them with a web tool in this conversation.",
                f"Then ask {QUIZ_MIN}-{QUIZ_MAX} short questions one at a time, without answers shown, and call submit_quiz with what the candidate said.",
            ],
            "next": "Teach the lesson, then run the quiz.",
        }

    def submit_quiz(self, lesson_id: str, results: list[dict]) -> Result:
        """Stores the quiz score as one more observation of the topic. Answers are not kept."""
        lesson = self._lessons.get(lesson_id)
        if lesson is None:
            return {"status": "error", "message": "Unknown lessonId. Lessons do not survive a restart; call start_lesson."}
        errors: list[str] = []
        if not QUIZ_MIN <= len(results) <= QUIZ_MAX:
            errors.append(f"results: give {QUIZ_MIN}-{QUIZ_MAX} questions")
        for i, item in enumerate(results):
            if not str(item.get("question", "")).strip():
                errors.append(f"results[{i}].question is empty")
            if item.get("correct") and not str(item.get("answer", "")).strip():
                errors.append(f"results[{i}] is marked correct but has no answer")
        if errors:
            return {"status": "rejected", "errors": errors, "next": "Fix the results and call submit_quiz again."}

        profile = self._store.load()
        if profile is None:
            return {"status": "error", "message": "No profile found. Call set_profile."}
        round_id, topic_id = lesson
        today = self._today()
        correct = sum(1 for item in results if item.get("correct"))
        updated = apply_observation(profile, round_id, topic_id, round2(correct / len(results)), today, self._now())
        self._persist(updated)
        del self._lessons[lesson_id]

        spec = get_round(round_id)
        assert spec is not None
        now = next(s for s in topic_statuses(updated, spec, today) if s["topic"] == topic_id)
        up_next = [s for s in next_topics(updated, spec, today, 3) if s["topic"] != topic_id]
        return {
            "status": "ok",
            "topic": now["label"],
            "score": f"{correct}/{len(results)}",
            "knownAs": now["bucket"],
            "upNext": [{"topic": s["label"], "status": s["bucket"], "minutes": LESSON_MINUTES[s["bucket"]]} for s in up_next],
            "skillsPath": self._path(SKILLS_FILE),
            "next": "Tell the candidate the score, correct what they got wrong in one line each, and offer the next lesson or a practice round.",
        }

    # ---- loops and progress ----------------------------------------------------------------

    @staticmethod
    def _loop_view(summary: LoopSummary) -> Result:
        return {
            "status": "closed_early" if summary["verdict"] == "incomplete" else "complete",
            "verdict": LOOP_VERDICT_LABEL[summary["verdict"]],
            "overall": summary["overall"],
            "rounds": [
                {"round": d["round"], "question": d["questionTitle"], "verdict": VERDICT_LABEL[d["verdict"]], "overall": d["overall"]}
                for d in summary["done"]
            ],
            "notDone": pending_rounds(summary),
        }

    def end_loop(self) -> Result:
        """Closes the loop in progress early and returns the combined result so far."""
        profile = self._store.load()
        if not profile or not profile.get("loop"):
            return {"status": "empty", "next": "No loop is in progress."}
        summary = summarise_loop(profile["loop"], self._today())
        loops = profile.get("loops") or []
        if summary["done"]:
            loops = [*loops, summary][-MAX_LOOPS:]
        self._persist({**profile, "loop": None, "loops": loops, "updatedAt": self._now()})  # type: ignore[typeddict-item]
        return {"status": "ok", "loop": self._loop_view(summary), "next": "Give the combined result and name the rounds that were not done."}

    def get_progress(self) -> Result:
        profile = self._store.load()
        loop = profile.get("loop") if profile else None
        if not profile or profile["sessionsTotal"] == 0:
            out: Result = {"status": "empty"}
            if loop:
                out["loop"] = {"rounds": loop["rounds"], "remaining": pending_rounds(loop)}
            out["next"] = "No sessions yet. Offer to start one."
            return out

        specs = all_rounds()
        habits = {h["id"]: h for spec in specs for h in spec["habits"]}
        skill_map = build_skill_map(profile, specs, self._today())

        def round_view(entry: dict) -> Result:
            def group(bucket: str) -> list[str]:
                return [t["label"] for t in entry["topics"] if t["status"] == bucket]

            return {
                "round": entry["round"],
                "sessions": entry["sessions"],
                "belowBar": [
                    {"parameter": p["label"], "average": p["average"], "bar": p["bar"], "how": p["workOn"]}
                    for p in entry["parameters"]
                    if p["status"] == "below_bar"
                ],
                "pace": {key: entry["pace"][key] for key in ("average", "status", "slowPhases")},
                "strong": group("strong"),
                "developing": group("developing"),
                "weak": group("weak"),
                "stale": group("stale"),
                "notCovered": len(group("unseen")),
                "studyNext": [
                    {"topic": t["label"], "status": t["status"], "how": t["workOn"], "missed": t["missed"]}
                    for t in entry["topics"]
                    if t["label"] in entry["workOnNext"]
                ],
            }

        out = {"status": "ok", "level": profile["level"], "sessionsTotal": profile["sessionsTotal"]}
        if loop:
            out["loop"] = {"rounds": loop["rounds"], "done": [d["round"] for d in loop["done"]], "remaining": pending_rounds(loop)}
        if profile.get("loops"):
            out["lastLoop"] = self._loop_view(profile["loops"][-1])
        out |= {
            "rounds": [round_view(entry) for entry in skill_map["rounds"]],
            "recurringHabits": [
                {"habit": habits[h]["label"] if h in habits else h, "kind": habits[h]["kind"] if h in habits else None}
                for h in recurring_habits(profile)
            ],
            "recentSessions": [
                {"date": s["date"], "question": s["questionTitle"], "round": s["round"], "verdict": VERDICT_LABEL[s["verdict"]], "overall": s["overall"]}
                for s in profile["sessions"][-5:]
            ],
            "reportPath": self._path(REPORT_FILE),
            "skillsPath": self._path(SKILLS_FILE),
            "next": "Summarise strengths, weaknesses, parameters below the bar, pace and what to study next. The full list of every topic is in the file at skillsPath.",
        }
        return out
