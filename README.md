# mock-interview-mcp

A mock interview practice tool that runs inside **your own** agent CLI — Claude Code,
Codex or Kiro. You bring the model; it brings the rubric.

**Status: design stage. No working code yet.**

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
| `end_interview` | Scores the transcript per dimension and writes an HTML scorecard |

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
