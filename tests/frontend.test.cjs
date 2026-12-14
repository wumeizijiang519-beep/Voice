"use strict";

/**
 * Controller regression tests using Node's VM and a minimal DOM substitute.
 * These do NOT validate a real browser, audio device, microphone permissions,
 * audio decoding, visual layout, or the perceptual quality of cloned speech.
 * Run from the repository root: node tests/frontend.test.cjs
 * Requires Node.js 20+; there are no third-party JavaScript dependencies.
 */

const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { File } = require("node:buffer");
const { webcrypto } = require("node:crypto");

const staticDir = path.resolve(__dirname, "../src/voicepqr/static");
const html = fs.readFileSync(path.join(staticDir, "index.html"), "utf8");
const originalSource = fs.readFileSync(path.join(staticDir, "app.js"), "utf8");

class Element {
  constructor(id = "") {
    Object.assign(this, {
      id, value: "", textContent: "", hidden: false, disabled: false,
      children: [], style: {}, dataset: {}, attrs: {}, listeners: {},
      clientWidth: 500, currentTime: 0, duration: 1,
    });
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  querySelector() { return this.label ||= new Element(); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attrs[key] = value; }
  removeAttribute(key) { delete this.attrs[key]; if (key === "src") this.src = ""; }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  pause() {}
  load() {}
  play() { return Promise.resolve(); }
  focus() {}
  scrollIntoView() {}
  remove() {}
  click() {}
  getContext() {
    return { scale() {}, clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, fillRect() {} };
  }
}

function createHarness() {
  const nodes = new Map();
  for (const match of html.matchAll(/\bid="([^"]+)"/g)) nodes.set(match[1], new Element(match[1]));
  const element = (id) => {
    assert(nodes.has(id), `The controller references a missing HTML element: ${id}`);
    return nodes.get(id);
  };
  let nextTimer = 1;
  const timers = new Map();
  const schedule = (callback) => {
    const id = nextTimer++;
    timers.set(id, callback);
    return id;
  };
  const urls = new Map();
  let nextUrl = 1;
  let fetchHandler = () => { throw new Error("Unexpected fetch in frontend test"); };
  let stoppedTracks = 0;

  class Recorder {
    static isTypeSupported() { return true; }
    constructor() { this.state = "inactive"; this.mimeType = "audio/webm"; this.events = {}; }
    addEventListener(type, listener) { this.events[type] = listener; }
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; }
    deliverFinalAudio() {
      this.events.dataavailable({ data: new Blob(["test recording"], { type: "audio/webm" }) });
      this.events.stop();
    }
  }

  const sandbox = {
    console, Headers, AbortController, Blob, File, FormData, Response,
    Uint32Array, Float32Array, Date, Math, Number, Set, Map, Error,
    URL: {
      createObjectURL(blob) { const id = `blob:test-${nextUrl++}`; urls.set(id, blob); return id; },
      revokeObjectURL(id) { urls.delete(id); },
    },
    sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    document: {
      getElementById: element,
      createElement: () => new Element(),
      createRange: () => ({ selectNodeContents() {} }),
      querySelector: () => new Element(),
      querySelectorAll: () => [],
      body: new Element(),
    },
    navigator: {
      mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() { stoppedTracks += 1; } }] }) },
      clipboard: { writeText: async () => { throw new Error("Clipboard permission denied"); } },
    },
    MediaRecorder: Recorder,
    fetch: (...args) => fetchHandler(...args),
    window: {
      setTimeout: schedule, clearTimeout: (id) => timers.delete(id),
      setInterval: schedule, clearInterval: (id) => timers.delete(id),
      isSecureContext: true, MediaRecorder: Recorder, confirm: () => true,
      matchMedia: () => ({ matches: true }), getSelection: () => null,
      crypto: webcrypto, addEventListener() {}, devicePixelRatio: 1,
    },
  };
  vm.createContext(sandbox);
  // Expose the existing controller closure only in this VM copy. No test/debug
  // API is added to the production page, and no real timers or network run.
  const startup = /  initialize\(\);\n\}\)\(\);\s*$/;
  assert(startup.test(originalSource), "Controller startup changed; update the VM test adapter.");
  const source = originalSource.replace(startup, `
    globalThis.TEST = { state, saveProfile, loadProfiles, validateSynthesis,
      previewProfile, renderSelectedProfile, loadResultAudio, refreshJobs,
      schedulePoll, cancelJob, copyRecordingScript, toggleRecording,
      stopRecording, updateControls, connect };
  })();`);
  vm.runInContext(source, sandbox, { filename: "voicepqr-app-under-test.js" });
  const api = sandbox.TEST;
  api.state.health = health();
  for (const [id, value] of Object.entries({
    profileName: "我的声音", transcript: "你好，这是我的声音", synthesisText: "你好",
    seed: "42", temperature: "0.9", chunkChars: "180", pauseMs: "220", language: "Chinese",
  })) element(id).value = value;
  return {
    api, element, timers, urls, sandbox,
    route(handler) { fetchHandler = handler; },
    get stoppedTracks() { return stoppedTracks; },
  };
}

