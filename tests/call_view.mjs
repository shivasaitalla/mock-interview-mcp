// Runs the call view's handlers (ui/static/interview.js) in Node against a fake page, socket and microphone.
// Usage: node tests/call_view.mjs <path to interview.js>. Exits non-zero on the first failed check.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { register } from "node:module";

// The page's bare imports resolve to stubs that hand the board's props to the harness.
const stubs = {
  react: "export const createElement = (type, props, ...children) => ({ type, props, children });",
  "react-dom/client": "export const createRoot = () => ({ render: (tree) => (globalThis.board = tree.props) });",
  "@excalidraw/excalidraw":
    "export const Excalidraw = 'Excalidraw'; export const MainMenu = Object.assign(() => null, { DefaultItems: {} });",
};
register(
  "data:text/javascript," +
    encodeURIComponent(`
      const stubs = ${JSON.stringify(stubs)};
      export async function resolve(spec, context, next) {
        if (spec in stubs) return { url: "data:text/javascript," + encodeURIComponent(stubs[spec]), shortCircuit: true };
        return next(spec, context);
      }`),
);

const source = readFileSync(process.argv[2], "utf8");
const MAX_FRAME = 1 << 20;
const TOO_LARGE = "The drawing is too large to share with the interviewer.";
const tick = () => new Promise((resolve) => setImmediate(resolve));
let loads = 0;

class FakeSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  constructor() {
    this.readyState = FakeSocket.CONNECTING;
    this.sent = [];
    page.socket = this;
  }
  send(frame) {
    assert.equal(this.readyState, FakeSocket.OPEN, "sent on a socket that is not open");
    this.sent.push(JSON.parse(frame));
  }
  close() {
    this.readyState = FakeSocket.CLOSED;
  }
  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }
  scenes() {
    return this.sent.filter((f) => f.type === "scene").map((f) => f.elements);
  }
}

let page;

/** Load a fresh copy of the page: audioError is thrown by AudioContext, samples fills each audio buffer. */
async function load({ audioError = null, samples = 0.01 } = {}) {
  const track = { readyState: "live", muted: false, stopped: 0, stop() { this.stopped += 1; this.readyState = "ended"; } };
  const style = {};
  page = {
    track,
    level: () => style["--level"],
    status: { textContent: "" },
    dataset: {},
    scene: null,
    debounced: null,
    interval: null,
    now: 0, // the page's performance.now(), moved by the harness
  };
  Object.assign(globalThis, {
    window: globalThis,
    location: { origin: "http://127.0.0.1:9", pathname: "/interviews/x" },
    WebSocket: FakeSocket,
    MutationObserver: class { observe() {} },
    addEventListener: () => {},
    document: {
      body: { dataset: page.dataset },
      hidden: false,
      getElementById: () => ({}),
      querySelector: (sel) => (sel === ".status" ? page.status : { style: { setProperty: (k, v) => (style[k] = v) } }),
    },
    AudioContext: class {
      constructor() {
        if (audioError) throw audioError;
        this.state = "running";
      }
      createAnalyser() {
        return { fftSize: 0, getFloatTimeDomainData: (buf) => buf.fill(samples) };
      }
      createMediaStreamSource() {
        return { connect() {} };
      }
      resume() {}
      close() {}
    },
    // The scene debounce and the level meter run when the harness says, not on a clock.
    setTimeout: (fn) => ((page.debounced = fn), 1),
    clearTimeout: () => (page.debounced = null),
    setInterval: (fn) => ((page.interval = fn), 2),
    clearInterval: () => (page.interval = null),
  });
  Object.defineProperty(globalThis, "performance", { configurable: true, value: { now: () => page.now } });
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }) } },
  });
  // A distinct comment gives each load its own module instance.
  await import("data:text/javascript," + encodeURIComponent(`${source}\n// load ${++loads}`));
  await tick();
  return page;
}

function edit(elements) {
  globalThis.board.excalidrawAPI({ getSceneElements: () => elements });
  globalThis.board.onChange();
  page.debounced?.();
}

