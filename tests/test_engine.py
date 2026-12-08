import json
from datetime import datetime, timedelta, timezone

import pytest

from interview_agent.engine import Engine
from interview_agent.store import FileStore

ANSWER = "I would start by asking how many links are created per day, because the system is read heavy and that shapes the cache."
QUOTE = "the system is read heavy"


@pytest.fixture
def engine(tmp_path):
    """An engine on a temp folder. Every reading of the clock is one minute later than the last."""
    ticks = iter(range(10_000))
    ids = iter(range(1, 10_000))
    start = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    return Engine(FileStore(tmp_path), lambda: start + timedelta(minutes=next(ticks)), lambda: f"session-{next(ids)}")


def read(tmp_path, name):
    return (tmp_path / name).read_text(encoding="utf-8")


def play(engine, started, score, kind="strength", habits=()):
    """Answers every phase of any round with the same score and ends it."""
    session_id = started["sessionId"]
    phase = started["phase"]
    while True:
        submitted = engine.submit_answer(
            session_id,
            ANSWER,
            {
                "scores": {d: score for d in phase["rate"]},
                "covered": [],
                "evidence": [{"quote": QUOTE, "kind": kind, "note": "States scale without numbers"}],
                "habits": list(habits),
            },
        )
        assert submitted["status"] == "ok", submitted
        advanced = engine.advance_phase(session_id)
        if advanced["finished"]:
            break
        phase = advanced["phase"]
    return engine.end_round(session_id)


def test_onboarding_a_first_session_asks_for_the_level_before_starting(engine):
    assert engine.start_session(round="hld")["status"] == "needs_profile"
    assert engine.start_session()["status"] == "ask"
    assert engine.start_session(round="dsa")["status"] == "needs_profile"
    assert engine.get_progress()["status"] == "empty"


def test_a_full_round_is_scored_saved_as_findings_only_and_shapes_the_next_session(engine, tmp_path):
    engine.set_profile(level="mid", target_role="Backend engineer", no_resume=True)

    first = engine.start_session(request="system design practice")
    assert first["status"] == "ok"
    assert first["routedBy"] == "rules"

    debrief = play(engine, first, 2, "weakness", ["no_numbers"])
    assert debrief["status"] == "ok"
    assert debrief["verdict"] == "Below the bar"
    assert len(debrief["missed"]) > 0

    stored = read(tmp_path, "profile.json")
    assert ANSWER not in stored, "the full answer must never be persisted"
    assert QUOTE in stored
    profile = json.loads(stored)
    assert profile["sessionsTotal"] == 1
    assert profile["targetRole"] == "Backend engineer"

    report = read(tmp_path, "report.md")
    assert "Below the bar" in report
    assert "### Work on next" in report

    # The session is gone once the round ends.
    assert engine.submit_answer(first["sessionId"], "x", {})["status"] == "error"

    second = engine.start_session(round="hld")
    assert second["question"] != first["question"]
    play(engine, second, 2, "weakness", ["no_numbers"])

    # Seen in two sessions, the habit is now flagged for the interviewer to watch.
    briefing = engine.start_session(round="hld")["private"]
    assert briefing["watchFor"] == ["Avoids numbers and estimates"]
    assert len(briefing["probeTopics"]) > 0

    progress = engine.get_progress()
    assert progress["sessionsTotal"] == 2
    assert len(progress["recentSessions"]) == 2


def test_coach_mode_returns_feedback_against_the_bar_and_exam_mode_stays_silent(engine):
    engine.set_profile(level="senior", no_resume=True)

    def rating(rate):
        return {
            "scores": {d: 3 for d in rate},
            "covered": [],
            "evidence": [{"quote": QUOTE, "kind": "strength", "note": "Identifies the read pattern"}],
            "habits": [],
        }

    coach = engine.start_session(round="hld")
    coached = engine.submit_answer(coach["sessionId"], ANSWER, rating(coach["phase"]["rate"]))
    assert coached["feedback"][0] == {"dimension": "Requirement gathering", "score": 3, "bar": 3, "met": True}

    exam = engine.start_session(round="hld", mode="exam")
    examined = engine.submit_answer(exam["sessionId"], ANSWER, rating(exam["phase"]["rate"]))
    assert "feedback" not in examined


def test_a_round_with_no_answers_saves_nothing(engine):
    engine.set_profile(level="mid", no_resume=True)
    started = engine.start_session(round="hld")
    assert engine.end_round(started["sessionId"])["status"] == "discarded"
    assert engine.get_progress()["status"] == "empty"


