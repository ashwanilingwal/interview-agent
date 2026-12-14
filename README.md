# Interview Agent

Practise software interviews with the AI app you already use. Your AI (Claude Code, Claude Desktop,
Cursor or any other MCP host) plays the interviewer; this local server decides the round, the phase,
the scoring and what is remembered, so the result does not depend on the model's mood.

Five rounds: high-level design (HLD), low-level design (LLD), machine coding, DSA and behavioural.
Take one round, several, or the whole loop. Everything runs on your machine and costs nothing beyond
the AI app you already have.

## Install

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/getting-started/installation/).

Clone the repository and install its dependencies:

```bash
git clone https://github.com/ashwanilingwal/interview-agent.git
```

```bash
cd interview-agent && uv sync
```

Check that it works (optional):

```bash
uv run pytest
```

## Connect it to your AI app

The server speaks MCP over stdio. Replace `/absolute/path/to/interview-agent` with where you cloned it.

**Claude Code** — opening the cloned folder is enough; it reads `.mcp.json`. To use it from any
folder instead:

```bash
claude mcp add interview-agent -- uv run --directory /absolute/path/to/interview-agent interview-agent
```

**Claude Desktop, Cursor and other MCP hosts** — add this to the app's MCP configuration
(`claude_desktop_config.json` for Claude Desktop, `.cursor/mcp.json` for Cursor):

```json
{
  "mcpServers": {
    "interview-agent": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/interview-agent", "interview-agent"]
    }
  }
}
```

Restart the app after changing its configuration.

## Use

Say what you want in plain words, for example:

- "Start a system design round."
- "I want the full interview loop."
- "Teach me caching."
- "How am I doing?"

The first session asks for your level (fresher, mid, senior or staff), target role, coding language
and resume. Paste the resume or say you have none.

### One round, several, or the whole loop

Ask for a single round by name, or for several at once ("HLD, LLD and behavioural", or "the full
loop"). A loop runs one round per sitting: finish one today, and the next sitting continues where you
stopped. When the last round ends you get a combined result; you can also close a loop early.

### Coding rounds

In DSA and machine coding you write code in your own editor, in Java or Python, and paste it into
the chat. It is reviewed by reading. Nothing is executed and the code is not stored.

### Drawing a design

In the HLD and LLD rounds you can draw instead of describing. Use Excalidraw (excalidraw.com or its
editor extension), save the drawing as a `.excalidraw` file and give the interviewer the path. The
server reads the file locally and passes on only the labelled boxes, the arrows between them and
loose notes. The drawing is not stored.

### Learn mode

Ask to study instead of being interviewed. The server picks the topic you most need for a round (or
the one you name), sets a time from how well you know it (5, 10 or 15 minutes), and your AI teaches
it and asks 3-5 quiz questions. The quiz score updates the same topic record that interviews use.

## What it remembers

Everything lives in `~/.interview-agent/` on your machine (override with the `INTERVIEW_AGENT_HOME`
environment variable):

- `profile.json` — a compact resume summary (skills, projects, tech; no resume text), topic levels,
  the latest points missed per topic, recurring habits, questions asked, the last 20 session summaries.
- `report.md` — a readable report generated from the profile after every session.
- `skills.json` — every graded parameter, habit and topic of every round with its status, score,
  when it was last practised, what was missed and how to work on it.

Answers, pasted code, drawings and quiz answers are never saved. Only one-line quotes used as
evidence are kept. Delete the folder to start over.

## How scoring works

- Your AI rates each answer 1-4 on the dimensions of the current phase and must cite exact quotes
  from what you said.
- The server rejects ratings whose quotes are not in your answer, then computes the scores, the
  verdict against the bar for your level, your pace against each phase's time budget, topic coverage
  and what to study next.
- Hints lower the score of the phase they were used in; a skipped phase scores the minimum.

## Development

`AGENTS.md` describes the code layout and the rules the code follows. Run the tests with
`uv run pytest`.

## Licence

MIT. See `LICENSE`.