const checks = {
  async "an edit made while connecting is sent once the socket opens"() {
    await load();
    const rect = [{ id: "r", version: 1, type: "rectangle" }];
    edit(rect);
    assert.deepEqual(page.socket.scenes(), []);
    page.socket.open();
    assert.deepEqual(page.socket.scenes(), [rect]); // sent by the open handler, before any further edit
    edit(rect); // unchanged after the open: nothing new to send
    assert.deepEqual(page.socket.scenes(), [rect]);
  },

  async "a different scene with the same ids and versions is sent"() {
    await load();
    page.socket.open();
    const before = [{ id: "node", version: 3, versionNonce: 123, text: "Before" }];
    const after = [{ id: "node", version: 3, versionNonce: 456, text: "After" }];
    edit(before);
    edit(after);
    edit(after);
    assert.deepEqual(page.socket.scenes(), [before, after]);
  },

  async "the size warning clears on the next scene sent, or on reloading the last one shared, and only the size warning"() {
    await load();
    page.socket.open();
    edit([{ id: "t", version: 1, text: "x".repeat(MAX_FRAME) }]);
    assert.equal(page.status.textContent, TOO_LARGE);
    assert.deepEqual(page.socket.scenes(), []);
    const fits = [{ id: "t", version: 2, text: "Fits again" }];
    edit(fits);
    assert.deepEqual(page.socket.scenes(), [fits]);
    assert.equal(page.status.textContent, "");
    edit([{ id: "t", version: 3, text: "x".repeat(MAX_FRAME) }]);
    assert.equal(page.status.textContent, TOO_LARGE);
    edit(fits); // reloading the exact drawing last shared: the server already has it
    assert.deepEqual(page.socket.scenes(), [fits]);
    assert.equal(page.status.textContent, "");
    page.status.textContent = "Some call status.";
    edit([{ id: "t", version: 4, text: "Still fits" }]);
    assert.equal(page.status.textContent, "Some call status.");
  },

  async "the orb gives each new sample a fifth of the weight"() {
    await load({ samples: 0.01 }); // RMS .01; level += (rms - level) * 0.2 gives .002, shown ×10
    page.socket.open();
    assert.equal(page.dataset.mic, "live");
    page.interval();
    assert.equal(page.level(), "0.020");
    page.interval();
    assert.equal(page.level(), "0.036");
  },

  async "an unchanged speaking flag is repeated at least once a second"() {
    await load({ samples: 0 }); // a silent mic: the flag never changes
    page.socket.open();
    const reports = [];
    for (page.now = 0; page.now <= 3000; page.now += 50) {
      const before = page.socket.sent.length;
      page.interval();
      for (const f of page.socket.sent.slice(before)) if (f.type === "candidate_activity") reports.push(page.now);
    }
    assert.ok(reports.length >= 3, `only ${reports.length} reports in 3 s`);
    reports.push(3000);
    for (let i = 1; i < reports.length; i++) assert.ok(reports[i] - reports[i - 1] <= 1000, `no report from ${reports[i - 1]} to ${reports[i]} ms`);
  },

  async "unavailable input sends no mic reports, so the server reads the mic as unknown"() {
    await load({ samples: 0 });
    page.socket.open();
    page.interval();
    const before = page.socket.sent.length;
    for (const [key, stale] of [["muted", true], ["readyState", "ended"]]) {
      const fresh = page.track[key];
      page.track[key] = stale;
      for (let t = 0; t < 12000; t += 50) {
        page.now += 50;
        page.interval();
      }
      assert.equal(page.level(), "0");
      page.track[key] = fresh;
    }
    document.hidden = true;
    for (let t = 0; t < 3000; t += 50) (page.now += 50), page.interval();
    assert.deepEqual(page.socket.sent.slice(before), []);
    document.hidden = false;
    page.now += 50;
    page.interval(); // sampling resumes: reports resume
    assert.deepEqual(page.socket.sent.slice(before), [{ type: "candidate_activity", speaking: false }]);
  },

  async "a fresh page shares no empty board, but a cleared drawing is shared"() {
    await load();
    page.socket.open();
    edit([]); // a reload or a second tab: the stored drawing must not be wiped by an untouched board
    assert.deepEqual(page.socket.scenes(), []);
    const rect = [{ id: "r", version: 1, type: "rectangle" }];
    edit(rect);
    edit([]); // cleared on purpose
    assert.deepEqual(page.socket.scenes(), [rect, []]);
  },

  async "clearing a first drawing too large to share drops its size warning, and only the size warning"() {
    await load();
    page.socket.open();
    edit([{ id: "t", version: 1, text: "x".repeat(MAX_FRAME) }]);
    assert.equal(page.status.textContent, TOO_LARGE);
    edit([]); // nothing was ever shared, so the empty board is still not sent
    assert.deepEqual(page.socket.scenes(), []);
    assert.equal(page.status.textContent, "");
    page.status.textContent = "Some call status.";
    edit([]);
    assert.equal(page.status.textContent, "Some call status.");
  },

  async "a failed audio setup releases the microphone"() {
    const error = Object.assign(new Error("no audio"), { name: "NotSupportedError" });
    await load({ audioError: error });
    assert.equal(page.track.stopped, 1);
    assert.equal(page.dataset.mic, "unavailable");
    assert.equal(page.interval, null);
  },
};

let failed = 0;
process.on("unhandledRejection", (err) => {
  process.exitCode = 1;
  console.error(`unhandled rejection: ${err?.stack ?? err}`);
});
for (const [name, check] of Object.entries(checks)) {
  try {
    await check();
    await tick();
    console.log(`ok   ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL ${name}\n${err.stack}`);
  }
}
if (failed) process.exitCode = 1;
