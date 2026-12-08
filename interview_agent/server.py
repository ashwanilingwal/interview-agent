"""Thin MCP layer: schemas in, engine call, compact JSON out. No logic lives here.

Argument names are camelCase because they are the wire names the host model sees.
Nothing here may print: stdout is the MCP channel.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, Field

from .core.types import Level, Mode, number
from .engine import Engine
from .store import FileStore

engine = Engine(FileStore())

server = MCPServer(
    "interview-agent",
    version="0.2.0",
    log_level="WARNING",
    instructions=(
        "Interview practice. You play the interviewer; this server decides the round, phase, scoring and memory. "
        "Begin with start_session for a mock interview, or start_lesson to study a topic. "
        "Every result has a `next` field: do what it says. "
        "Keep your own turns short and never reveal anything under `private`."
    ),
)


def reply(result: dict) -> CallToolResult:
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=result["status"] == "error")


class Project(BaseModel):
    name: str = Field(max_length=60)
    what: str = Field(max_length=200, description="One line: what they built and their part in it")
    tech: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=8)


class ResumeInput(BaseModel):
    years: float | None = Field(default=None, ge=0, le=60)
    skills: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=30)
    projects: list[Project] = Field(default_factory=list, max_length=6)


class EvidenceInput(BaseModel):
    quote: str = Field(description="Exact one-line excerpt of the answer, 10-160 characters")
    kind: Literal["strength", "weakness"]
    note: str = Field(description="What the quote shows, one short line")


class RatingInput(BaseModel):
    scores: dict[str, float] = Field(description="dimension id -> 1..4")
    covered: list[str] = Field(default_factory=list, description="Checklist ids this answer covered")
    evidence: list[EvidenceInput] = Field(description="At least one quote")
    habits: list[str] = Field(default_factory=list, description="Habit ids observed")
    topics: dict[str, float] = Field(default_factory=dict, description="topic id -> depth shown, 1..4")


class QuizResult(BaseModel):
    question: str = Field(max_length=300)
    answer: str = Field(max_length=1000, description="The candidate's answer, verbatim")
    correct: bool


SessionId = Annotated[str, Field(description="sessionId returned by start_session")]


@server.tool(
    description="Save the candidate level, target role, coding language, feedback mode and a compact summary of their resume. "
    "Call at onboarding or to change them."
)
def set_profile(
    level: Level | None = None,
    mode: Annotated[Mode | None, Field(description="coach = feedback after each answer; exam = feedback only at the end")] = None,
    targetRole: Annotated[str | None, Field(max_length=80)] = None,
    language: Annotated[str | None, Field(max_length=40)] = None,
    resume: Annotated[
        ResumeInput | None, Field(description="Facts extracted from the pasted resume. No name, contact details or employers.")
    ] = None,
    noResume: Annotated[bool, Field(description="true when the candidate has no resume to share")] = False,
) -> CallToolResult:
    return reply(
        engine.set_profile(
            level=level,
            mode=mode,
            target_role=targetRole,
            language=language,
            resume=resume.model_dump() if resume else None,
            no_resume=noResume,
        )
    )


@server.tool(
    description="Start one practice round. Pass `round` when the candidate named one (hld, lld, machine_coding, dsa, behavioural); "
    "otherwise pass their words as `request`. For several rounds as one interview loop pass `rounds` (or [\"all\"]): "
    "one round runs per sitting, and calling with no arguments continues the loop."
)
def start_session(
    round: Annotated[str | None, Field(max_length=40)] = None,
    request: Annotated[str | None, Field(max_length=400)] = None,
    rounds: Annotated[
        list[Annotated[str, Field(max_length=40)]] | None,
        Field(max_length=5, description='Two or more rounds to take as a loop, or ["all"]'),
    ] = None,
    level: Annotated[Level | None, Field(description="Overrides the saved level for this session")] = None,
    mode: Mode | None = None,
) -> CallToolResult:
    return reply(engine.start_session(round=round, request=request, rounds=rounds, level=level, mode=mode))


@server.tool(
    description="Record one candidate answer with your rating for the live phase. Rate only the dimensions listed in `phase.rate`. "
    "Rejected ratings must be fixed and resubmitted."
)
def submit_answer(
    sessionId: SessionId,
    answer: Annotated[str, Field(min_length=1, description="The candidate's answer, verbatim")],
    rating: RatingInput,
) -> CallToolResult:
    data = rating.model_dump()
    # JSON has one number type; 3.0 and 3 are the same score.
    data["scores"] = {key: number(value) for key, value in data["scores"].items()}
    data["topics"] = {key: number(value) for key, value in data["topics"].items()}
    return reply(engine.submit_answer(sessionId, answer, data))


@server.tool(
    description="Read a drawing the candidate saved from Excalidraw and get its components and connections. "
    "Pass the file path; the file is read locally and never stored."
)
def submit_whiteboard(
    sessionId: SessionId,
    path: Annotated[str, Field(max_length=1000, description="Absolute path of the saved .excalidraw file")],
) -> CallToolResult:
    return reply(engine.submit_whiteboard(sessionId, path))


@server.tool(description="Get the next hint for the live phase when the candidate is stuck. Each hint lowers that phase score.")
def request_hint(sessionId: SessionId) -> CallToolResult:
    return reply(engine.request_hint(sessionId))


@server.tool(description="Move to the next phase. A phase left without a rated answer counts as skipped.")
def advance_phase(sessionId: SessionId) -> CallToolResult:
    return reply(engine.advance_phase(sessionId))


@server.tool(
    description="Finish the round (also valid early). Returns the scored debrief and updates the memory file. The transcript is discarded."
)
def end_round(sessionId: SessionId) -> CallToolResult:
    return reply(engine.end_round(sessionId))


@server.tool(
    description="Learn mode. Start a short timed lesson: pass `round` to get the topic the candidate most needs, or `topic` to choose one. "
    "Returns what to teach and for how long."
)
def start_lesson(
    round: Annotated[str | None, Field(max_length=40)] = None,
    topic: Annotated[str | None, Field(max_length=80, description='A topic name such as "caching" or "deadlocks"')] = None,
) -> CallToolResult:
    return reply(engine.start_lesson(round=round, topic=topic))


@server.tool(description="Record the quiz that ends a lesson. Updates how well the candidate knows the topic. Answers are not stored.")
def submit_quiz(
    lessonId: Annotated[str, Field(description="lessonId returned by start_lesson")],
    results: Annotated[list[QuizResult], Field(min_length=3, max_length=5)],
) -> CallToolResult:
    return reply(engine.submit_quiz(lessonId, [item.model_dump() for item in results]))


@server.tool(description="Close the interview loop in progress before every round is done and get the combined result so far.")
def end_loop() -> CallToolResult:
    return reply(engine.end_loop())


@server.tool(
    description="Strengths, weaknesses, parameters below the bar, pace, recurring habits and what to study next, across all past sessions."
)
def get_progress() -> CallToolResult:
    return reply(engine.get_progress())


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
