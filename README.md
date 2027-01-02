# mock-interview-mcp

A mock interview practice tool that runs inside **your own** agent CLI — Claude Code,
Codex or Kiro. You bring the model; it brings the rubric.

**Status: the interview loop, per-dimension scoring and the offline HTML scorecard work.**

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
rather than overwritten. Two interviews started on the same question in the same second get distinct
ids: the second takes a fractional-second suffix, such as `url-shortener-20270101T090000.482113Z` instead of
`url-shortener-20270101T090000Z`. Each write also takes an advisory lock on a hidden `.<id>.lock` file
beside the session, so seven judges recording scores at once lose none.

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

One MCP server, six tools, loaded into whichever CLI you already use:

| Tool | Does |
|---|---|
| `start_interview` | Returns the interviewer brief, the rubric and the opening question |
| `record_turn` | Appends to the transcript, returns which rubric items remain uncovered |
| `end_interview` | Ends the session and returns the raw transcript, uncovered items, session file path, the length-normalised transcript and seven judge prompts |
| `record_score` | Checks one dimension's judge verdict against the transcript and answer key, and stores it |
| `get_scorecard` | Returns the seven dimension scores and a level estimate with its evidence; refuses while any dimension is missing |
| `render_scorecard` | Writes the scorecard as one offline HTML file beside the session and returns its path; refuses while any dimension is missing |

The brief tells your CLI to disclose the question's `interviewer_facts` (scale numbers and the
like) only when the candidate asks, as a real interviewer would. Coverage is optional: `record_turn` takes
an optional `covered_items` list of checklist ids the candidate has addressed and never guesses coverage
from the text. The transcript is stored raw, every turn verbatim with its role and a probe flag, so a
later scorer can judge it fresh.

### Scoring

The server never calls a model. `end_interview` hands your CLI seven judge prompts, one per rubric
dimension (D1–D7), each built fresh from the transcript, the question's answer key and the rubric.
Your CLI runs each prompt in a **fresh subagent** with no interviewer context and passes the JSON reply
to `record_score` with its dimension. The brief asks for this, but the server cannot check it: keeping
the judge separate from the interviewer is your responsibility.

`record_score` rejects a verdict whose quotes are not the candidate's words at the turns it cites, or whose
answer-key items do not match the dimension. Resending an identical verdict is a no-op; a different one for
an already scored dimension is refused unless it sets `replace: true`. `get_scorecard` names any dimension
still missing. It gives each dimension's level, the count of items not addressed and a level estimate
(the lower middle of the assessed levels, with the quotes behind it) — never a composite score.

`render_scorecard` writes the same scorecard to `sessions/<session_id>.html` and returns its absolute path.
The page is a single UTF-8 file with inline styles and no scripts, and it fetches nothing, so it opens
offline. It shows every dimension's level or abstention, each answer-key item, the level estimate and
the whole transcript in order with probe turns marked; every quote links to the turn it came from. The
candidate's words and the judge's text are escaped, so HTML or a URL in them shows as plain text. Calling
it again rewrites the file atomically.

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