def test_an_lld_round_runs_on_its_own_rubric_and_is_remembered_apart_from_hld(engine, tmp_path):
    engine.set_profile(level="senior", no_resume=True)
    started = engine.start_session(request="low level design practice")
    assert started["status"] == "ok"
    assert started["round"] == "lld"
    assert [p["id"] for p in started["phases"]] == ["requirements", "domain_model", "class_design", "deep_dive", "extensibility"]

    session_id = started["sessionId"]
    answer = "I would put everything in one ParkingManager class and add a lock later if two gates clash."
    checklist = started["private"]["checklist"]
    phase = started["phase"]
    while True:
        base = {
            "scores": {d: 3 for d in phase["rate"]},
            "covered": [c["id"] for c in checklist if c["phase"] == phase["id"]],
            "evidence": [{"quote": "everything in one ParkingManager class", "kind": "weakness", "note": "One class owns all logic"}],
        }
        # A habit from another round is not accepted.
        assert engine.submit_answer(session_id, answer, {**base, "habits": ["no_numbers"]})["status"] == "rejected"
        assert engine.submit_answer(session_id, answer, {**base, "habits": ["god_class"]})["status"] == "ok"
        advanced = engine.advance_phase(session_id)
        if advanced["finished"]:
            break
        phase = advanced["phase"]
    debrief = engine.end_round(session_id)
    assert debrief["status"] == "ok"
    assert debrief["verdict"] == "At the bar"

    profile = json.loads(read(tmp_path, "profile.json"))
    assert all(key.startswith("lld:") for key in profile["topics"])
    assert profile["topics"]["lld:concurrency"][0]["ratio"] == 1
    assert "Low-level design" in read(tmp_path, "report.md")

    # The next round picked by name is HLD.
    assert engine.start_session(round="hld")["round"] == "hld"


def test_resume_asked_for_once_stored_as_a_summary_and_used_to_steer_follow_ups(engine, tmp_path):
    saved = engine.set_profile(level="mid", language="Java")
    assert saved["profile"]["resume"] == "missing"
    assert engine.start_session(round="lld")["status"] == "needs_resume"

    engine.set_profile(
        resume={
            "years": 3,
            "skills": ["Java", "Multithreading", "Redis"],
            "projects": [
                {"name": "Order service", "what": "Built the order state machine and retry handling", "tech": ["Spring Boot", "Kafka"]},
                {"name": "Rate limiter", "what": "Wrote a token bucket library used by four teams", "tech": ["Java"]},
                {"name": "Search", "what": "Moved product search to a new index", "tech": ["Elasticsearch"]},
            ],
        }
    )

    lld = engine.start_session(round="lld")
    assert lld["status"] == "ok"
    briefing = lld["private"]
    assert [p["name"] for p in briefing["resume"]["projects"]] == ["Order service", "Rate limiter"]
    assert briefing["resume"]["claims"] == ["dependency_injection", "concurrency", "java_collections"]
    assert "java_generics" in briefing["topics"] and "python_gil_async" not in briefing["topics"]
    assert any("private.resume" in rule for rule in lld["rules"])

    # A resume follow-up is rated on a topic outside the checklist and lands in the skill map.
    session_id = lld["sessionId"]
    answer = "In the order service I guarded the state change with a synchronized block, but I never checked for deadlocks."
    submitted = engine.submit_answer(
        session_id,
        answer,
        {
            "scores": {"requirements": 2, "communication": 3},
            "covered": [],
            "evidence": [{"quote": "I never checked for deadlocks", "kind": "weakness", "note": "Locks without thinking about ordering"}],
            "habits": ["vague_questions"],
            "topics": {"deadlocks_races": 1, "locks_synchronization": 3},
        },
    )
    assert submitted["status"] == "ok", submitted
    debrief = engine.end_round(session_id)
    assert debrief["verdict"] == "Incomplete round"
    study = debrief["studyNext"]
    assert study[0]["topic"] == "Requirements and scoping"
    assert len(study[0]["missed"]) > 0
    deadlocks = next(s for s in study if s["topic"] == "Deadlocks and race conditions")
    assert deadlocks["status"] == "weak"
    assert "lock ordering" in deadlocks["how"]

    profile = read(tmp_path, "profile.json")
    assert answer not in profile
    assert len(json.loads(profile)["resume"]["projects"]) == 3

    skills = json.loads(read(tmp_path, "skills.json"))
    round_map = next(r for r in skills["rounds"] if r["round"] == "lld")
    status = {t["id"]: t["status"] for t in round_map["topics"]}
    assert status["deadlocks_races"] == "weak"
    assert status["locks_synchronization"] == "developing"
    assert status["decorator_pattern"] == "unseen"
    assert round_map["pace"]["status"] == "on_time"
    assert next(h for h in round_map["habits"] if h["id"] == "vague_questions")["timesSeen"] == 1

    # The next session starts on a different pair of projects.
    second = engine.start_session(round="hld")["private"]["resume"]
    assert [p["name"] for p in second["projects"]] == ["Rate limiter", "Search"]
    assert second["claims"] == ["search_indexing", "redis", "kafka"]

    assert engine.get_progress()["skillsPath"].endswith("skills.json")


