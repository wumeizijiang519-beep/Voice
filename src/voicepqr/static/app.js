"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const ACTIVE = new Set(["queued", "running"]);
  const STATUS = { queued: "等待生成", running: "正在生成", completed: "已完成", failed: "生成失败", cancelled: "已取消" };
  const EXAMPLES = {
    greeting: { language: "Chinese", text: "你好，很高兴与你见面。忙了一天，记得给自己留一点放松的时间。希望这段熟悉的声音，能给你带来一个轻松的好心情。" },
    research: { language: "Chinese", text: "今天，我们来聊一个有趣的问题：机器人怎样从人的演示中学会操作？通过观察动作和环境之间的关系，机器人可以学习抓取、移动和放置物体。在真实场景中，及时发现错误，并根据新的观察调整动作，同样非常重要。" },
    english: { language: "English", text: "Hello, this is my voice. Today I would like to share a simple idea: start with something small, learn from the result, and make it a little better each time." },
  };
  const state = {
    health: null,
    profiles: [],
    jobs: [],
    selectedProfileId: "",
    currentJob: null,
    file: null,
    token: readSession("voicepqr-token"),
    authorized: false,
    connectedData: false,
    saving: false,
    submitting: false,
    refreshing: false,
    pollTimer: null,
    healthTimer: null,
    recorder: null,
    stream: null,
    recordingStarted: 0,
    recordingInterval: null,
    recordingTimeout: null,
    recordingError: false,
    microphonePending: false,
    recordingFinalizing: false,
    urls: { source: null, profile: null, result: null },
    resultBlob: null,
    resultId: null,
    resultLoadId: null,
    resultLoadVersion: 0,
    profileLoadVersion: 0,
    waveform: null,
    selectedJobVersion: 0,
  };

  class ApiError extends Error {
    constructor(message, status = 0) {
      super(message);
      this.name = "ApiError";
      this.status = status;
    }
  }

  function readSession(key) {
    try { return sessionStorage.getItem(key) || ""; } catch { return ""; }
  }

  function writeSession(key, value) {
    try { value ? sessionStorage.setItem(key, value) : sessionStorage.removeItem(key); } catch { /* Private browser settings can forbid storage. */ }
  }

  function detailMessage(payload, fallback) {
    const detail = payload && (payload.detail || payload.error || payload.message);
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => {
        const field = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "";
        return `${field ? `${field}：` : ""}${item.msg || "请检查输入内容"}`;
      }).join("；");
    }
    return fallback;
  }

  async function request(path, options = {}) {
    const { json, timeoutMs = 30000, ...fetchOptions } = options;
    const headers = new Headers(fetchOptions.headers || {});
    if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
    if (json !== undefined) {
      headers.set("Content-Type", "application/json");
      fetchOptions.body = JSON.stringify(json);
    }
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(path, {
        ...fetchOptions,
        headers,
        signal: controller.signal,
        cache: "no-store",
        mode: "same-origin",
        credentials: "same-origin",
      });
      if (!response.ok) {
        let payload = null;
        try { payload = await response.json(); } catch { /* Some proxies return plain HTML. */ }
        if (response.status === 401) {
          state.authorized = false;
          $("authPanel").hidden = false;
          setConnection("需要访问令牌", false);
        }
        throw new ApiError(detailMessage(payload, `请求失败（${response.status}），请稍后重试。`), response.status);
      }
      return response;
    } catch (error) {
      if (error.name === "AbortError") throw new ApiError("请求超时。请检查服务是否仍在运行，然后重试。");
      if (error instanceof ApiError) throw error;
      throw new ApiError("暂时无法连接声音服务。请检查启动窗口是否仍在运行。");
    } finally {
      window.clearTimeout(timeout);
    }
  }

  async function requestJSON(path, options) {
    const response = await request(path, options);
    return response.status === 204 ? null : response.json();
  }

  function toast(message, error = false) {
    const box = document.createElement("div");
    box.className = `toast${error ? " error" : ""}`;
    box.textContent = message;
    $("toasts").append(box);
    window.setTimeout(() => {
      box.classList.add("removing");
      window.setTimeout(() => box.remove(), 220);
    }, error ? 7000 : 4200);
  }

  function inlineError(id, message = "") {
    $(id).textContent = message;
    $(id).hidden = !message;
  }

  function setConnection(label, connected = true) {
    $("connectionLabel").textContent = label;
    $("connectionStatus").className = `connection-status ${connected ? "connected" : "disconnected"}`;
  }

  function replaceUrl(kind, blob) {
    if (state.urls[kind]) URL.revokeObjectURL(state.urls[kind]);
    state.urls[kind] = blob ? URL.createObjectURL(blob) : null;
    return state.urls[kind];
  }

  function clearAudio(id, kind) {
    const audio = $(id);
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    replaceUrl(kind, null);
  }

  function formatSeconds(seconds) {
    const value = Number(seconds);
    if (!Number.isFinite(value)) return "";
    return value >= 60 ? `${Math.floor(value / 60)} 分 ${Math.round(value % 60)} 秒` : `${value.toFixed(1)} 秒`;
  }

  function formatDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
  }

  function isBusyJob() {
    return Boolean(state.currentJob && ACTIVE.has(state.currentJob.status));
  }

  function updateControls() {
    const text = $("synthesisText").value;
    const chars = Array.from(text).length;
    $("characterCount").textContent = String(chars);
    $("characterCount").classList.toggle("at-limit", chars >= (state.health?.max_text_chars || 5000));
    const hasProfile = state.profiles.some((profile) => profile.id === state.selectedProfileId);
    $("firstVoiceHelp").hidden = hasProfile;
    const activeRecording = state.microphonePending || state.recordingFinalizing || Boolean(state.recorder && state.recorder.state !== "inactive");
    $("generateButton").disabled = !hasProfile || !text.trim() || chars > (state.health?.max_text_chars || 5000) || state.submitting || isBusyJob() || !state.health;
    $("generateButton").title = !hasProfile ? "请先录制或导入自己的声音，并保存音色" : !text.trim() ? "请先填写想说的话" : "";
    $("generateButton").querySelector("span").textContent = state.submitting ? "正在提交…" : isBusyJob() ? "正在生成声音…" : "用我的声音说";
    $("saveProfile").disabled = state.saving || !state.file || activeRecording || !$("profileName").value.trim() || !$("transcript").value.trim();
    $("saveProfile").querySelector("span").textContent = state.saving ? "正在检查并保存…" : "保存我的音色";
    $("recordButton").disabled = state.saving || state.microphonePending || state.recordingFinalizing;
    $("audioFile").disabled = state.saving || Boolean(activeRecording);
    $("deleteProfile").disabled = !hasProfile || state.jobs.some((job) => job.profile_id === state.selectedProfileId && ACTIVE.has(job.status));
    const profile = state.profiles.find((item) => item.id === state.selectedProfileId);
    $("selectedVoiceHint").textContent = profile ? `正在使用：${profile.name}` : "请先创建或选择一个音色";
  }

  async function loadHealth() {
    const health = await requestJSON("/api/health");
    state.health = health;
    const small = String(health.model_id || "").includes("0.6B");
    $("modelLabel").textContent = health.backend === "mock" ? "测试引擎" : `Qwen3-TTS · ${small ? "0.6B" : "1.7B"}`;
    $("modelDescription").textContent = health.backend === "mock" ? "仅验证界面流程" : small ? "轻量声音克隆" : "高品质声音克隆";
    $("modelLabel").title = health.model_id || "";
    $("mockBanner").hidden = health.backend !== "mock";
    $("maxCharacters").textContent = String(health.max_text_chars || 5000);
    // Native maxlength counts UTF-16 code units, whereas the server counts Unicode characters.
    $("synthesisText").maxLength = (health.max_text_chars || 5000) * 2;
    $("generationNote").textContent = health.model_loaded ? "长文会自动分段，完成后可试听和下载。" : "首次生成会下载公共模型权重，不会上传你的人声。加载可能需要几分钟。";
    const needsToken = health.auth_required && !state.token;
    const awaitingAuth = health.auth_required && !state.authorized;
    $("authPanel").hidden = !awaitingAuth;
    setConnection(awaitingAuth ? "需要访问令牌" : "服务已就绪", !awaitingAuth);
    updateControls();
    return !needsToken;
  }

  function renderProfiles() {
    const select = $("profileSelect");
    select.replaceChildren();
    for (const profile of state.profiles) {
      const option = document.createElement("option");
      option.value = profile.id;
      option.textContent = profile.name;
      select.append(option);
    }
    if (!state.profiles.some((item) => item.id === state.selectedProfileId)) {
      state.selectedProfileId = state.profiles[0]?.id || "";
    }
    select.value = state.selectedProfileId;
    $("savedVoices").hidden = state.profiles.length === 0;
    $("newVoiceTitle").textContent = state.profiles.length ? "添加另一个声音样本" : "创建我的音色";
    if (!state.profiles.length) $("newProfilePanel").open = true;
    renderSelectedProfile();
  }

  function renderSelectedProfile() {
    state.profileLoadVersion += 1;
    clearAudio("profileAudio", "profile");
    $("profileAudio").hidden = true;
    $("previewProfile").disabled = false;
    const profile = state.profiles.find((item) => item.id === state.selectedProfileId);
    $("profileSummary").replaceChildren();
    $("qualityReport").replaceChildren();
    $("qualityReport").hidden = true;
    if (!profile) { updateControls(); return; }
    const audio = profile.audio || {};
    const summary = document.createElement("p");
    const seconds = formatSeconds(audio.duration_seconds);
    summary.textContent = [seconds, audio.sample_rate ? `${Number(audio.sample_rate) / 1000} kHz` : "", "参考录音"].filter(Boolean).join(" · ");
    const transcript = document.createElement("p");
    transcript.textContent = profile.transcript;
    transcript.title = profile.transcript;
    $("profileSummary").append(summary, transcript);
    const warnings = Array.isArray(audio.warnings) ? audio.warnings : [];
    $("qualityReport").hidden = false;
    $("qualityReport").classList.toggle("needs-check", warnings.length > 0);
    const title = document.createElement("strong");
    title.textContent = warnings.length ? "录音建议" : "录音基础检查已通过";
    $("qualityReport").append(title);
    const messages = warnings.length ? warnings : ["录音时长和音量可用。最终相似度还取决于清晰度、说话方式和准确逐字稿。"];
    for (const message of messages) {
      const line = document.createElement("p");
      line.textContent = String(message);
      $("qualityReport").append(line);
    }
    updateControls();
  }

  async function loadProfiles() {
    const result = await requestJSON("/api/profiles");
    state.profiles = Array.isArray(result.profiles) ? result.profiles : [];
    renderProfiles();
  }

  function setFile(file) {
    inlineError("profileError");
    if (!file) return;
    const maxBytes = (state.health?.upload_max_mb || 30) * 1024 * 1024;
    if (file.size > maxBytes) {
      inlineError("profileError", `录音文件太大，请使用不超过 ${state.health?.upload_max_mb || 30} MB 的文件。`);
      return;
    }
    if (!file.size) { inlineError("profileError", "这个文件是空的，请重新选择或录制。"); return; }
    if (!String(file.type).startsWith("audio/") && !/\.(wav|mp3|m4a|flac|ogg|oga|webm|aac|mp4|opus)$/i.test(file.name)) {
      inlineError("profileError", "请选择 WAV、MP3、M4A、FLAC、OGG 或 WebM 音频文件。");
      return;
    }
    state.file = file;
    $("fileLabel").textContent = file.name;
    $("fileDescription").textContent = `${(file.size / 1024 / 1024).toFixed(2)} MB · 请确认试听内容与逐字稿一致`;
    $("dropZone").classList.add("has-file");
    $("sourceAudio").src = replaceUrl("source", file);
    $("sourcePreview").hidden = false;
    updateControls();
  }

  function resetFile() {
    state.file = null;
    $("audioFile").value = "";
    clearAudio("sourceAudio", "source");
    $("sourcePreview").hidden = true;
    $("dropZone").classList.remove("has-file");
    $("fileLabel").textContent = "把录音拖到这里";
    $("fileDescription").textContent = "3–30 秒 · 推荐 10–20 秒清晰人声";
    inlineError("profileError");
    updateControls();
  }

  function releaseMicrophone() {
    window.clearInterval(state.recordingInterval);
    window.clearTimeout(state.recordingTimeout);
    state.recordingInterval = null;
    state.recordingTimeout = null;
    if (state.stream) {
      state.stream.getTracks().forEach((track) => track.stop());
      state.stream = null;
    }
    $("recordButton").classList.remove("recording");
    $("recordLabel").textContent = "或直接录一段";
    $("recordTime").hidden = true;
    updateControls();
  }

  function stopRecording() {
    const recorder = state.recorder;
    if (!recorder || recorder.state === "inactive") return;
    state.recordingFinalizing = true;
    updateControls();
    try {
      recorder.stop();
    } catch {
      state.recordingError = true;
      state.recorder = null;
      state.recordingFinalizing = false;
      releaseMicrophone();
      inlineError("profileError", "未能结束录音，请重新录制或选择已有的录音文件。");
    }
  }

  async function toggleRecording() {
    if (state.saving || state.microphonePending || state.recordingFinalizing) return;
    if (state.recorder && state.recorder.state !== "inactive") {
      stopRecording();
      return;
    }
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      $("microphoneHelp").textContent = "麦克风需要 localhost 或 HTTPS。请用本机启动窗口给出的地址打开页面，也可直接选择录音文件。";
      $("microphoneHelp").hidden = false;
      return;
    }
    if (!window.MediaRecorder) {
      $("microphoneHelp").textContent = "当前浏览器不支持直接录音。请用系统录音工具录制后上传。";
      $("microphoneHelp").hidden = false;
      return;
    }
    state.microphonePending = true;
    updateControls();
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
      const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((type) => MediaRecorder.isTypeSupported(type));
      const recorder = new MediaRecorder(state.stream, mimeType ? { mimeType } : undefined);
      state.recorder = recorder;
      state.recordingError = false;
      const chunks = [];
      recorder.addEventListener("dataavailable", (event) => { if (event.data.size > 0) chunks.push(event.data); });
      recorder.addEventListener("error", () => {
        if (state.recorder !== recorder) return;
        state.recordingError = true;
        inlineError("profileError", "录音中断，请检查麦克风后重新录制。");
        stopRecording();
        releaseMicrophone();
      });
      recorder.addEventListener("stop", () => {
        if (state.recorder !== recorder) return;
        state.recorder = null;
        state.recordingFinalizing = false;
        releaseMicrophone();
        if (!state.recordingError && chunks.length) {
          const type = recorder.mimeType || chunks[0].type || "audio/webm";
          const extension = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
          const blob = new Blob(chunks, { type });
          setFile(new File([blob], `我的录音-${new Date().toISOString().slice(0, 10)}.${extension}`, { type }));
          toast("录音已准备好。请试听，并填写与录音一致的逐字稿。");
        }
        updateControls();
      }, { once: true });
      recorder.start(250);
      state.recordingStarted = Date.now();
      $("recordButton").classList.add("recording");
      $("recordLabel").textContent = "停止录音";
      $("recordTime").textContent = "00:00";
      $("recordTime").hidden = false;
      $("microphoneHelp").hidden = true;
      state.recordingInterval = window.setInterval(() => {
        const seconds = Math.min(30, Math.floor((Date.now() - state.recordingStarted) / 1000));
        $("recordTime").textContent = `00:${String(seconds).padStart(2, "0")}`;
      }, 200);
      // Stop slightly before the server limit to leave room for container/codec padding.
      state.recordingTimeout = window.setTimeout(() => {
        if (state.recorder === recorder && recorder.state !== "inactive") { stopRecording(); toast("已接近 30 秒，录音已自动停止。"); }
      }, 29500);
      updateControls();
    } catch (error) {
      state.recorder = null;
      state.recordingFinalizing = false;
      releaseMicrophone();
      const denied = error.name === "NotAllowedError" || error.name === "PermissionDeniedError";
      $("microphoneHelp").textContent = denied ? "麦克风权限未开启。可在浏览器地址栏允许麦克风，或改为上传音频文件。" : "无法打开麦克风。请检查设备连接及浏览器权限，或直接上传录音。";
      $("microphoneHelp").hidden = false;
    } finally {
      state.microphonePending = false;
      updateControls();
    }
  }

  async function saveProfile(event) {
    event.preventDefault();
    if (state.saving || state.microphonePending || state.recordingFinalizing || state.recorder?.state === "recording") return;
    inlineError("profileError");
    if (!state.file) { inlineError("profileError", "请先上传或录制一段自己的声音。"); return; }
    const name = $("profileName").value.trim();
    const transcript = $("transcript").value.trim();
    if (!name || !transcript) { inlineError("profileError", "请填写音色名称和录音逐字稿。"); return; }
    const form = new FormData();
    form.append("audio", state.file);
    form.append("name", name);
    form.append("transcript", transcript);
    state.saving = true;
    updateControls();
    try {
      const profile = await requestJSON("/api/profiles", { method: "POST", body: form, timeoutMs: 90000 });
      state.selectedProfileId = profile.id;
      // The successful write response is authoritative. A failed follow-up read
      // must never make a completed upload look like it needs to be repeated.
      state.profiles = [profile, ...state.profiles.filter((item) => item.id !== profile.id)];
      renderProfiles();
      $("newProfilePanel").open = false;
      resetFile();
      $("transcript").value = "";
      toast("音色已保存。现在写下一句话，试试自己的声音。");
      $("synthesisText").focus({ preventScroll: true });
    } catch (error) {
      inlineError("profileError", error.message);
    } finally {
      state.saving = false;
      updateControls();
    }
  }

  async function previewProfile() {
    const id = state.selectedProfileId;
    if (!id) return;
    if (state.urls.profile) {
      $("profileAudio").hidden = false;
      $("profileAudio").play().catch(() => {});
      return;
    }
    const version = ++state.profileLoadVersion;
    $("previewProfile").disabled = true;
    try {
      const response = await request(`/api/profiles/${encodeURIComponent(id)}/audio`);
      const blob = await response.blob();
      if (version !== state.profileLoadVersion || id !== state.selectedProfileId) return;
      $("profileAudio").src = replaceUrl("profile", blob);
      $("profileAudio").hidden = false;
      $("profileAudio").play().catch(() => {});
    } catch (error) { if (version === state.profileLoadVersion) toast(error.message, true); }
    finally { if (version === state.profileLoadVersion) $("previewProfile").disabled = false; }
  }

  async function deleteProfile() {
    const profile = state.profiles.find((item) => item.id === state.selectedProfileId);
    if (!profile || !window.confirm(`删除音色“${profile.name}”和它的参考录音？已生成的作品会保留。`)) return;
    $("deleteProfile").disabled = true;
    try {
      await requestJSON(`/api/profiles/${encodeURIComponent(profile.id)}`, { method: "DELETE" });
      state.profiles = state.profiles.filter((item) => item.id !== profile.id);
      renderProfiles();
      toast("音色已删除。");
    } catch (error) { toast(error.message, true); }
    finally { updateControls(); }
  }

  function validateSynthesis() {
    const text = $("synthesisText").value.trim();
    const seed = Number($("seed").value);
    const temperature = Number($("temperature").value);
    const chunkChars = Number($("chunkChars").value);
    const pauseMs = Number($("pauseMs").value);
    const language = $("language").value;
    if (!state.profiles.some((profile) => profile.id === state.selectedProfileId)) throw new Error("请先创建或选择一个音色。");
    if (!text) throw new Error("请写下希望合成的文字。");
    if (Array.from(text).length > (state.health?.max_text_chars || 5000)) throw new Error(`每次最多合成 ${state.health?.max_text_chars || 5000} 字，请分批提交。`);
    if (!Number.isInteger(seed) || seed < 0 || seed > 2147483647 || !$("seed").value.trim()) throw new Error("随机种子应为 0 到 2147483647 之间的整数。");
    if (!Number.isFinite(temperature) || temperature < 0.5 || temperature > 1) throw new Error("表达变化应在 0.5 到 1.0 之间。");
    if (![120, 180, 240].includes(chunkChars)) throw new Error("请选择有效的长文分段长度。");
    if (!Number.isInteger(pauseMs) || pauseMs < 0 || pauseMs > 800) throw new Error("段间停顿应为 0 到 800 毫秒之间的整数。");
    if (!["Chinese", "English", "Auto"].includes(language)) throw new Error("请选择中文、英文或自动识别。");
    return { profile_id: state.selectedProfileId, text, language, seed, temperature, chunk_chars: chunkChars, pause_ms: pauseMs };
  }

  async function createJob(event) {
    event.preventDefault();
    if (state.submitting || isBusyJob()) return;
    inlineError("generationError");
    let payload;
    try { payload = validateSynthesis(); } catch (error) { inlineError("generationError", error.message); return; }
    state.submitting = true;
    updateControls();
    try {
      const response = await requestJSON("/api/jobs", { method: "POST", json: payload });
      const job = { ...payload, ...response, created_at: response.created_at || new Date().toISOString(), progress: response.progress || 0, stage: response.stage || "任务已提交，正在准备生成" };
      state.currentJob = job;
      state.selectedJobVersion += 1;
      state.jobs.unshift(job);
      renderCurrentJob();
      renderHistory();
      schedulePoll();
      $("resultHeading").scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
    } catch (error) { inlineError("generationError", error.message); }
    finally { state.submitting = false; updateControls(); }
  }

  function clearResult() {
    state.resultLoadVersion += 1;
    state.resultLoadId = null;
    state.resultId = null;
    state.resultBlob = null;
    state.waveform = null;
    clearAudio("resultAudio", "result");
    $("resultOutput").hidden = true;
  }

  function renderCurrentJob() {
    const job = state.currentJob;
    $("resultEmpty").hidden = Boolean(job);
    $("resultStatus").hidden = !job;
    $("jobProgress").hidden = !job || !ACTIVE.has(job.status);
    $("jobFailure").hidden = true;
    if (!job) { clearResult(); updateControls(); return; }
    $("resultStatus").textContent = STATUS[job.status] || job.status;
    $("resultStatus").dataset.status = job.status;
    const profile = state.profiles.find((item) => item.id === job.profile_id);
    $("resultSubtitle").textContent = [profile?.name || "声音作品", formatDate(job.created_at)].filter(Boolean).join(" · ");
    if (job.status === "completed") {
      $("resultOutput").hidden = false;
      const duration = formatSeconds(job.duration_seconds);
      $("resultMetadata").textContent = [duration, job.seed != null ? `种子 ${job.seed}` : ""].filter(Boolean).join(" · ");
      $("downloadAudio").disabled = false;
      $("downloadMetadata").disabled = false;
      if (state.resultId !== job.id && state.resultLoadId !== job.id) loadResultAudio(job.id);
    } else {
      if (state.resultId || state.resultLoadId) clearResult();
      $("resultOutput").hidden = true;
      if (ACTIVE.has(job.status)) {
        const progress = Math.min(1, Math.max(0, Number(job.progress) || 0));
        $("progressBar").value = progress;
        $("jobPercent").textContent = `${Math.round(progress * 100)}%`;
        $("jobStage").textContent = job.stage || (job.status === "queued" ? "任务已加入队列，等待生成" : "正在生成声音");
        const started = new Date(job.started_at || job.created_at).getTime();
        const elapsed = Number.isFinite(started) ? Math.max(0, Math.floor((Date.now() - started) / 1000)) : 0;
        $("jobTiming").textContent = job.status === "queued" ? "正在等待空闲的引擎" : `已进行 ${elapsed < 60 ? `${elapsed} 秒` : `${Math.floor(elapsed / 60)} 分 ${elapsed % 60} 秒`}`;
        $("cancelJob").disabled = Boolean(job.cancel_requested);
        $("cancelJob").textContent = job.cancel_requested ? "正在取消…" : "取消生成";
      } else if (job.status === "failed" || job.status === "cancelled") {
        $("jobFailure").hidden = false;
        $("jobFailure").textContent = job.status === "cancelled" ? "本次生成已取消。调整文字或设置后，可以重新开始。" : `这次生成没有完成。\n${job.error || job.stage || "请查看服务启动窗口中的错误信息，然后重试。"}`;
      }
    }
    updateControls();
  }

  async function loadResultAudio(id) {
    const version = ++state.resultLoadVersion;
    state.resultLoadId = id;
    state.resultBlob = null;
    state.resultId = null;
    state.waveform = null;
    clearAudio("resultAudio", "result");
    $("resultAudio").setAttribute("aria-busy", "true");
    drawWaveform();
    try {
      const response = await request(`/api/jobs/${encodeURIComponent(id)}/audio`, { timeoutMs: 90000 });
      const blob = await response.blob();
      if (version !== state.resultLoadVersion || state.currentJob?.id !== id) return;
      state.resultBlob = blob;
      state.resultId = id;
      $("resultAudio").src = replaceUrl("result", blob);
      await decodeWaveform(blob, version);
    } catch (error) {
      if (version === state.resultLoadVersion) {
        toast(`音频暂时无法载入：${error.message}`, true);
        $("resultMetadata").textContent = "音频载入失败，可点击下载 WAV 重试";
      }
    } finally {
      if (version === state.resultLoadVersion) { state.resultLoadId = null; $("resultAudio").removeAttribute("aria-busy"); }
    }
  }

  async function decodeWaveform(blob, version) {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;
    let context;
    try {
      context = new AudioContext();
      const buffer = await context.decodeAudioData(await blob.arrayBuffer());
      if (version !== state.resultLoadVersion) return;
      const data = buffer.getChannelData(0);
      const count = 220;
      const peaks = new Float32Array(count);
      for (let index = 0; index < count; index += 1) {
        const start = Math.floor(index * data.length / count);
        const end = Math.floor((index + 1) * data.length / count);
        // A bounded subsample keeps very long recordings responsive.
        const stride = Math.max(1, Math.floor((end - start) / 600));
        let peak = 0;
        for (let sample = start; sample < end; sample += stride) peak = Math.max(peak, Math.abs(data[sample]));
        peaks[index] = peak;
      }
      state.waveform = peaks;
      drawWaveform();
    } catch { /* Audio remains playable even if this browser cannot decode a visual preview. */ }
    finally { if (context) context.close().catch(() => {}); }
  }

  function drawWaveform() {
    const canvas = $("waveform");
    const width = Math.max(1, canvas.clientWidth);
    const height = 66;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    const context = canvas.getContext("2d");
    if (!context) return;
    context.scale(dpr, dpr);
    context.clearRect(0, 0, width, height);
    if (!state.waveform) {
      context.strokeStyle = "#dce5ef";
      context.lineWidth = 1;
      context.beginPath(); context.moveTo(15, height / 2); context.lineTo(width - 15, height / 2); context.stroke();
      return;
    }
    const audio = $("resultAudio");
    const played = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.currentTime / audio.duration : 0;
    const count = Math.min(state.waveform.length, Math.floor((width - 30) / 4));
    const max = Math.max(0.01, ...state.waveform);
    const spacing = (width - 30) / count;
    for (let index = 0; index < count; index += 1) {
      const peak = state.waveform[Math.floor(index * state.waveform.length / count)];
      const barHeight = Math.max(2, peak / max * 43);
      context.fillStyle = index / count <= played ? "#d99268" : "#8daac4";
      context.fillRect(15 + index * spacing, (height - barHeight) / 2, Math.max(1, spacing - 2), barHeight);
    }
  }

  function renderHistory() {
    $("historySection").hidden = !state.jobs.length;
    $("historyList").replaceChildren();
    for (const job of state.jobs.slice(0, 10)) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `history-item${state.currentJob?.id === job.id ? " active" : ""}`;
      button.dataset.status = job.status;
      const icon = document.createElement("span");
      icon.className = "history-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = job.status === "completed" ? "▷" : job.status === "failed" ? "!" : job.status === "cancelled" ? "—" : "···";
      const content = document.createElement("span");
      content.style.minWidth = "0";
      const title = document.createElement("span");
      title.className = "history-title";
      title.textContent = job.text || "声音作品";
      const subtitle = document.createElement("span");
      subtitle.className = "history-subtitle";
      const profile = state.profiles.find((item) => item.id === job.profile_id);
      subtitle.textContent = [profile?.name || "声音作品", formatDate(job.created_at), job.duration_seconds ? formatSeconds(job.duration_seconds) : ""].filter(Boolean).join(" · ");
      content.append(title, subtitle);
      const status = document.createElement("span");
      status.className = "history-state";
      status.textContent = STATUS[job.status] || job.status;
      button.append(icon, content, status);
      button.addEventListener("click", () => selectJob(job.id));
      $("historyList").append(button);
    }
  }

  async function selectJob(id) {
    const version = ++state.selectedJobVersion;
    try {
      const job = await requestJSON(`/api/jobs/${encodeURIComponent(id)}`);
      if (version !== state.selectedJobVersion) return;
      state.currentJob = job;
      renderCurrentJob();
      renderHistory();
      schedulePoll();
      $("resultHeading").scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
    } catch (error) { toast(error.message, true); }
  }

  async function refreshJobs({ initial = false } = {}) {
    if (state.refreshing) return;
    state.refreshing = true;
    const selectionVersion = state.selectedJobVersion;
    try {
      const result = await requestJSON("/api/jobs");
      state.jobs = Array.isArray(result.jobs) ? result.jobs : [];
      state.jobs.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
      if (!state.currentJob && initial && state.jobs.length) {
        state.currentJob = state.jobs.find((job) => ACTIVE.has(job.status)) || state.jobs[0];
      }
      if (state.currentJob) {
        const currentId = state.currentJob.id;
        try {
          const job = await requestJSON(`/api/jobs/${encodeURIComponent(currentId)}`);
          if (selectionVersion === state.selectedJobVersion && state.currentJob?.id === currentId) state.currentJob = job;
        } catch (error) {
          if (error.status !== 404) throw error;
          if (selectionVersion === state.selectedJobVersion) state.currentJob = state.jobs[0] || null;
        }
      }
      renderHistory();
      renderCurrentJob();
    } finally {
      state.refreshing = false;
    }
  }

  function schedulePoll(delay = 1800) {
    if (state.pollTimer || (!isBusyJob() && !state.jobs.some((job) => ACTIVE.has(job.status)))) return;
    state.pollTimer = window.setTimeout(async () => {
      state.pollTimer = null;
      try {
        await refreshJobs();
        schedulePoll();
      } catch (error) {
        if (error.status === 401) return;
        if (isBusyJob()) $("jobStage").textContent = "连接暂时中断，正在重新连接。服务器上的任务可能仍在继续。";
        setConnection("正在重新连接", false);
        schedulePoll(4500);
      }
    }, delay);
  }

  async function cancelJob() {
    const job = state.currentJob;
    if (!job || !ACTIVE.has(job.status)) return;
    $("cancelJob").disabled = true;
    try {
      const updated = await requestJSON(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, { method: "POST" });
      if (updated?.id) state.jobs = state.jobs.map((item) => item.id === updated.id ? updated : item);
      if (state.currentJob?.id === job.id) {
        state.currentJob = updated?.id ? updated : { ...state.currentJob, cancel_requested: true };
        renderCurrentJob();
        renderHistory();
        if (ACTIVE.has(state.currentJob.status)) $("jobStage").textContent = "取消请求已提交；当前句段结束后会停止。模型加载期间可能需要等待。";
      }
      schedulePoll();
    } catch (error) {
      toast(error.status === 0 ? "未能确认取消结果，正在刷新任务状态；你也可以稍后重试。" : error.message, true);
      if (state.currentJob?.id === job.id) renderCurrentJob();
      schedulePoll();
    }
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  }

  async function downloadResult(metadata = false) {
    const job = state.currentJob;
    if (!job || job.status !== "completed") return;
    const button = metadata ? $("downloadMetadata") : $("downloadAudio");
    button.disabled = true;
    try {
      let blob;
      if (!metadata && state.resultId === job.id && state.resultBlob) blob = state.resultBlob;
      else {
        const response = await request(`/api/jobs/${encodeURIComponent(job.id)}/${metadata ? "metadata" : "audio"}`, { timeoutMs: 90000 });
        blob = await response.blob();
      }
      downloadBlob(blob, `VoicePQR-${String(job.id).slice(0, 10)}.${metadata ? "json" : "wav"}`);
    } catch (error) { toast(error.message, true); }
    finally { button.disabled = false; }
  }

  function prefersReducedMotion() {
    return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  }

  async function copyRecordingScript() {
    $("newProfilePanel").open = true;
    $("recordingGuide").open = true;
    const text = $("recordingScript").textContent;
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard API unavailable");
      await navigator.clipboard.writeText(text);
      toast("录音示例已复制。可以照读录制，再按实际内容填写逐字稿。");
    } catch {
      // Keep the text available when clipboard permission is disabled.
      const range = document.createRange();
      range.selectNodeContents($("recordingScript"));
      const selection = window.getSelection();
      if (selection) {
        selection.removeAllRanges();
        selection.addRange(range);
      }
      $("recordingScript").scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
      toast(selection ? "示例文案已选中，请按 Ctrl+C（Mac 为 ⌘C）复制。" : "录音示例已展开，请选中文案后复制。");
    }
  }

  async function connect() {
    const ready = await loadHealth();
    if (!ready) return false;
    await loadProfiles();
    await refreshJobs({ initial: true });
    state.authorized = true;
    state.connectedData = true;
    $("authPanel").hidden = true;
    setConnection("服务已就绪", true);
    schedulePoll();
    return true;
  }

  function bindEvents() {
    $("profileForm").addEventListener("submit", saveProfile);
    $("synthesisForm").addEventListener("submit", createJob);
    $("audioFile").addEventListener("change", (event) => { if (event.target.files[0]) setFile(event.target.files[0]); });
    $("clearFile").addEventListener("click", resetFile);
    $("recordButton").addEventListener("click", toggleRecording);
    $("profileSelect").addEventListener("change", (event) => { state.selectedProfileId = event.target.value; renderSelectedProfile(); });
    $("previewProfile").addEventListener("click", previewProfile);
    $("deleteProfile").addEventListener("click", deleteProfile);
    $("cancelJob").addEventListener("click", cancelJob);
    $("downloadAudio").addEventListener("click", () => downloadResult(false));
    $("downloadMetadata").addEventListener("click", () => downloadResult(true));
    $("profileName").addEventListener("input", updateControls);
    $("transcript").addEventListener("input", updateControls);
    $("synthesisText").addEventListener("input", updateControls);
    $("temperature").addEventListener("input", () => { $("temperatureValue").value = Number($("temperature").value).toFixed(2); });
    $("pauseMs").addEventListener("input", () => { $("pauseValue").value = `${$("pauseMs").value} ms`; });
    $("randomizeSeed").addEventListener("click", () => {
      const random = new Uint32Array(1);
      window.crypto.getRandomValues(random);
      $("seed").value = String(random[0] % 2147483648);
    });
    $("useRecordingScript").addEventListener("click", () => { $("transcript").value = $("recordingScript").textContent; updateControls(); toast("已填入示例。若录音中有不同的字词，请按实际内容修改。"); });
    $("copyRecordingScript").addEventListener("click", copyRecordingScript);
    $("copyStarterScript").addEventListener("click", copyRecordingScript);
    for (const button of document.querySelectorAll("[data-example]")) {
      button.addEventListener("click", () => {
        const example = EXAMPLES[button.dataset.example];
        if ($("synthesisText").value.trim() && !window.confirm("用示例文字替换当前输入的内容？")) return;
        $("synthesisText").value = example.text;
        $("language").value = example.language;
        updateControls();
      });
    }
    for (const eventName of ["dragenter", "dragover"]) {
      $("dropZone").addEventListener(eventName, (event) => { event.preventDefault(); if (!state.saving) $("dropZone").classList.add("dragging"); });
    }
    for (const eventName of ["dragleave", "drop"]) {
      $("dropZone").addEventListener(eventName, (event) => { event.preventDefault(); $("dropZone").classList.remove("dragging"); });
    }
    $("dropZone").addEventListener("drop", (event) => {
      if (state.saving || state.microphonePending || state.recordingFinalizing || state.recorder?.state === "recording") return;
      const file = event.dataTransfer?.files[0];
      if (file) setFile(file);
    });
    // Do not let dropping a file outside the input navigate away from the running workbench.
    window.addEventListener("dragover", (event) => { if (event.dataTransfer?.types.includes("Files")) event.preventDefault(); });
    window.addEventListener("drop", (event) => { if (event.dataTransfer?.types.includes("Files")) event.preventDefault(); });
    $("authForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      state.token = $("apiToken").value.trim();
      state.authorized = false;
      writeSession("voicepqr-token", state.token);
      $("authButton").disabled = true;
      try { if (await connect()) { $("apiToken").value = ""; toast("已连接声音工作室。"); } }
      catch (error) { toast(error.message, true); }
      finally { $("authButton").disabled = false; }
    });
    $("refreshHistory").addEventListener("click", async () => {
      $("refreshHistory").disabled = true;
      try { await refreshJobs({ initial: true }); schedulePoll(); }
      catch (error) { toast(error.message, true); }
      finally { $("refreshHistory").disabled = false; }
    });
    $("resultAudio").addEventListener("timeupdate", drawWaveform);
    window.addEventListener("resize", drawWaveform);
    window.addEventListener("pagehide", () => {
      if (state.recorder?.state === "recording") { state.recordingError = true; stopRecording(); }
      releaseMicrophone();
      for (const kind of Object.keys(state.urls)) replaceUrl(kind, null);
      window.clearTimeout(state.pollTimer);
      window.clearInterval(state.healthTimer);
    });
    const fileButton = document.querySelector(".file-button");
    fileButton.tabIndex = 0;
    fileButton.setAttribute("role", "button");
    fileButton.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("audioFile").click(); } });
  }

  async function initialize() {
    bindEvents();
    updateControls();
    try { await connect(); }
    catch (error) { setConnection(error.status === 401 ? "需要访问令牌" : "服务未连接", false); toast(error.message, true); }
    state.healthTimer = window.setInterval(async () => {
      try { state.connectedData ? await loadHealth() : await connect(); }
      catch { state.connectedData = false; setConnection("服务未连接", false); }
    }, 30000);
  }

  initialize();
})();
