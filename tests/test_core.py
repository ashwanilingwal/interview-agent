import json
from datetime import datetime, timedelta, timezone

from interview_agent.core.catalog import available_rounds, get_round, questions_for
from interview_agent.core.memory import (
    MAX_SESSIONS,
    apply_digest,
    build_digest,
    compact_resume,
    new_profile,
    pick_question,
    recurring_habits,
    resume_claims,
    topic_statuses,
)
from interview_agent.core.router import resolve_round
from interview_agent.core.scoring import score_round
from interview_agent.core.session import advance_phase, create_session, current_phase, expected_items, record_answer, take_hint
from interview_agent.core.skillmap import build_skill_map
from interview_agent.core.types import LEVELS

spec = get_round("hld")
LLD = get_round("lld")
HLD_QUESTIONS = questions_for("hld")
question = HLD_QUESTIONS[0]
ANSWER = "First I would clarify the read to write ratio, and then put a cache in front of the store."
START = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)


def rating(phase, score, covered=(), habits=()):
    return {
        "scores": {d: score for d in phase["dimensions"]},
        "covered": list(covered),
        "evidence": [{"quote": "clarify the read to write ratio", "kind": "strength", "note": "Scopes before designing"}],
        "habits": list(habits),
    }


def at(minutes):
    """A timestamp `minutes` after the session start."""
    return (START + timedelta(minutes=minutes)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


END = at(60)


def start(level):
    return create_session(id="s1", spec=spec, question=question, level=level, mode="coach", started_at=at(0))


def answer(session, a_rating):
    return record_answer(session=session, spec=spec, question=question, answer=ANSWER, rating=a_rating)


def play(level, score, hint_in=None, skip=None, stop_after=None):
    """Plays every phase with the same score. `hint_in` takes one hint in that phase first."""
    session = start(level)
    everything = [item["id"] for item in expected_items(question, level)]
    for i in range(len(spec["phases"])):
        if stop_after is not None and i >= stop_after:
            break
        phase = current_phase(session, spec)
        if hint_in == phase["id"]:
            session = take_hint(session, spec, question)[0]
        if skip != phase["id"]:
            session, errors = answer(session, rating(phase, score, everything))
            assert session is not None, errors
        session = advance_phase(session, spec, at((i + 1) * 4))[0]
    return session


def test_router_explicit_round_and_keyword_rules_are_deterministic():
    cases = [
        ({"round": "hld"}, "hld"),
        ({"round": "HLD round"}, "hld"),
        ({"round": "System Design"}, "hld"),
        ({"round": "machine_coding"}, "machine_coding"),
        ({"round": "behavioral"}, "behavioural"),
        ({"request": "I want to practise system design for scalable services"}, "hld"),
        ({"round": "Low Level Design"}, "lld"),
        ({"request": "object-oriented class design practice"}, "lld"),
        ({"round": "Behavioral"}, "behavioural"),
        ({"round": "DSA"}, "dsa"),
        ({"round": "machine coding round"}, "machine_coding"),
        ({"request": "practise tell me about a time questions"}, "behavioural"),
        ({"request": "give me a low-level design problem"}, "lld"),
        ({"request": "machine coding practice please"}, "machine_coding"),
        ({"request": "some leetcode style dynamic programming"}, "dsa"),
        ({"request": "tell me about a time questions"}, "behavioural"),
        # An explicit round wins over conflicting words in the request.
        ({"round": "dsa", "request": "system design"}, "dsa"),
    ]
    for args, expected in cases:
        route = resolve_round(**args)
        assert route["kind"] == "round", args
        assert route["round"] == expected, args


def test_router_asks_when_nothing_or_more_than_one_round_matches():
    assert resolve_round()["kind"] == "ask"
    assert resolve_round(request="help me prepare")["kind"] == "ask"
    assert resolve_round(request="system design or algorithms, not sure") == {"kind": "ask", "candidates": ["hld", "dsa"]}


def test_rating_invented_quotes_and_wrong_dimensions_are_rejected():
    session = start("mid")
    phase = current_phase(session, spec)

    invented = rating(phase, 3)
    invented["evidence"][0]["quote"] = "I would shard by user id"
    updated, errors = answer(session, invented)
    assert updated is None and any("not a verbatim excerpt" in e for e in errors)

    wrong_dim = rating(phase, 3)
    wrong_dim["scores"]["depth"] = 4
    updated, errors = answer(session, wrong_dim)
    assert updated is None and any("scores.depth" in e for e in errors)

    updated, errors = answer(session, rating(phase, 3, ["not_an_item"], ["not_a_habit"]))
    assert updated is None and len(errors) == 2

    assert answer(session, rating(phase, 5))[0] is None
    # True is not a score, even though Python counts it as the integer 1.
    assert answer(session, rating(phase, True))[0] is None


def test_rating_quote_match_ignores_case_and_spacing_only():
    session = start("mid")
    loose = rating(current_phase(session, spec), 3)
    loose["evidence"][0]["quote"] = "Clarify the  read to write RATIO"
    assert answer(session, loose)[0] is not None


def test_scoring_same_answers_are_judged_against_the_bar_for_the_level():
    assert score_round(play("mid", 3), spec, question, END)["verdict"] == "above_bar"
    assert score_round(play("senior", 3), spec, question, END)["verdict"] == "at_bar"
    assert score_round(play("staff", 3), spec, question, END)["verdict"] == "below_bar"


def test_scoring_hints_skipped_phases_and_early_exits():
    hinted = score_round(play("senior", 3, hint_in="estimation"), spec, question, END)
    assert hinted["dimensionScores"]["estimation"] == 2.75
    assert hinted["verdict"] == "near_bar"
    assert hinted["hintsUsed"] == 1

    skipped = score_round(play("senior", 3, skip="deep_dive"), spec, question, END)
    assert skipped["dimensionScores"]["depth"] == 1
    assert skipped["verdict"] == "below_bar"

    early = score_round(play("mid", 3, stop_after=2), spec, question, END)
    assert early["verdict"] == "incomplete"
    assert early["dimensionScores"]["depth"] is None
    # Phases never reached do not count as missed.
    assert early["missedItems"] == []


def test_scoring_coverage_is_measured_per_topic():
    session = start("mid")
    session, _ = answer(session, rating(current_phase(session, spec), 3, ["us_core"]))
    session = advance_phase(session, spec, at(4))[0]
    scored = score_round(session, spec, question, END)
    assert scored["topicRatios"]["requirements_scoping"] == 0.5
    assert scored["missedItems"] == ["us_scale"]


def test_hints_ladder_goes_nudge_topic_then_answer_content():
    session = start("mid")
    hints = []
    for _ in range(3):
        session, _rung, hint = take_hint(session, spec, question)
        hints.append(hint)
    assert hints[0] == spec["phases"][0]["nudge"]
    assert hints[1] == "Think about requirements and scoping."
    assert hints[2].startswith("A strong answer here: Names the core flows")


def test_memory_digest_keeps_findings_not_the_answer():
    session = play("mid", 3)
    result = score_round(session, spec, question, END)
    digest = build_digest(session=session, question=question, result=result, date="2026-12-08")
    stored = json.dumps(apply_digest(new_profile(at(0)), digest, result, question, "now"))
    assert ANSWER not in stored
    assert "clarify the read to write ratio" in stored
    # The same quote cited in every phase is stored once.
    assert len(digest["strengths"]) == 1


def test_memory_sessions_are_capped_and_topic_levels_are_derived():
    profile = new_profile("2026-01-01T00:00:00.000Z")
    session = play("mid", 3)
    result = score_round(session, spec, question, END)
    for i in range(MAX_SESSIONS + 5):
        digest = {**build_digest(session=session, question=question, result=result, date="2026-12-01"), "id": f"s{i}"}
        profile = apply_digest(profile, digest, {**result, "topicRatios": {"caching": 1, "fanout": 0.2}}, question, "now")
    assert len(profile["sessions"]) == MAX_SESSIONS
    assert profile["sessionsTotal"] == MAX_SESSIONS + 5
    assert len(profile["topics"]["hld:caching"]) == 5
    assert profile["questionsAsked"] == [question["id"]]

    def bucket(today, topic):
        return next(s for s in topic_statuses(profile, spec, today) if s["topic"] == topic)["bucket"]

    assert bucket("2026-12-08", "caching") == "strong"
    assert bucket("2027-02-01", "caching") == "stale"
    assert bucket("2027-02-01", "fanout") == "weak"
    assert bucket("2026-12-08", "load_balancing") == "unseen"


def test_memory_habits_recur_only_when_seen_in_two_recent_sessions():
    profile = new_profile("2026-01-01T00:00:00.000Z")
    session = play("mid", 3)
    result = score_round(session, spec, question, END)
    base = build_digest(session=session, question=question, result=result, date="2026-12-01")
    profile = apply_digest(profile, {**base, "habits": ["no_numbers"]}, result, question, "now")
    assert recurring_habits(profile) == []
    profile = apply_digest(profile, {**base, "habits": ["no_numbers", "lost_structure"]}, result, question, "now")
    assert recurring_habits(profile) == ["no_numbers"]


def test_memory_questions_do_not_repeat_until_the_bank_is_exhausted():
    profile = new_profile("2026-01-01T00:00:00.000Z", "staff")
    seen = []
    for _ in HLD_QUESTIONS:
        picked = pick_question(profile, HLD_QUESTIONS, spec, "staff", "2026-12-08")
        assert picked["id"] not in seen
        seen.append(picked["id"])
        profile = {**profile, "questionsAsked": [*profile["questionsAsked"], picked["id"]]}
    assert pick_question(profile, HLD_QUESTIONS, spec, "staff", "2026-12-08")["id"] == seen[0]
    # A fresher is never given a question above their level.
    fresher = pick_question(new_profile("now", "fresher"), HLD_QUESTIONS, spec, "fresher", "2026-12-08")
    assert fresher["minLevel"] == "fresher"


def test_catalog_every_round_and_its_question_bank_are_internally_consistent():
    assert available_rounds() == ["hld", "lld", "machine_coding", "dsa", "behavioural"]
    for round_id in available_rounds():
        round_spec = get_round(round_id)
        phase_ids = {p["id"] for p in round_spec["phases"]}
        topic_ids = {t["id"] for t in round_spec["topics"]}
        rated = {d for p in round_spec["phases"] for d in p["dimensions"]}
        assert rated == {d["id"] for d in round_spec["dimensions"]}, f"{round_id}: every dimension is rated in some phase"
        assert len({h["id"] for h in round_spec["habits"]}) == len(round_spec["habits"]), f"{round_id}: habit ids are unique"
        assert len(topic_ids) == len(round_spec["topics"]), f"{round_id}: topic ids are unique"
        for t in round_spec["topics"]:
            assert t["area"] and t["workOn"], f"{round_id}/{t['id']}: needs an area and how to work on it"
        for d in round_spec["dimensions"]:
            assert d["workOn"], f"{round_id}/{d['id']}: needs how to work on it"
        for h in round_spec["habits"]:
            assert bool(h.get("fix")) == (h["kind"] == "bad"), f"{round_id}/{h['id']}: bad habits carry a fix"

        questions = questions_for(round_id)
        assert len({q["id"] for q in questions}) == len(questions), f"{round_id}: question ids are unique"
        for level in LEVELS:
            assert pick_question(new_profile("now", level), questions, round_spec, level, "2026-12-08"), f"{round_id}: no question for {level}"
        for q in questions:
            assert q["round"] == round_id
            prompts = q.get("phasePrompts") or {}
            assert set(prompts) <= phase_ids, f"{q['id']}: prompt for an unknown phase"
            assert len({c["id"] for c in q["checklist"]}) == len(q["checklist"]), f"{q['id']}: checklist ids are unique"
            for item in q["checklist"]:
                assert item["phase"] in phase_ids, f"{q['id']}/{item['id']}: unknown phase {item['phase']}"
                assert item["topic"] in topic_ids, f"{q['id']}/{item['id']}: unknown topic {item['topic']}"
            for phase_id in phase_ids:
                assert any(c["phase"] == phase_id for c in q["checklist"]), f"{q['id']}: nothing to grade against in {phase_id}"
                if round_id == "behavioural":
                    assert prompts.get(phase_id), f"{q['id']}: no prompt for {phase_id}"


def test_rating_any_topic_can_be_rated_for_depth_and_it_feeds_the_topic_score():
    phase = spec["phases"][0]

    updated, errors = answer(start("mid"), {**rating(phase, 3), "topics": {"redis": 5, "design_patterns": 2}})
    assert updated is None
    assert any("topics.redis" in e for e in errors)
    assert any('"design_patterns" is not a topic id' in e for e in errors)

    # Redis is on no checklist: depth 2 of 4 alone gives 0.33. Requirements has one of two
    # checklist items covered (0.5) and depth 4 (1.0), averaged to 0.75.
    mixed, _ = answer(start("fresher"), {**rating(phase, 3, ["us_core"]), "topics": {"redis": 2, "requirements_scoping": 4}})
    scored = score_round(advance_phase(mixed, spec, at(4))[0], spec, question, END)
    assert scored["topicRatios"]["redis"] == 0.33
    assert scored["topicRatios"]["requirements_scoping"] == 0.75


def test_pace_time_taken_is_compared_with_the_budget_of_the_answered_phases():
    # Each phase takes 4 minutes against budgets of 5, 5, 15, 10, 5: 20 of 40 minutes.
    on_time = score_round(play("mid", 3), spec, question, END)
    assert on_time["pace"] == 0.5
    assert on_time["slowPhases"] == []

    # One answer, then the round is ended 12 minutes in: 12 minutes on a 5-minute phase.
    answered, _ = answer(start("mid"), rating(spec["phases"][0], 3))
    slow = score_round(answered, spec, question, at(12))
    assert slow["pace"] == 2.4
    assert slow["slowPhases"] == ["requirements"]


def test_memory_missed_points_are_kept_per_topic_and_cleared_once_covered():
    session = play("fresher", 2)
    missed = score_round(session, spec, question, END)
    # play() marks everything covered; pretend nothing was.
    nothing = {**missed, "coveredItems": [], "missedItems": [i["id"] for i in expected_items(question, "fresher")]}
    digest = build_digest(session=session, question=question, result=nothing, date="2026-12-08")
    profile = apply_digest(new_profile("now", "fresher"), digest, nothing, question, "now")
    assert len(profile["gaps"]["hld:requirements_scoping"]) == 2
    assert profile["gaps"]["hld:id_generation"][0].startswith("Explains how short keys are generated")

    profile = apply_digest(profile, digest, missed, question, "now")
    assert profile["gaps"] == {}


def test_resume_summary_is_capped_and_matched_to_topics_by_alias():
    resume = compact_resume(
        years=4,
        skills=["Java", "Redis", " Redis ", "Multi-threading", "x" * 90, *(f"skill{i}" for i in range(40))],
        projects=[{"name": f"P{i}", "what": "w" * 400, "tech": ["Kafka", "Spring Boot"]} for i in range(9)],
    )
    assert len(resume["skills"]) == 30
    assert len(resume["skills"][3]) == 40
    assert len(resume["projects"]) == 6
    assert len(resume["projects"][0]["what"]) == 200

    assert [t["id"] for t in resume_claims(resume, spec, None)] == ["redis", "kafka"]
    assert [t["id"] for t in resume_claims(resume, LLD, "Java")] == ["dependency_injection", "concurrency", "java_collections"]
    assert resume_claims(None, spec, None) == []


def test_skill_map_lists_every_parameter_habit_and_topic_with_status_and_how_to_work_on_it():
    session = play("mid", 2)
    result = score_round(session, spec, question, at(90))
    digest = {
        **build_digest(session=session, question=question, result=result, date="2026-12-08"),
        "habits": ["no_numbers"],
        "pace": 1.6,
        "slowPhases": ["estimation"],
    }
    profile = {**new_profile("now", "mid"), "language": "python"}
    profile = apply_digest(profile, digest, {**result, "topicRatios": {"caching": 0.2, "redis": 1}}, question, "now")
    profile = apply_digest(profile, {**digest, "id": "s2"}, {**result, "topicRatios": {}}, question, "now")

    skill_map = build_skill_map(profile, [spec, LLD], "2026-12-08")
    hld = skill_map["rounds"][0]
    assert hld["sessions"] == 2
    assert len(hld["topics"]) == len(spec["topics"])
    assert next(p for p in hld["parameters"] if p["id"] == "architecture") == {
        "id": "architecture",
        "label": "Architecture",
        "bar": 3,
        "average": 2,
        "last": 2,
        "trend": "steady",
        "status": "below_bar",
        "workOn": spec["dimensions"][2]["workOn"],
    }
    assert {**hld["pace"], "note": ""} == {"average": 1.6, "status": "slow", "slowPhases": ["Capacity estimation"], "note": ""}

    def topic(round_map, topic_id):
        return next((t for t in round_map["topics"] if t["id"] == topic_id), None)

    caching = topic(hld, "caching")
    assert caching["status"] == "weak"
    assert caching["area"] == "Building blocks"
    assert caching["timesPractised"] == 1
    assert "eviction" in caching["workOn"]
    assert topic(hld, "redis")["status"] == "strong"
    assert topic(hld, "zookeeper")["status"] == "unseen"
    assert hld["workOnNext"][0] == "Caching"

    habit = next(h for h in hld["habits"] if h["id"] == "no_numbers")
    assert (habit["timesSeen"], habit["recurring"], bool(habit.get("fix"))) == (2, True, True)

    # A Python user is not shown Java-only topics.
    lld = skill_map["rounds"][1]
    assert lld["sessions"] == 0
    assert topic(lld, "python_gil_async")
    assert topic(lld, "java_generics") is None
    assert all(p["status"] == "not_assessed" for p in lld["parameters"])
