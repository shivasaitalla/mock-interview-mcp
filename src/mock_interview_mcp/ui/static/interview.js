// The call view: the board, the interviewer's synthetic presence and the candidate's microphone orb.
// Audio never leaves the page: only a speaking flag is sent. The page's CSP keeps every request on
// this origin, so Excalidraw's esm.sh font fallback and online features cannot be reached.

// Before Excalidraw loads: its fonts, locales and chunks come from the vendored copy.
window.EXCALIDRAW_ASSET_PATH = "/static/vendor/excalidraw/";

const SMOOTHING = 0.2; // weight of each new sample; smoothingTimeConstant does not apply to time-domain reads
const FFT_SIZE = 512;
const SPEAKING_RMS = 0.02; // ponytail: fixed threshold; calibrate per mic if it misfires
const HOLD_MS = 300; // stay "speaking" through short gaps between words
const TICK_MS = 50;
const REPORT_MS = 1000; // repeat the speaking flag this often: the server reads a silent mic only from fresh reports
const SCENE_DEBOUNCE_MS = 250;
const MAX_FRAME = 1 << 20; // the server closes larger frames (ws.py MAX_FRAME)
const TOO_LARGE = "The drawing is too large to share with the interviewer.";

const body = document.body;
const set = (key, value) => (body.dataset[key] = value);
const status = document.querySelector(".status");
const candidateOrb = document.querySelector("#candidate .orb");

// --- Connection --------------------------------------------------------------------------------------

const socket = new WebSocket(`${location.origin.replace(/^http/, "ws")}${location.pathname}/ws`);
let ended = false;
const send = (frame) => socket.readyState === WebSocket.OPEN && socket.send(frame);

socket.onopen = () => {
  set("call", "live");
  sendScene(); // an edit made while connecting
};
socket.onmessage = ({ data }) => {
  const event = JSON.parse(data);
  if (event.type === "speaking") set("interviewer", event.state === "start" ? "speaking" : "idle");
  if (event.type === "ended") end();
  if (event.type === "check_in") status.textContent = event.text; // the interviewer's nudge, shown, not spoken
};
socket.onclose = () => {
  stopMic();
  set("interviewer", "idle");
  if (!ended) {
    set("call", "lost");
    status.textContent = "Disconnected from the interview. Your drawing is still here.";
  }
};

function end() {
  ended = true;
  stopMic();
  set("interviewer", "idle");
  set("call", "ended");
  status.textContent = "The interview has ended.";
  socket.close();
}

// --- Microphone: local level only ----------------------------------------------------------------------

let stream = null;
let audio = null;
let timer = null;
let speaking = false;
let reportedAt = -Infinity;

function setSpeaking(value) {
  const now = performance.now();
  if (value === speaking && now - reportedAt < REPORT_MS) return;
  speaking = value;
  reportedAt = now;
  send(JSON.stringify({ type: "candidate_activity", speaking }));
}

function stopMic() {
  clearInterval(timer);
  timer = null;
  setSpeaking(false);
  stream?.getTracks().forEach((track) => track.stop());
  stream = null;
  audio?.close();
  audio = null;
  candidateOrb.style.setProperty("--level", "0");
  if (body.dataset.mic === "live") set("mic", "off");
}

