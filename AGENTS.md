# Interview Agent — repo guide

Local interview-practice engine exposed as a stdio MCP server. The host AI is the interviewer and
grader; code owns routing, phases, scoring and memory. Python, managed with uv.

## Layout

| Path | Contents | May import |
|---|---|---|
| `interview_agent/core/` | Pure logic: types, catalog, router, phase machine, scoring, memory, loops, whiteboard, skill map, report | only `core/` |
| `interview_agent/data/` | Round specs and question banks as JSON (`rounds/<id>.json`, `questions/<id>.json`) | — |
| `interview_agent/store.py` | Disk access (`~/.interview-agent/`) | `core` types |
| `interview_agent/engine.py` | Orchestration: one method per tool | `core`, `store` |
| `interview_agent/server.py` | MCP tool schemas; no logic | `engine`, `store` |
| `tests/` | pytest suites, including a full round over stdio | anything |

## Invariants

- `core/` has no disk access to the person's files, no clock, no randomness, no model calls. Dates
  and ids are passed in. (`catalog.py` reads the packaged JSON under `data/`, once.)
- Code decides what happens next. A model never picks the round, the phase, a score total or a verdict.
- A rating counts only after `validate_rating` passes; evidence quotes must be verbatim excerpts.
- Answers and code live only in the in-memory session and are dropped at `end_round`. `profile.json`
  holds findings only and stays bounded (caps are constants in `core/memory.py`).
- `profile.json` is the truth; `report.md` and `skills.json` are generated from it
  (`core/report.py`, `core/skillmap.py`). Only `FileStore.save` writes them.
- The resume is stored only as the capped summary built by `compact_resume`; never the pasted text.
- Every topic has an `area` and a `workOn` line, every dimension a `workOn`, every bad habit a `fix`.
- Keys in the data files, `profile.json` and tool results are camelCase and are a stable format:
  existing profiles must keep loading. Python names are snake_case; tool argument names in
  `server.py` are camelCase on purpose, because they are the wire names.
- Tool results are compact JSON with a `next` instruction. Keep them small: every byte is a token
  the person pays for.
- Coding rounds are paste-in and review-only: no editor, sandbox or code execution, and pasted code
  is an answer like any other (dropped at `end_round`). A phase with `expects: "code"` asks for it.
- Never write to stdout in the server; stdio is the MCP channel.
- Scores are rounded half up with `round2` (not the built-in `round`, which rounds half to even).

## Adding a round

1. Add `interview_agent/data/rounds/<round>.json` (phases, dimensions with a bar per level, topics, habits).
2. Add `interview_agent/data/questions/<round>.json` (questions with checklists).
3. List the id in `ROUND_FILES` in `core/catalog.py`. The router already knows all five round names.

`tests/test_core.py` checks every round and question bank for consistency.

## Commands

- `uv sync` — install dependencies into `.venv`.
- `uv run pytest` — all tests.
- `uv run interview-agent` — run the server on stdio.

The server uses the MCP Python SDK 2.x (`mcp.server.mcpserver.MCPServer`); 1.x's `FastMCP` import
no longer exists.
