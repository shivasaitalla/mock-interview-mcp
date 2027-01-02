# mock-interview-mcp

A mock interview practice tool that runs inside **your own** agent CLI — Claude Code,
Codex or Kiro. You bring the model; it brings the rubric.

**Status: the interview loop, per-dimension scoring, the offline HTML scorecard and an optional
local browser call view work.**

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

### Optional: the browser call view

The interview can also show as a local page that looks like a call: a whiteboard, your microphone
level and a presence orb for the interviewer. It is off unless you ask for it. Install the `ui`
extra, then register the server with `MOCK_INTERVIEW_UI=1` in its environment:

    uv sync --locked --extra ui
    claude mcp add mock-interview -- env MOCK_INTERVIEW_UI=1 uv --directory /abs/path/to/mock-interview-mcp run --no-sync mock-interview-mcp

Codex takes the same `env MOCK_INTERVIEW_UI=1` prefix before `uv`; for Kiro, pass `--command env` and
put `"MOCK_INTERVIEW_UI=1", "uv"` first in `--args`. A plain
`uv sync --locked` removes the extra again, so keep `--extra ui` when you sync after a pull.

- The page is served from the MCP server's own process, for as long as it runs, on `127.0.0.1` only,
  at a random free port. `MOCK_INTERVIEW_UI_PORT` fixes the port; `MOCK_INTERVIEW_UI_HOST` accepts
  nothing but `127.0.0.1`. With the variable unset the server opens no socket at all.
- `start_interview` opens your default browser on a one-use link, which swaps itself for a cookie
  scoped to that interview and redirects to the clean address. It also returns that clean address
  as `ui_url`, which reopens the page only in the browser that followed the link. Requests with any
  other `Host`, or WebSocket upgrades from any other `Origin`, are refused.
- Your microphone level is measured in the page and only "speaking" or "not speaking" is sent to
  the server; no audio leaves the browser. Everything the page loads, including the Excalidraw
  board and its fonts, is vendored and served locally.
- The interviewer's orb is estimated: each interviewer `record_turn` starts it for about the time
  the words take to say (at most 12 seconds), and the next candidate turn or `end_interview` stops
  it. For it to line up, the CLI records its own turn *before* speaking it — with VoiceMode, before
  calling `converse`. The brief asks for this.
- The drawing goes to the local server over that socket. About 0.4 s after the last edit it becomes a
  revision: the labelled boxes and the arrows bound between them, with layout and ids dropped, so
  moving a box changes nothing. Beside the session, `sessions/<session_id>/changes.jsonl` gets one
  line per component or arrow added or removed, and `sessions/<session_id>/graph.json` holds the
  latest revision.
- If you go quiet for 12 seconds while still drawing, the page shows "How’s the sketch coming
  along?" as text, and the CLI gets it on its next `record_turn` as `check_in`. Questions about
  what the board leaves unclear (an unlabeled box, an arrow attached at one end, one component under
  two names) come back the same way, once each, as `diagram_questions`.
- `end_interview` freezes the board: an edit that reached the server first is in the frozen
  diagram, and anything after it is refused. The frozen Mermaid is saved in the session file, and
  only D3's judge sees it. Without the call view, or with nothing drawn, the D3 judge marks the
  diagram items not addressed.

See [`docs/ui-architecture.md`](docs/ui-architecture.md) for the design.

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
answer-key items do not match the dimension. D3 may also quote whole lines of the frozen diagram, checked
against the diagram as it was frozen, and may add `diagram_questions` where the board and the transcript
disagree, citing both; a disagreement is a question for the candidate, never a penalty. Resending an identical verdict is a no-op; a different one for
an already scored dimension is refused unless it sets `replace: true`. `get_scorecard` names any dimension
still missing. It gives each dimension's level, the count of items not addressed and a level estimate
(the lower middle of the assessed levels, with the quotes behind it) — never a composite score.

`render_scorecard` writes the same scorecard to `sessions/<session_id>.html` and returns its absolute path.
The page is a single UTF-8 file with inline styles and no scripts, and it fetches nothing, so it opens
offline. It shows every dimension's level or abstention, each answer-key item, the level estimate and
the whole transcript in order with probe turns marked; every transcript quote links to the turn it came from. The
candidate's words and the judge's text are escaped, so HTML or a URL in them shows as plain text. A quote
from the diagram has no turn to link to, so it shows as plain text marked "diagram". Calling
it again rewrites the file atomically.

Voice is not our problem: pair it with [VoiceMode](https://github.com/mbailey/voicemode),
which is already an MCP server with a blocking `converse` tool. Interviews are
turn-based, so its lack of barge-in costs little.

### Keeping voice local

Out of the box VoiceMode is not local. `VOICEMODE_STT_BASE_URLS` and `VOICEMODE_TTS_BASE_URLS` are
comma-separated lists tried in order, and both default to a local service followed by
`https://api.openai.com/v1`, so an install with no local services can send your audio and the
interviewer's speech text to OpenAI. To keep voice on your machine, install the local services
once, which downloads their models (the Whisper base model is about 142 MB; Kokoro fetches its
model on first use):

    voicemode service install whisper
    voicemode service install kokoro

then remove `https://api.openai.com/v1` from both lists, in `~/.voicemode/voicemode.env` or in
VoiceMode's own MCP environment:

    VOICEMODE_STT_BASE_URLS=http://127.0.0.1:2022/v1
    VOICEMODE_TTS_BASE_URLS=http://127.0.0.1:8880/v1

With the fallback gone, voice fails rather than silently going to OpenAI when a local service is down.

## Scope

- System design and behavioural/STAR. **No coding or DSA** — no code execution, no editor.
- What leaves your machine, and to whom. This project stores everything locally — sessions,
  scorecards and the call view are files and a loopback socket on your disk — and has no backend,
  no accounts and no telemetry. But your CLI is the interviewer and the judge, so every turn of the
  transcript necessarily reaches whichever model provider your CLI uses. And VoiceMode, if you use
  it, can send audio and speech text to OpenAI by default unless you trim its base URLs (above).
- Because you own the judge, scores here are **practice feedback, not a credential**.
  You can ask your own CLI to reveal the rubric or go easy. That is fine — it is
  your practice. It does mean these scores can never be credible to a third party,
  and this project will not pretend otherwise.

## Layout

    rubric/system-design.md   7 dimensions x 4 levels
    rubric/judge-rules.md     how to grade without canonical-answer bias
    questions/*.yaml          per-question answer keys, tagged convergent/divergent
    docs/ui-architecture.md   the optional browser call view's design

## Licence

Code: MIT. Rubric and question content: CC BY 4.0. See `NOTICE.md` for provenance.
