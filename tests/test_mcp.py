"""Starts the real server as a child process and drives a whole round over MCP, the same way
an AI app would."""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters, stdio_client


async def _round_over_stdio(home):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "interview_agent.server"],
        env={**os.environ, "INTERVIEW_AGENT_HOME": str(home)},
    )
    async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()

        async def call(name, **arguments):
            result = await client.call_tool(name, arguments)
            return json.loads(result.content[0].text), result.is_error

        tools = (await client.list_tools()).tools
        assert sorted(t.name for t in tools) == [
            "advance_phase",
            "end_loop",
            "end_round",
            "get_progress",
            "request_hint",
            "set_profile",
            "start_lesson",
            "start_session",
            "submit_answer",
            "submit_quiz",
            "submit_whiteboard",
        ]
        # The wire names stay camelCase, and nested inputs are described to the host.
        schema = next(t for t in tools if t.name == "submit_answer").input_schema
        assert sorted(schema["required"]) == ["answer", "rating", "sessionId"]

        assert (await call("start_session", round="hld"))[0]["status"] == "needs_profile"
        assert (await call("set_profile", level="mid"))[0]["status"] == "ok"
        assert (await call("start_session", round="hld"))[0]["status"] == "needs_resume"
        resume = {"years": 2, "skills": ["Redis"], "projects": [{"name": "Feed", "what": "Built the home feed cache", "tech": ["Redis"]}]}
        assert (await call("set_profile", resume=resume))[0]["status"] == "ok"

        started, _ = await call("start_session", request="I want a system design round")
        assert started["status"] == "ok"
        session_id = started["sessionId"]
        answer = "I would ask about scale first, since a read heavy system needs a cache in front of the database."

        rejected, _ = await call(
            "submit_answer",
            sessionId=session_id,
            answer=answer,
            rating={
                "scores": {"requirements": 3, "communication": 3},
                "evidence": [{"quote": "I would use consistent hashing", "kind": "strength", "note": "Invented"}],
            },
        )
        assert rejected["status"] == "rejected"

        unknown, is_error = await call("request_hint", sessionId="nope")
        assert unknown["status"] == "error" and is_error
        assert (await call("request_hint", sessionId=session_id))[0]["rung"] == 1

        # Which question comes first depends on the profile, so take a real checklist id from it.
        first_item = started["private"]["checklist"][0]["id"]
        phase = started["phase"]
        while True:
            submitted, _ = await call(
                "submit_answer",
                sessionId=session_id,
                answer=answer,
                rating={
                    "scores": {d: 3 for d in phase["rate"]},
                    "covered": [first_item],
                    "evidence": [{"quote": "a read heavy system needs a cache", "kind": "strength", "note": "Links scale to design"}],
                    "habits": ["clarified_scope_first"],
                },
            )
            assert submitted["status"] == "ok", submitted
            advanced, _ = await call("advance_phase", sessionId=session_id)
            if advanced["finished"]:
                break
            phase = advanced["phase"]

        debrief, _ = await call("end_round", sessionId=session_id)
        assert debrief["status"] == "ok"
        assert debrief["hintsUsed"] == 1
        assert debrief["reportPath"] == str(home / "report.md")

        profile = json.loads((home / "profile.json").read_text(encoding="utf-8"))
        assert profile["sessionsTotal"] == 1
        assert (await call("get_progress"))[0]["status"] == "ok"


def test_a_full_hld_round_over_stdio_mcp(tmp_path):
    asyncio.run(_round_over_stdio(tmp_path))