function health() {
  return { status: "ok", backend: "qwen", model_id: "Qwen/Qwen3-TTS-12Hz-0.6B-Base", max_text_chars: 5000, upload_max_mb: 30, auth_required: false, model_loaded: false };
}

function profile(id) {
  return { id, name: `我的声音 ${id}`, transcript: "你好，这是我的声音", audio: { duration_seconds: 10, sample_rate: 24000, warnings: [] } };
}

function activeJob() {
  return { id: "job-1", profile_id: "profile-1", text: "你好", status: "running", progress: 0.2, created_at: new Date().toISOString(), seed: 42 };
}

function jsonResponse(value) {
  return new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
}

function deferredRequests(harness) {
  const pending = new Map();
  harness.route((url, options) => {
    assert.equal(options.headers.get("Authorization"), "Bearer test-token");
    assert(!url.includes("test-token"), "Credentials must not enter audio URLs");
    return new Promise((resolve) => pending.set(url, resolve));
  });
  harness.api.state.token = "test-token";
  return (url, contents) => {
    assert(pending.has(url), `No pending audio request for ${url}`);
    pending.get(url)(new Response(new Blob([contents])));
  };
}

test("successful profile upload commits the UI without a follow-up read or duplicate-upload risk", async () => {
  const h = createHarness();
  h.api.state.file = new File(["test content"], "sample.wav", { type: "audio/wav" });
  let writes = 0;
  h.route(async (url, options) => {
    assert.equal(url, "/api/profiles");
    assert.equal(options.method, "POST", "A later failed read must not invalidate a successful upload");
    writes += 1;
    return jsonResponse(profile("profile-1"));
  });
  await h.api.saveProfile({ preventDefault() {} });
  assert.equal(writes, 1);
  assert.equal(h.api.state.selectedProfileId, "profile-1");
  assert.equal(h.api.state.profiles.length, 1);
  assert.equal(h.api.state.file, null);
  assert.equal(h.element("transcript").value, "");
  assert.equal(h.element("profileError").hidden, true);
});

test("connection recovery restores a saved voice and continues an active task after reload", async () => {
  const h = createHarness();
  let unavailable = true;
  let job = activeJob();
  h.route(async (url) => {
    if (url === "/api/health") return jsonResponse(health());
    if (unavailable) throw new Error("Temporary service interruption");
    if (url === "/api/profiles") return jsonResponse({ profiles: [profile("profile-1")] });
    if (url === "/api/jobs") return jsonResponse({ jobs: [job] });
    if (url === "/api/jobs/job-1") return jsonResponse(job);
    if (url === "/api/jobs/job-1/audio") return { ok: true, status: 200, blob: async () => new Blob(["test audio"]) };
    throw new Error(`Unexpected route ${url}`);
  });
  await assert.rejects(() => h.api.connect(), /无法连接/);
  assert.equal(h.api.state.connectedData, false);
  unavailable = false;
  assert.equal(await h.api.connect(), true);
  assert.equal(h.api.state.selectedProfileId, "profile-1");
  assert.equal(h.api.state.currentJob.status, "running");
  assert.equal(h.element("jobProgress").hidden, false);
  const poll = h.timers.get(h.api.state.pollTimer);
  assert.equal(typeof poll, "function");
  job = { ...job, status: "completed", progress: 1, duration_seconds: 5 };
  await poll();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(h.api.state.currentJob.status, "completed");
  assert.equal(h.element("resultOutput").hidden, false);
  assert.equal(h.api.state.resultId, "job-1");
});