async function startMic() {
  if (!navigator.mediaDevices?.getUserMedia) return set("mic", "unavailable");
  set("mic", "asking");
  try {
    // The browser's permission prompt is the consent: nothing is captured until it is granted.
    stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
  } catch (err) {
    return set("mic", err.name === "NotAllowedError" || err.name === "SecurityError" ? "denied" : "unavailable");
  }
  if (ended || socket.readyState > WebSocket.OPEN) return stopMic();
  let analyser;
  try {
    audio = new AudioContext();
    analyser = audio.createAnalyser();
    analyser.fftSize = FFT_SIZE;
    audio.createMediaStreamSource(stream).connect(analyser);
  } catch {
    stopMic(); // granted but unusable: release the microphone rather than hold it with no meter
    return set("mic", "unavailable");
  }
  const samples = new Float32Array(analyser.fftSize);
  let level = 0;
  let loudAt = -Infinity;
  set("mic", "live");
  // An AudioContext may start suspended until the page gets a gesture; drawing on the board is one.
  const resume = () => audio?.resume();
  addEventListener("pointerdown", resume);
  addEventListener("keydown", resume);
  timer = setInterval(() => {
    const track = stream?.getAudioTracks()[0];
    // Unavailable input — a muted or ended track, a suspended context, a hidden tab — is not silence: send
    // nothing, so the server's reports go stale and it stops counting the quiet until sampling resumes.
    if (!track || track.readyState !== "live" || track.muted || audio.state !== "running" || document.hidden) {
      level = 0;
      candidateOrb.style.setProperty("--level", "0");
      return;
    }
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const s of samples) sum += s * s;
    level += (Math.sqrt(sum / samples.length) - level) * SMOOTHING;
    candidateOrb.style.setProperty("--level", Math.min(1, level * 10).toFixed(3));
    const now = performance.now();
    if (level > SPEAKING_RMS) loudAt = now;
    setSpeaking(now - loudAt < HOLD_MS);
  }, TICK_MS);
}

addEventListener("pagehide", () => {
  stopMic();
  socket.close();
});

// --- Board ---------------------------------------------------------------------------------------------

let api = null;
let sentFrame = "";
let drawn = false; // this page has shared a drawing, so an empty board from here on is a deliberate clear
let sceneTimer = null;

// onChange also fires for pointer moves and view changes; send only a scene the server has not had.
// Compared as the frame itself: ids and versions repeat across loaded drawings.
function sendScene() {
  if (!api || socket.readyState !== WebSocket.OPEN) return; // onopen sends it
  const elements = api.getSceneElements();
  // A reload or a second tab opens on an empty board; sharing it would wipe the drawing the server holds.
  if (!drawn && !elements.length) {
    if (status.textContent === TOO_LARGE) status.textContent = ""; // the oversized drawing is gone
    return;
  }
  const frame = JSON.stringify({ type: "scene", elements });
  if (frame !== sentFrame) {
    if (new TextEncoder().encode(frame).length > MAX_FRAME) {
      status.textContent = TOO_LARGE;
      return;
    }
    socket.send(frame);
    sentFrame = frame;
    drawn = true;
  }
  // Sent, or the server already has it (e.g. the last shared drawing reloaded): the board is shared again.
  if (status.textContent === TOO_LARGE) status.textContent = "";
}

function onChange() {
  clearTimeout(sceneTimer);
  sceneTimer = setTimeout(sendScene, SCENE_DEBOUNCE_MS);
}

// Board tools link off this origin (the Mermaid dialog's syntax docs, the help dialog). Strip those links as
// they render, so nothing on the board navigates away from the local page.
// ponytail: rescans every anchor on each DOM change; walk the mutation records if that ever shows in a profile.
new MutationObserver(() => {
  for (const a of document.querySelectorAll("a[href]")) if (a.origin !== location.origin) a.removeAttribute("href");
}).observe(body, { subtree: true, childList: true, attributes: true, attributeFilter: ["href"] });

try {
  const [{ createElement: h }, { createRoot }, { Excalidraw, MainMenu }] = await Promise.all([
    import("react"),
    import("react-dom/client"),
    import("@excalidraw/excalidraw"),
  ]);
  const item = MainMenu.DefaultItems;
  createRoot(document.getElementById("board")).render(
    h(
      Excalidraw,
      {
        excalidrawAPI: (a) => (api = a),
        onChange,
        aiEnabled: false,
        validateEmbeddable: () => false,
        langCode: "en",
      },
      // Only local actions: the default menu adds links to excalidraw.com, social sites and the help docs.
      h(MainMenu, null, h(item.LoadScene), h(item.Export), h(item.SaveAsImage), h(item.ClearCanvas),
        h(item.ToggleTheme), h(item.ChangeCanvasBackground)),
    ),
  );
  set("board", "ready");
} catch (err) {
  set("board", "failed");
  status.textContent = "The drawing board failed to load.";
  throw err;
}

startMic();
