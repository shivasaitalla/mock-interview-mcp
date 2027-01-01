# mock-interview-mcp

A mock interview practice tool that runs inside **your own** agent CLI — Claude Code,
Codex or Kiro. You bring the model; it brings the rubric.

**Status: the interview loop works; scoring is not implemented yet.** `end_interview` returns the
raw transcript. Per-dimension scoring and the HTML scorecard come later.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Python 3.10+.

    git clone https://github.com/shivasaitalla/mock-interview-mcp.git
    cd mock-interview-mcp
    uv sync --locked

The server runs from this checkout: it reads `rubric/` and `questions/` here and writes sessions to
`sessions/` here (gitignored). In the commands below, replace `/abs/path/to/mock-interview-mcp` with the
checkout's absolute path (`pwd` prints it).

`sessions/` must be on a filesystem that supports hard links (a normal local disk does; FAT/exFAT and some
network mounts do not): each session file is published with `os.link`, so a duplicate session id is refused
rather than overwritten.

## Wire it into your CLI

It is a stdio MCP server. Register it once, then ask your CLI to start a mock interview.

Claude Code:

    claude mcp add mock-interview -- uv --directory /abs/path/to/mock-interview-mcp run --no-sync mock-interview-mcp

Codex:

    codex mcp add mock-interview -- uv --directory /abs/path/to/mock-interview-mcp run --no-sync mock-interview-mcp

Kiro CLI:

    kiro-cli mcp add --name mock-interview --command uv --args '["--directory", "/abs/path/to/mock-interview-mcp", "run", "--no-sync", "mock-interview-mcp"]'

`--no-sync` keeps launches offline and fast; run `uv sync --locked` again after you pull.

## Why this exists

Every AI interview product hides its rubric on a server. The loudest complaint about
the best-funded one is that it grades adherence to its own canonical answer and
penalises valid approaches that differ from it.

So: the rubric is a file in this repo. You can read it, disagree with it, and edit it.

## How it works

One MCP server, three tools, loaded into whichever CLI you already use:

| Tool | Does |
|---|---|
| `start_interview` | Returns the interviewer brief, the rubric and the opening question |
| `record_turn` | Appends to the transcript, returns which rubric items remain uncovered |
| `end_interview` | Ends the session and returns the raw transcript, uncovered items and session file path. Scoring is not implemented yet |

The brief tells your CLI to disclose the question's `interviewer_facts` (scale numbers and the
like) only when the candidate asks, as a real interviewer would. Coverage is optional: `record_turn` takes
an optional `covered_items` list of checklist ids the candidate has addressed and never guesses coverage
from the text. The transcript is stored raw, every turn verbatim with its role and a probe flag, so a
later scorer can judge it fresh.

Voice is not our problem: pair it with [VoiceMode](https://github.com/mbailey/voicemode),
which is already an MCP server with a blocking `converse` tool. Interviews are
turn-based, so its lack of barge-in costs little.

## Scope

- System design and behavioural/STAR. **No coding or DSA** — no code execution, no editor.
- Local only. No backend, no accounts, no telemetry. Sessions are JSON on your disk.
- Because you own the judge, scores here are **practice feedback, not a credential**.
  You can ask your own CLI to reveal the rubric or go easy. That is fine — it is
  your practice. It does mean these scores can never be credible to a third party,
  and this project will not pretend otherwise.

## Layout

    rubric/system-design.md   7 dimensions x 4 levels
    rubric/judge-rules.md     how to grade without canonical-answer bias
    questions/*.yaml          per-question answer keys, tagged convergent/divergent

## Licence

Code: MIT. Rubric and question content: CC BY 4.0. See `NOTICE.md` for provenance.