test("synthesis rejects invalid seed, temperature, chunk size, pause and language before submission", () => {
  const h = createHarness();
  h.api.state.profiles = [profile("profile-1")];
  h.api.state.selectedProfileId = "profile-1";
  assert.equal(h.api.validateSynthesis().temperature, 0.9);
  for (const [id, invalid] of [["seed", "1.5"], ["temperature", "NaN"], ["chunkChars", "121"], ["pauseMs", "801"], ["language", "Unknown"]]) {
    const previous = h.element(id).value;
    h.element(id).value = invalid;
    assert.throws(() => h.api.validateSynthesis(), undefined, `${id} must be validated`);
    h.element(id).value = previous;
  }
  h.element("synthesisText").value = "字".repeat(5001);
  assert.throws(() => h.api.validateSynthesis(), /最多/);
});

test("protected reference-audio playback ignores an older response after selecting another voice", async () => {
  const h = createHarness();
  const resolveAudio = deferredRequests(h);
  h.api.state.profiles = [profile("a"), profile("b")];
  h.api.state.selectedProfileId = "a";
  h.api.renderSelectedProfile();
  const older = h.api.previewProfile();
  h.api.state.selectedProfileId = "b";
  h.api.renderSelectedProfile();
  const newer = h.api.previewProfile();
  resolveAudio("/api/profiles/b/audio", "voice B");
  await newer;
  const correctUrl = h.api.state.urls.profile;
  resolveAudio("/api/profiles/a/audio", "voice A");
  await older;
  assert.equal(h.api.state.urls.profile, correctUrl);
  assert.equal(await h.urls.get(correctUrl).text(), "voice B");
  assert.equal(h.element("previewProfile").disabled, false);
});

test("switching completed results cannot attach stale audio to the newly selected work", async () => {
  const h = createHarness();
  const resolveAudio = deferredRequests(h);
  h.api.state.currentJob = { id: "a", status: "completed" };
  const older = h.api.loadResultAudio("a");
  h.api.state.currentJob = { id: "b", status: "completed" };
  const newer = h.api.loadResultAudio("b");
  resolveAudio("/api/jobs/b/audio", "result B");
  await newer;
  resolveAudio("/api/jobs/a/audio", "result A");
  await older;
  assert.equal(h.api.state.resultId, "b");
  assert.equal(await h.api.state.resultBlob.text(), "result B");
  assert.equal(h.element("resultAudio").src, h.api.state.urls.result);
});

test("clipboard permission denial with no Selection object leaves a readable recording-script fallback", async () => {
  const h = createHarness();
  await h.api.copyRecordingScript();
  assert.equal(h.element("newProfilePanel").open, true);
  assert.equal(h.element("recordingGuide").open, true);
  assert(h.element("toasts").children.some((toast) => toast.textContent.includes("请选中文案")));
});

test("cancel applies a terminal server reply and keeps an uncertain network cancellation retryable", async () => {
  const h = createHarness();
  h.api.state.currentJob = activeJob();
  h.api.state.jobs = [activeJob()];
  h.route(async () => jsonResponse({ ...activeJob(), status: "cancelled", cancel_requested: true }));
  await h.api.cancelJob();
  assert.equal(h.api.state.currentJob.status, "cancelled");
  assert.equal(h.element("jobProgress").hidden, true);
  h.api.state.currentJob = activeJob();
  h.api.state.jobs = [activeJob()];
  h.route(async () => { throw new Error("Connection lost while cancelling"); });
  await h.api.cancelJob();
  assert.equal(h.api.state.currentJob.status, "running", "A lost response cannot prove cancellation");
  assert.equal(h.element("cancelJob").disabled, false);
  assert.equal(typeof h.timers.get(h.api.state.pollTimer), "function");
});

test("recording finalization blocks a second recorder, then enables saving the finished recording", async () => {
  const h = createHarness();
  await h.api.toggleRecording();
  const recorder = h.api.state.recorder;
  assert.equal(recorder.state, "recording");
  h.api.stopRecording();
  assert.equal(h.api.state.recordingFinalizing, true);
  assert.equal(h.element("recordButton").disabled, true);
  await h.api.toggleRecording();
  assert.equal(h.api.state.recorder, recorder, "No new recorder may start before the old final chunk arrives");
  recorder.deliverFinalAudio();
  assert.equal(h.api.state.recorder, null);
  assert.equal(h.api.state.recordingFinalizing, false);
  assert(h.api.state.file instanceof File);
  assert.equal(h.element("saveProfile").disabled, false);
  assert(h.stoppedTracks > 0, "Microphone tracks must be released");
});
