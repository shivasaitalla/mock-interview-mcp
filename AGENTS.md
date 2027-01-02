# Project standards

Public repo on GitHub. **No Amazon internal references of any kind** — no internal
URLs, no package names, no service names, no ticket ids, no @amazon.com addresses.
Commits use the repo-local `user.email` (a GitHub noreply address); do not override it.

## Stack

Python, `uv` for deps, `pytest` for tests. MCP server via the official Python SDK.
No database — sessions are JSON files under `sessions/`. The only web server is the opt-in
browser call view (`MOCK_INTERVIEW_UI=1`, the `ui` extra): Starlette and uvicorn in the MCP
process, bound to `127.0.0.1` only, with exact `Host` and `Origin` checks and a one-use link.
Never widen the bind, add a route that skips those checks, or make the stdio server need it.

## Rules

- The rubric is data, not code. `rubric/*.md` and `questions/*.yaml` are the product;
  Python only loads, scores and renders them. A change in grading behaviour should be
  a content change, not a code change.
- Every answer-key item carries `kind: convergent|divergent`. Divergent items are never
  graded by matching the key. See `rubric/judge-rules.md` — those rules are binding,
  not advisory.
- One judge call per rubric dimension. No composite score, ever.
- No telemetry and no backend. The server never calls a model or any remote host: model calls
  belong to the host CLI, which sees the whole transcript. Voice stays CLI-side in VoiceMode,
  which sends audio and speech text to OpenAI unless its base URL lists are trimmed. The call
  view fetches nothing off-origin; every browser asset is vendored.
- Content from third-party sources requires an entry in `NOTICE.md` naming its licence
  before it is committed. CC BY-NC-ND and unlicensed sources are not usable at all.

## Testing

Unit tests for the scoring path and the YAML loader. Fixture transcripts covering a
weak, a mid and a strong answer, asserting the level each resolves to. Judge-prompt
changes must be re-run against those fixtures before merge.