def test_a_behavioural_round_asks_a_different_question_in_each_phase_and_grades_the_stories(engine, tmp_path):
    engine.set_profile(
        level="mid",
        resume={"years": 4, "skills": ["Java"], "projects": [{"name": "Billing revamp", "what": "Led the invoice pipeline rewrite", "tech": ["Kafka"]}]},
    )
    started = engine.start_session(request="I want to practise behavioral questions")
    assert started["status"] == "ok"
    assert started["round"] == "behavioural"
    assert len(started["phases"]) == 6
    assert started["phase"]["ask"] == "Tell me about yourself."
    assert any(rule.startswith("Tie the stories to `private.resume`") for rule in started["rules"])
    briefing = started["private"]
    assert "we_not_i" in briefing["habits"] and "skipped_clarification" not in briefing["habits"]

    session_id = started["sessionId"]
    answer = "On the billing revamp we rewrote the invoice pipeline and we cut failed invoices, I think it went well overall."
    asked = []
    phase = started["phase"]
    while True:
        asked.append(phase["ask"])
        submitted = engine.submit_answer(
            session_id,
            answer,
            {
                "scores": {d: 2 for d in phase["rate"]},
                "covered": [c["id"] for c in briefing["checklist"] if c["phase"] == phase["id"]][:1],
                "evidence": [{"quote": "we rewrote the invoice pipeline", "kind": "weakness", "note": "Own part is not clear"}],
                "habits": ["we_not_i", "no_result_stated"],
                "topics": {"own_contribution": 1, "quantified_results": 2},
            },
        )
        assert submitted["status"] == "ok", submitted
        advanced = engine.advance_phase(session_id)
        if advanced["finished"]:
            break
        phase = advanced["phase"]
    assert len(set(asked)) == 6
    assert "disagreed" in asked[2]

    debrief = engine.end_round(session_id)
    assert debrief["verdict"] == "Below the bar"
    assert len(debrief["dimensions"]) == 8

    skills = json.loads(read(tmp_path, "skills.json"))
    round_map = next(r for r in skills["rounds"] if r["round"] == "behavioural")
    assert next(t for t in round_map["topics"] if t["id"] == "own_contribution")["status"] == "weak"
    assert '"I"' in next(h for h in round_map["habits"] if h["id"] == "we_not_i")["fix"]
    assert "## Behavioural" in read(tmp_path, "report.md")


def test_coding_rounds_language_is_required_pasted_code_is_reviewed_and_never_stored(engine, tmp_path):
    engine.set_profile(level="fresher", no_resume=True)
    assert engine.start_session(round="dsa")["status"] == "needs_language"
    engine.set_profile(language="Python")

    started = engine.start_session(request="leetcode style practice")
    assert started["status"] == "ok"
    assert started["round"] == "dsa"
    assert started["language"] == "Python"
    assert any(rule.startswith("Nothing is executed") for rule in started["rules"])
    briefing = started["private"]
    assert "python_dsa_library" in briefing["topics"] and "java_pitfalls" not in briefing["topics"]

    session_id = started["sessionId"]
    talk = "I will ask if the list is sorted, then use a dictionary from value to index for a single pass."
    code = "\n".join(
        [
            "def pair(nums, target):",
            "    seen = {}",
            "    for i, n in enumerate(nums):",
            "        if target - n in seen:",
            "            return seen[target - n], i",
            "        seen[n] = i",
            "    return None",
        ]
    )
    phase = started["phase"]
    expected = []
    while True:
        expected.append(phase.get("expects", "talk"))
        is_code = phase.get("expects") == "code"
        # A line of the pasted code is valid evidence.
        evidence = (
            {"quote": "if target - n in seen:", "kind": "strength", "note": "Checks the complement before inserting"}
            if is_code
            else {"quote": "use a dictionary from value to index", "kind": "strength", "note": "Picks the right structure"}
        )
        submitted = engine.submit_answer(
            session_id,
            code if is_code else talk,
            {
                "scores": {d: 3 for d in phase["rate"]},
                "covered": [c["id"] for c in briefing["checklist"] if c["phase"] == phase["id"]],
                "evidence": [evidence],
                "habits": ["stated_complexity_unprompted"],
                "topics": {"python_dsa_library": 3} if is_code else {},
            },
        )
        assert submitted["status"] == "ok", submitted
        advanced = engine.advance_phase(session_id)
        if advanced["finished"]:
            break
        phase = advanced["phase"]
    assert expected == ["talk", "talk", "code", "talk", "talk"]

    debrief = engine.end_round(session_id)
    assert debrief["verdict"] == "Above the bar"
    assert "Nothing was executed" in debrief["correctnessNote"]

    for name in ("profile.json", "report.md", "skills.json"):
        assert "enumerate(nums)" not in read(tmp_path, name), f"{name} must not contain the pasted code"
    skills = json.loads(read(tmp_path, "skills.json"))
    assert [r["round"] for r in skills["rounds"]] == ["hld", "lld", "machine_coding", "dsa", "behavioural"]


