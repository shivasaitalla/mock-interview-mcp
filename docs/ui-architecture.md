# Local interview UI — CR4 and CR5 spec

Folds the component research into buildable scope. Lands in the repo as
`docs/ui-architecture.md` once CR1 raises.

The interview runs in a browser page that *looks* like a video call. The CLI agent
still drives: it calls the MCP tools, the server pushes state to the page, the page
renders and collects. No model call ever originates in the browser.

## Decisions, with the reason each was made

| Decision | Why |
|---|---|
| **Excalidraw**, not tldraw | tldraw is source-available; its SDK refuses to run in production without a licence key, and shipping it in an OSS repo leaves every downstream user needing their own. Excalidraw is MIT, unconditional. |
| **No WebRTC** | There is no remote peer. Mic is `getUserMedia` (Media Capture, a different spec), level is `AnalyserNode`, transport is a WebSocket. Avoid `@livekit/components-react`, which drags the whole WebRTC stack in for one visualiser. |
| **Scene JSON as the grading input**, PNG secondary | Arrows carry `startBinding.elementId` / `endBinding.elementId`, so connectivity is a directed edge list with no inference. Ground-truth text structure beats end-to-end image by +15–23 points on flowchart QA; symbolic conversion measurably reduces hallucinated edges. |
| **Normalise to stable Mermaid**, never raw JSON | Structural reasoning accuracy is format-dependent, and node relabeling or edge reordering alone shifts LLM graph results — nanoid-ordered JSON makes the grader drift between runs. Mermaid ranks highest across formats; PlantUML sometimes scores below the image baseline. |
| **Hand-written orb**, no dependency | No maintained standalone package exists; the only purpose-built one brings WebRTC. It is ~30 lines. |
| **Stylised presence, never a face** | Audio-only beat a humanoid avatar on anthropomorphism and intention-to-use (n=200); a realistic human ranked last at 17.5% against stylised alternatives with trust unchanged. Medium realism produces peak eeriness, and an indie project lands in the middle. |
| **Voice stays CLI-side** (VoiceMode) | Chrome stable's on-device recognition only supports `quality: "command"`, not dictation or conversation. `SpeechSynthesis` has no local-only guarantee at all. In-browser means shipping Moonshine + Kokoro and COOP/COEP headers. |

## CR4 — the UI

### Transport and serving
- Starlette + uvicorn in the same process as the MCP server. One WebSocket for
  server→page state pushes and page→server events.
- **Bind `127.0.0.1` by default.** The env override exists but its default is loopback;
  `os.environ.get("HOST", "0.0.0.0")` is a defect, not a convenience.
- **Validate the `Host` header** — reject anything that is not `127.0.0.1:<port>`.
  Loopback binding does NOT stop DNS rebinding: any site can point a short-TTL record
  at 127.0.0.1 and issue same-origin requests from its own page, and CORS cannot help
  because the attacker's origin is the one being enforced. The rebound request still
  carries `Host: evil.com`, so this check is the actual fix.
- **Validate `Origin` on the WebSocket upgrade.** WebSockets bypass CORS entirely and
  are not covered by Chrome's Local Network Access gating.
- Per-session random token in the URL the server opens, moved to a
  `SameSite=Strict; HttpOnly` cookie on first load and stripped from the URL. In
  memory only, never written to disk. Defends against other local processes; secondary
  to the two checks above.

### Excalidraw embedding
- Vendor the package and **all** assets into the Python package and serve them from our
  own origin. Set `window.EXCALIDRAW_ASSET_PATH` — it fetches fonts from a CDN by
  default, which would make the no-network claim false on first paint.
- Import-map path, no build step. React still loads; that is accepted.
- Read the scene via the `excalidrawAPI` ref: `getSceneElements()`, plus `onChange`
  for the diff feed.

### Presence orb
```js
analyser.getByteTimeDomainData(buf);              // 128 == silence
let sum = 0;
for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
const rms = Math.sqrt(sum / buf.length);
level += (rms - level) * 0.2;                     // smoothingTimeConstant does NOT
                                                  // apply to time-domain reads
```
`fftSize` 256–512 is plenty for one amplitude number. Drive CSS `scale` and blur.

**Open problem to solve in this CR.** VoiceMode speaks through system audio, so the
page has no stream to analyse for the *interviewer's* voice. Two halves:
- Candidate's own level: real, from `getUserMedia`.
- Interviewer's level: the server pushes `speaking: start|stop` and the page animates a
  synthetic envelope. Honest and cheap. Upgrade path is emitting real amplitude frames
  from the TTS wrapper, only if the fake one looks wrong.

### README correction (do it in this CR)
VoiceMode ships `VOICEMODE_STT_BASE_URLS` and `VOICEMODE_TTS_BASE_URLS` ending in
`https://api.openai.com/v1`, so **an install with no local services silently uses
OpenAI**. Document trimming those lists. Change the privacy claim to say what each
party receives: nothing is stored off-device and there is no backend or telemetry, but
the transcript reaches whichever model provider the CLI uses, and voice reaches OpenAI
unless those lists are trimmed. Local voice needs a one-time model download, so "no
network calls" is not defensible.

## CR5 — diagram ingestion and grading

### The pipeline
1. Debounced write of a semantic `graph.json` plus an append-only `changes.jsonl` diff
   feed, so the interviewer can follow the drawing as it happens rather than
   re-interpreting it each turn. (Pattern observed in a third-party repo that carries no
   licence — reimplement, do not copy.)
2. **Normaliser** → stable Mermaid edge list. Ids derived from labels, not nanoids.
   Deterministic ordering. Coordinates dropped. Same drawing must always produce
   byte-identical output.
3. **Semantic lint**, surfaced back to the candidate as interviewer questions, never
   swallowed as parse errors:
   - arrows with `null` bindings that visually connect two shapes — the candidate drew
     a connection but never snapped it, and the grader would silently lose the edge
   - unlabeled boxes
   - groups used as containment (VPC, region) that are not parent relations
   - one component named three different ways

### Rubric change
Extend **D3 Design Coherence** with checkable items now that a real graph exists: is
there a path from client to storage, are all components reachable, do the read and
write paths separate. Edit `rubric/system-design.md` and add diagram items to
`questions/url-shortener.yaml`.

**Sequencing: this must land after CR1**, which already edits
`questions/url-shortener.yaml`. Same file, guaranteed conflict otherwise.

### Turn-taking — budget most of CR5 here
Distinguishing "finished a thought" from "went quiet to draw" is the whole difference
between a video call and a chatbot with a timer. It is a policy over two signals,
silence duration × canvas-edit activity, and there is no library and no published best
practice. Expect a state machine and real tuning.

Baseline behaviour to implement: when the candidate has been silent *while actively
sketching*, check in rather than waiting or interrupting.

## Read before building
- `Ernestico98/mocksy` — MIT, Python, embedded Excalidraw, follows the drawing, checks
  in on silence-while-sketching, local Whisper + Kokoro, real barge-in. Closest existing
  implementation of this design.
- `celso-henrique/system-design-interview-simulator` — MIT, BYO-inference across CLI
  subscriptions, reads Excalidraw each turn.
- `tGhattas/sysdesign-board` — MIT, MCP server, reads the board as structured data and
  image, pins comments on components. Abandoned after its first burst.

**What none of them has, and what this project is actually for:** the rubric as an
editable file with explicit judge-rules against canonical-answer bias. Every one of
them hardcodes or hides its rubric. The UI is packaging; the rubric is the product.