def test_machine_coding_the_change_request_is_revealed_only_in_the_last_phase(engine):
    engine.set_profile(level="mid", language="java", no_resume=True)
    started = engine.start_session(round="machine coding")
    assert started["status"] == "ok"
    assert started["round"] == "machine_coding"
    assert "New requirement" not in json.dumps(started["phase"])

    session_id = started["sessionId"]
    last = started["phase"]
    while True:
        advanced = engine.advance_phase(session_id)
        if advanced["finished"]:
            break
        last = advanced["phase"]
    assert last["id"] == "extension"
    assert last["expects"] == "code"
    assert last["ask"].startswith("New requirement: ")
    assert engine.end_round(session_id)["status"] == "discarded"


def test_loop_chosen_rounds_run_one_per_sitting_and_end_in_a_combined_result(engine, tmp_path):
    engine.set_profile(level="mid", language="java", no_resume=True)
    assert engine.start_session(rounds=["hld", "banana"])["status"] == "error"

    first = engine.start_session(rounds=["system design", "lld", "behavioural", "LLD"])
    assert first["round"] == "hld"
    assert first["routedBy"] == "loop"
    assert first["loop"] == {"rounds": ["hld", "lld", "behavioural"], "done": [], "thisRound": "hld"}
    after_first = play(engine, first, 3)
    assert after_first["loop"] == {"status": "in_progress", "done": ["hld"], "remaining": ["lld", "behavioural"]}

    # A new sitting, with nothing named, picks up the loop where it stopped.
    second = engine.start_session()
    assert second["round"] == "lld"
    play(engine, second, 3)

    # A round outside the loop can be practised in between without touching it.
    aside = engine.start_session(round="dsa")
    assert "loop" not in aside
    assert "loop" not in play(engine, aside, 3)
    assert engine.get_progress()["loop"]["remaining"] == ["behavioural"]

    third = engine.start_session()
    assert third["round"] == "behavioural"
    combined = play(engine, third, 2)["loop"]
    assert combined["status"] == "complete"
    assert combined["verdict"].startswith("Close")
    assert combined["overall"] == 2.67
    assert len(combined["rounds"]) == 3
    assert combined["notDone"] == []

    profile = json.loads(read(tmp_path, "profile.json"))
    assert profile["loop"] is None
    assert len(profile["loops"]) == 1
    assert "## Interview loops" in read(tmp_path, "report.md")
    assert engine.start_session()["status"] == "ask"

    # "all" plans the full loop; closing it early reports what was not done.
    full = engine.start_session(rounds=["all"])
    assert full["round"] == "dsa"
    assert len(full["loop"]["rounds"]) == 5
    play(engine, full, 3)
    closed = engine.end_loop()["loop"]
    assert closed["status"] == "closed_early"
    assert closed["notDone"] == ["lld", "machine_coding", "hld", "behavioural"]
    assert engine.end_loop()["status"] == "empty"


def test_whiteboard_a_saved_excalidraw_file_becomes_components_and_connections_and_is_not_stored(engine, tmp_path):
    engine.set_profile(level="mid", no_resume=True)
    started = engine.start_session(round="hld")
    assert any("submit_whiteboard" in rule for rule in started["rules"])
    session_id = started["sessionId"]

    def box(id):
        return {"id": id, "type": "rectangle"}

    def label(id, container, text):
        return {"id": id, "type": "text", "containerId": container, "text": text}

    def arrow(id, start, end):
        return {
            "id": id,
            "type": "arrow",
            "startBinding": {"elementId": start} if start else None,
            "endBinding": {"elementId": end} if end else None,
        }

    scene = {
        "type": "excalidraw",
        "elements": [
            box("a"), label("ta", "a", "API  Gateway"),
            box("b"), label("tb", "b", "Redis cache"),
            box("c"), label("tc", "c", "Postgres"),
            {**box("gone"), "isDeleted": True},
            {"id": "d", "type": "ellipse"},
            arrow("ab", "a", "b"), label("tab", "ab", "read"),
            arrow("bc", "b", "c"),
            arrow("loose", "a", None),
            label("n", None, "100k requests per second"),
        ],
    }  # fmt: skip
    path = tmp_path / "design.excalidraw"
    path.write_text(json.dumps(scene), encoding="utf-8")

    assert engine.submit_whiteboard(session_id, str(tmp_path / "profile.json.txt"))["status"] == "rejected"
    assert engine.submit_whiteboard(session_id, str(tmp_path / "missing.excalidraw"))["status"] == "rejected"
    not_scene = tmp_path / "other.json"
    not_scene.write_text('{"hello":1}', encoding="utf-8")
    assert engine.submit_whiteboard(session_id, str(not_scene))["status"] == "rejected"

    board = engine.submit_whiteboard(session_id, str(path))
    assert board["status"] == "ok"
    assert board["board"] == {
        "components": ["API Gateway", "Redis cache", "Postgres", "unlabelled ellipse 1"],
        "connections": ["API Gateway -> Redis cache (read)", "Redis cache -> Postgres"],
        "notes": ["100k requests per second"],
        "looseArrows": 1,
    }

    # A line of the drawing can be cited as evidence in the rating that follows.
    submitted = engine.submit_answer(
        session_id,
        "It is on the board.",
        {
            "scores": {d: 3 for d in started["phase"]["rate"]},
            "covered": [],
            "evidence": [{"quote": "API Gateway -> Redis cache (read)", "kind": "strength", "note": "Cache on the read path"}],
            "habits": [],
        },
    )
    assert submitted["status"] == "ok", submitted
    engine.end_round(session_id)
    assert "Postgres" not in read(tmp_path, "profile.json")


def test_learn_mode_picks_the_weakest_topic_sets_a_time_and_a_quiz_updates_the_skill_map(engine, tmp_path):
    assert engine.start_lesson(round="hld")["status"] == "needs_profile"
    engine.set_profile(level="mid", language="python", no_resume=True)
    assert engine.start_lesson()["status"] == "ask"
    assert engine.start_lesson(topic="quantum teleportation")["status"] == "not_found"

    # Nothing practised yet: the first topic of the round, as a full 15-minute lesson.
    first = engine.start_lesson(round="system design")
    assert first["status"] == "ok"
    assert first["topic"] == {"id": "requirements_scoping", "label": "Requirements and scoping", "area": "Fundamentals"}
    assert first["minutes"] == 15
    assert len(first["plan"]) == 5
    assert "15 minutes" in first["teach"][0]

    # A named topic is found in whichever round has it; Java-only topics are hidden from a Python user.
    named = engine.start_lesson(topic="Deadlocks")
    assert named["round"] == "lld"
    assert named["topic"]["id"] == "deadlocks_races"
    assert engine.start_lesson(topic="java generics")["status"] == "not_found"

    lesson_id = named["lessonId"]

    def q(correct):
        return {"question": "Name one deadlock condition", "answer": "circular wait" if correct else "", "correct": correct}

    assert engine.submit_quiz(lesson_id, [q(True)])["status"] == "rejected"
    assert engine.submit_quiz(lesson_id, [q(True), q(True), {**q(True), "answer": " "}])["status"] == "rejected"

    failed = engine.submit_quiz(lesson_id, [q(True), q(False), q(False), q(False)])
    assert failed["status"] == "ok"
    assert failed["score"] == "1/4"
    assert failed["knownAs"] == "weak"
    assert engine.submit_quiz(lesson_id, [q(True), q(True), q(True)])["status"] == "error"

    # Now weak, it is the recommended LLD lesson, at ten minutes.
    again = engine.start_lesson(round="lld")
    assert again["topic"]["id"] == "deadlocks_races"
    assert again["minutes"] == 10
    assert engine.submit_quiz(again["lessonId"], [q(True), q(True), q(True)])["knownAs"] == "developing"

    assert "circular wait" not in read(tmp_path, "profile.json"), "quiz answers are not stored"
    skills = json.loads(read(tmp_path, "skills.json"))
    lld = next(r for r in skills["rounds"] if r["round"] == "lld")
    topic = next(t for t in lld["topics"] if t["id"] == "deadlocks_races")
    assert (topic["status"], topic["timesPractised"], topic["score"]) == ("developing", 2, 0.63)
