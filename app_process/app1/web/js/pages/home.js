import { getEnvironmentLabel } from "../config.js";
import { getCapabilities, getFlowSteps } from "../final/state-machine.js";
import { validateMsisdn } from "../final/validation.js";
import {
  all,
  formatBytes,
  formatClock,
  one,
  setDisabled,
  setHidden,
  setProgress,
  setText,
  setTone
} from "../ui/final-dom.js";
import { showToast } from "../ui/toast.js";

const FLOW_STEP_NAMES = ["verification", "qod", "recording", "upload", "inference", "result"];
const STATUS_TONES = ["success", "primary", "warning", "danger", "neutral"];

function renderStatusPill(element, label, tone = "neutral") {
  if (!element) return;
  const dot = element.querySelector("i") || document.createElement("i");
  element.textContent = "";
  element.append(dot, document.createTextNode(label));
  element.classList.remove(...STATUS_TONES);
  element.classList.add(tone);
}

function resetAuthSteps() {
  all("[data-auth-step]").forEach((step) => {
    step.classList.remove("active", "done", "is-failed");
    setText(step.querySelector(".auth-step-status"), "Bekliyor");
  });
}

function markAuthStep(name, status) {
  const step = one(`[data-auth-step="${name}"]`);
  if (!step) return;
  step.classList.toggle("active", status === "active");
  step.classList.toggle("done", status === "done");
  step.classList.toggle("is-failed", status === "failed");
  setText(step.querySelector(".auth-step-status"), {
    active: "İşleniyor",
    done: "Tamamlandı",
    failed: "Başarısız",
    waiting: "Bekliyor"
  }[status] || "Bekliyor");
}

function renderAuth(state, traces, { dismissImmediately = false } = {}) {
  const overlay = one("#authOverlay");
  if (!overlay) return;
  const status = state.verification.status;
  const verified = status === "verified" && state.verification.verified;
  const form = one("#verificationForm");
  const button = one("#verifyNumberButton");
  const progressPanel = one("#authProgressPanel");
  const errorPanel = one("#authError");
  const progressBar = one("#authProgressBar");

  if (verified) {
    setHidden(progressPanel, false);
    setHidden(errorPanel, true);
    resetAuthSteps();
    markAuthStep("network", "done");
    markAuthStep("verification", "done");
    markAuthStep("session", "done");
    if (progressBar) progressBar.style.width = "100%";
    if (dismissImmediately) {
      overlay.classList.add("hidden");
      overlay.dataset.dismissScheduled = "true";
    } else if (!overlay.dataset.dismissScheduled) {
      overlay.dataset.dismissScheduled = "true";
      window.setTimeout(() => overlay.classList.add("hidden"), 420);
    }
    return;
  }

  overlay.classList.remove("hidden");
  delete overlay.dataset.dismissScheduled;
  setDisabled(button, status === "pending");
  if (form) form.setAttribute("aria-busy", String(status === "pending"));
  setText("[data-auth-button-label]", status === "pending" ? "Güvenli yönlendirme hazırlanıyor" : "Numaramı doğrula");

  resetAuthSteps();
  if (status === "pending") {
    setHidden(progressPanel, false);
    setHidden(errorPanel, true);
    markAuthStep("network", "active");
    if (progressBar) progressBar.style.width = "34%";
  } else if (status === "failed") {
    setHidden(progressPanel, false);
    setHidden(errorPanel, false);
    markAuthStep("network", "done");
    markAuthStep("verification", "failed");
    if (progressBar) progressBar.style.width = "64%";
    setText("[data-auth-error-copy]", state.verification.error || "Numara doğrulanamadı.");
    const authTraces = traces.filter((trace) => trace.stage === "verification").slice(0, 4);
    setText("#authConnectionLog", authTraces.length
      ? authTraces.map((trace) => `${formatClock(trace.createdAt)} · ${trace.event}\n${trace.message}`).join("\n\n")
      : "Henüz kayıt yok.");
  } else {
    setHidden(progressPanel, true);
    setHidden(errorPanel, true);
    if (progressBar) progressBar.style.width = "0%";
  }
}

function renderFlowStepper(state) {
  const steps = getFlowSteps(state);
  let completeCount = 0;
  let activeIndex = -1;
  FLOW_STEP_NAMES.forEach((name) => {
    const element = one(`[data-flow-step="${name}"]`);
    if (!element) return;
    element.classList.remove("is-complete", "is-active", "is-skipped", "is-failed", "is-locked");
    element.classList.add(`is-${steps[name]}`);
    if (["complete", "skipped"].includes(steps[name])) completeCount += 1;
    if (activeIndex === -1 && ["active", "failed"].includes(steps[name])) activeIndex = FLOW_STEP_NAMES.indexOf(name);
  });
  const position = completeCount === FLOW_STEP_NAMES.length
    ? FLOW_STEP_NAMES.length
    : Math.max(1, activeIndex + 1, completeCount + 1);
  setText("[data-flow-summary]", `Adım ${position} / 6`);
}

function renderHomeHeader(state) {
  let title = "Yol güvenliği analizi";
  let subtitle = "Başlamaya hazır";
  let stage = "ready";

  if (state.verification.status === "verified" && ["idle", "pending", "failed"].includes(state.qod.status)) {
    stage = state.qod.status === "pending" ? "working" : state.qod.status === "failed" ? "warning" : "success";
    title = state.qod.status === "pending"
      ? "Ağ kalitesi ölçülüyor"
      : state.qod.status === "failed"
        ? "Güvenli mod hazır"
        : "Bağlantın doğrulandı";
    subtitle = state.qod.status === "pending"
      ? "02 · Bağlantı profili hazırlanıyor"
      : state.qod.status === "failed"
        ? "02 · Düşük kalite için onayın bekleniyor"
        : "02 · Sıradaki adım ağ kalitesi";
  }
  if (["idle", "recording", "failed"].includes(state.recording.status)) {
    stage = state.recording.status === "failed" ? "danger" : "working";
    title = state.recording.status === "recording"
      ? state.recording.phase === "TRANSCODING" ? "Video hazırlanıyor" : "Yolculuk kaydediliyor"
      : state.recording.status === "failed" ? "Kayıt tamamlanamadı" : "Kayda hazırsın";
    subtitle = state.recording.status === "recording"
      ? state.recording.phase === "TRANSCODING" ? "03 · MP4 oluşturuluyor" : "03 · Canlı kayıt devam ediyor"
      : state.recording.status === "failed" ? "03 · Kaydı yeniden başlat" : "03 · Cihazda güvenli kayıt";
  }
  if (state.recording.status === "ready" && state.archive.status !== "ready") {
    stage = state.archive.status === "failed" ? "danger" : "success";
    title = state.archive.status === "preparing" ? "Arşiv hazırlanıyor" : "Kayıt tamamlandı";
    subtitle = state.archive.status === "preparing"
      ? "04 · Video güvenle paketleniyor"
      : state.archive.status === "failed" ? "04 · Arşivlemeyi yeniden dene" : "04 · Paylaşıma hazır";
  }
  if (["uploading", "ready", "failed"].includes(state.upload.status) || state.archive.status === "ready") {
    stage = state.upload.status === "failed" ? "danger" : state.upload.status === "uploading" ? "working" : "success";
    title = state.upload.status === "uploading"
      ? "Video aktarılıyor"
      : state.upload.status === "failed" ? "Aktarım tamamlanamadı" : "Analize göndermeye hazır";
    subtitle = state.upload.status === "uploading"
      ? `04 · Güvenli aktarım %${Math.round(state.upload.progress || 0)}`
      : state.upload.status === "failed" ? "04 · Aktarımı yeniden dene" : "04 · Güvenli aktarım";
  }
  if (state.inference.status === "processing") {
    stage = "working";
    title = "Görüntüler inceleniyor";
    subtitle = `05 · Analiz %${Math.round(state.inference.progress || 0)}`;
  }
  if (state.inference.status === "failed") {
    stage = "danger";
    title = "Analiz tamamlanamadı";
    subtitle = "05 · Sonucu yeniden sorgula";
  }
  if (state.inference.status === "completed" && state.result) {
    const detectionCount = state.result.tespitler?.length ?? state.result.detections?.length;
    stage = "success";
    title = "Analiz tamamlandı";
    subtitle = detectionCount == null ? "06 · Sonuçlar hazır" : `06 · ${detectionCount} bulgu hazır`;
  }

  const header = one(".final-topbar");
  const titleElement = one("[data-home-title]");
  const subtitleElement = one("[data-home-subtitle]");
  header?.setAttribute("data-stage", stage);
  [
    [titleElement, title],
    [subtitleElement, subtitle]
  ].forEach(([element, value]) => {
    if (!element || element.textContent === value) return;
    element.textContent = value;
    element.classList.remove("is-changing");
    void element.offsetWidth;
    element.classList.add("is-changing");
  });
}

function renderSession(state) {
  setText("[data-session-phone]", state.verification.maskedMsisdn || state.verification.msisdn || "—");
  setText("[data-flow-id]", state.flowId || "—");
  setText("[data-correlation-id]", state.correlationId || "—");
}

function renderQod(state, capabilities) {
  const status = state.qod.status;
  const pill = one("[data-qod-status]");
  const copy = one("[data-qod-copy]");
  const button = one("#startQodButton");
  const labels = {
    locked: ["Kilitli", "neutral"],
    idle: ["Hazır", "primary"],
    pending: ["İsteniyor", "primary"],
    active: ["Aktif", "success"],
    failed: ["Başarısız", "warning"]
  };
  renderStatusPill(pill, ...(labels[status] || labels.locked));
  setText("[data-qod-duration]", `${state.qod.duration || 300} sn`);
  setText("[data-qod-session-id]", state.qod.sessionId || "—");
  setText("[data-qod-qos-status]", state.qod.qosStatus || "—");
  setHidden("[data-qod-result]", !state.qod.sessionId);
  setDisabled(button, !capabilities.canStartQod);
  setHidden("#continueWithoutQodButton", state.qod.status !== "failed" || state.qod.fallbackAccepted);
  setDisabled("#continueWithoutQodButton", !capabilities.canAcceptQodFallback);
  setText("[data-qod-button-label]", {
    locked: "Önce numaranı doğrula",
    idle: "QoD oturumunu başlat",
    pending: "QoD oturumu oluşturuluyor",
    active: "QoD oturumu aktif",
    failed: "QoD'yi yeniden dene"
  }[status] || "QoD oturumunu başlat");

  if (copy) {
    copy.textContent = status === "active"
      ? state.hls.status === "ready"
        ? `201 Created alındı. ${state.hls.width}x${state.hls.height} HLS hazır.`
        : "201 Created alındı. Tam 1920x1080 HLS varyantı hazırlanıyor."
      : status === "failed"
        ? state.qod.fallbackAccepted
          ? "QoD olmadan 426x240 HLS varyantı hazırlanıyor."
          : `${state.qod.error || "QoD oluşturulamadı."} 240p devam için ayrıca onay ver.`
        : "QoD oturumu kullanıcı aksiyonu ile başlatılır. Başarısız olursa düşük kalite için ayrıca onay gerekir.";
  }
  setText("[data-abr-recommendation]", state.hls.status === "ready"
    ? `${state.hls.width}x${state.hls.height}`
    : status === "active" ? "1080p hazırlanıyor" : status === "failed" ? "240p onayı" : "QoD bekleniyor");
}

function recordingPhaseLabel(phase) {
  if (phase === "TRANSCODING") return "MP4'e dönüştürülüyor";
  if (phase === "READY") return "MP4 hazır";
  return "HLS segmentleri kaydediliyor";
}

function renderRecording(state, capabilities, config) {
  const status = state.recording.status;
  const labels = {
    locked: ["Kilitli", "neutral"],
    idle: ["Hazır", "primary"],
    recording: ["Kaydediliyor", "primary"],
    ready: ["MP4 hazır", "success"],
    failed: ["Başarısız", "danger"]
  };
  renderStatusPill(one("[data-recording-status]"), ...(labels[status] || labels.locked));
  setDisabled("#startRecordingButton", !capabilities.canStartRecording);
  setDisabled("#qualitySelect", true);
  setText("[data-recording-button-label]", {
    locked: "Önce QoD adımını tamamla",
    idle: "113,92 saniyelik bölümü kaydet",
    recording: recordingPhaseLabel(state.recording.phase),
    ready: "Kayıt ve MP4 tamamlandı",
    failed: "Kaydı yeniden dene"
  }[status] || "113,92 saniyelik bölümü kaydet");

  const qualitySelect = one("#qualitySelect");
  if (qualitySelect && state.hls.status === "ready") qualitySelect.value = state.hls.quality;
  else if (qualitySelect) qualitySelect.value = "auto";

  const progressVisible = status === "recording";
  setHidden("[data-recording-progress]", !progressVisible);
  setProgress(one("[data-recording-progress-bar]"), one("[data-recording-percent]"), state.recording.progress);
  setText("[data-recording-phase]", recordingPhaseLabel(state.recording.phase));
  setText("[data-recording-progress-copy]", state.recording.phase === "TRANSCODING"
    ? "Kaydedilen yayın video.mp4 biçimine aktarılıyor."
    : "HLS segmentleri sıra ve süre bütünlüğü korunarak alınıyor.");

  setHidden("[data-recording-file]", status !== "ready");
  const seconds = Number(state.recording.durationSeconds || 0);
  const duration = seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}` : "—";
  const integrity = state.recording.sha256 ? `SHA-256 ${state.recording.sha256.slice(0, 12)}…${state.recording.sha256.slice(-8)}` : "SHA-256 bekleniyor";
  setText("[data-recording-file-meta]", `${formatBytes(state.recording.fileSizeBytes)} · ${duration} · ${state.recording.segmentCount || "—"} segment`);
  setText("[data-recording-sha]", integrity);
  const effectiveDuration = config.recordingDurationSeconds;
  setText("[data-recording-duration]", `${Math.floor(effectiveDuration / 60)}:${String(Math.round(effectiveDuration % 60)).padStart(2, "0")}`);
  setText("[data-recording-deadline]", `${Math.floor(config.recordingDeadlineSeconds / 60)}:${String(config.recordingDeadlineSeconds % 60).padStart(2, "0")}`);
  setText("[data-playback-quality]", state.hls.status === "ready"
    ? `${state.hls.width}×${state.hls.height}`
    : state.hls.status === "resolving" ? "HLS hazırlanıyor" : "Kilitli");
}

function renderArchive(state, capabilities) {
  const status = state.archive.status;
  const button = one("#shareRecordingButton");
  setDisabled(button, !(capabilities.canPrepareArchive || capabilities.canShareArchive));
  setText("[data-archive-button-label]", {
    locked: "Önce mobil kaydı tamamla",
    idle: "ZIP oluştur ve Lifebox’a paylaş",
    preparing: "video.zip hazırlanıyor",
    ready: "Lifebox paylaşımını yeniden aç",
    failed: "ZIP hazırlamayı yeniden dene"
  }[status] || "ZIP oluştur ve Lifebox’a paylaş");
  setHidden("[data-archive-file]", status !== "ready");
  setText("[data-archive-file-meta]", status === "ready"
    ? `${formatBytes(state.archive.fileSizeBytes)} · MP4 yeniden kodlanmadı`
    : "MP4 yeniden kodlanmadan arşivlenir");
}

function renderUpload(state, capabilities) {
  const status = state.upload.status;
  const labels = {
    locked: ["Kilitli", "neutral"],
    idle: ["Hazır", "primary"],
    uploading: ["Yükleniyor", "primary"],
    ready: ["Kabul edildi", "success"],
    failed: ["Başarısız", "danger"]
  };
  renderStatusPill(one("[data-upload-status]"), ...(labels[status] || labels.locked));
  setDisabled("#uploadButton", !capabilities.canUpload);
  setText("[data-upload-button-label]", {
    locked: "Önce MP4 kaydını tamamla",
    idle: "MP4'ü backend'e yükle",
    uploading: "video.mp4 yükleniyor",
    ready: "Aynı MP4'ü idempotent olarak yeniden gönder",
    failed: "Yüklemeyi yeniden dene"
  }[status] || "MP4'ü backend'e yükle");
  setHidden("[data-upload-progress]", status !== "uploading");
  setProgress(one("[data-upload-progress-bar]"), one("[data-upload-percent]"), state.upload.progress);
  setHidden("[data-upload-result]", !state.upload.uploadId);
  setText("[data-upload-id]", state.upload.uploadId || "—");
  setText("[data-inference-job-id]", state.inference.jobId || "—");
}

function renderInference(state, capabilities) {
  const status = state.inference.status;
  const card = one(".inference-card");
  card?.classList.toggle("is-processing", status === "processing");
  card?.classList.toggle("is-complete", status === "completed");
  const labels = {
    locked: ["Bekliyor", "neutral"],
    idle: ["Hazır", "primary"],
    processing: ["PROCESSING", "primary"],
    completed: ["DONE", "success"],
    failed: ["FAILED", "danger"]
  };
  renderStatusPill(one("[data-inference-status]"), ...(labels[status] || labels.locked));
  setText("[data-inference-title]", {
    locked: "Video bekleniyor",
    idle: "Inference başlatılabilir",
    processing: "AI videoyu işliyor",
    completed: "results.json hazır",
    failed: "Inference tamamlanamadı"
  }[status] || "Video bekleniyor");
  setText("[data-inference-copy]", status === "completed"
    ? "Standart final şeması doğrulandı. AI Sonucu sekmesini açabilirsin."
    : status === "failed"
      ? state.inference.error || "İzler ekranından hata kaydını kontrol edin."
      : "Yükleme kabul edildiğinde AI işi otomatik başlar.");
  setHidden("[data-inference-progress]", status !== "processing");
  setProgress(one("[data-inference-progress-bar]"), one("[data-inference-percent]"), state.inference.progress);
  setDisabled("[data-result-link]", !capabilities.hasResult);
}

function renderTraceSummary(traces) {
  const latest = traces[0];
  const container = one("[data-trace-summary]");
  if (!container) return;
  const dot = container.querySelector(".trace-dot");
  const title = container.querySelector("strong");
  const copy = container.querySelector("small");
  const time = container.querySelector("time");
  setTone(dot, latest?.tone || "neutral");
  setText(title, latest?.event || "Akış hazır");
  setText(copy, latest?.message || "İlk servis çağrısı bekleniyor.");
  setText(time, formatClock(latest?.createdAt));
}

function renderEnvironment(controller) {
  const label = getEnvironmentLabel(controller.config);
  setText("[data-environment-label]", label);
  const pill = one("[data-environment-pill]");
  if (pill) {
    pill.classList.toggle("primary", !controller.config.useMock);
    pill.classList.toggle("neutral", controller.config.useMock);
  }
}

function setupVideo(controller) {
  const video = one("#finalVideo");
  if (!video) return;
  video.addEventListener("error", () => {
    if (controller.config.mode === "mock" && video.src !== new URL(controller.config.streamFallback, window.location.href).toString()) {
      video.src = controller.config.streamFallback;
      video.load();
    }
    setText("[data-video-source-note]", "Seçilen HLS varyantı oynatılamadı; kayıt başlatılmadı.");
  });
}

function renderPlayback(state, controller) {
  const video = one("#finalVideo");
  if (!video) return;
  if (state.hls.status !== "ready" || !state.hls.url) {
    if (video.dataset.activeSource) {
      video.pause();
      video.removeAttribute("src");
      video.load();
      delete video.dataset.activeSource;
    }
    setText("[data-video-source-note]", state.hls.status === "resolving"
      ? "HLS çözünürlüğü doğrulanıyor"
      : "QoD tamamlanınca seçilen HLS varyantı açılır");
    return;
  }
  if (video.dataset.activeSource !== state.hls.url) {
    video.src = state.hls.url;
    video.dataset.activeSource = state.hls.url;
    video.load();
  }
  setText("[data-video-source-note]", `${state.hls.width}x${state.hls.height} · ${state.hls.segmentCount} segment · kayıtla aynı URL`);
}

function bindAuth(controller) {
  const form = one("#verificationForm");
  const input = one("#msisdnInput");
  const inlineError = one("#authInlineError");

  async function submit() {
    const validation = validateMsisdn(input?.value);
    setHidden(inlineError, validation.valid);
    setText(inlineError, validation.message);
    if (!validation.valid) {
      input?.focus();
      return;
    }
    if (input) input.value = validation.value;
    await controller.verifyNumber(validation.value);
    if (controller.getState().verification.status === "failed") showToast("Doğrulama başarısız", controller.getState().verification.error);
  }

  form?.addEventListener("submit", (event) => {
    event.preventDefault();
    submit();
  });
  one("#retryAuth")?.addEventListener("click", submit);
  input?.addEventListener("input", () => setHidden(inlineError, true));
}

function bindOperations(controller) {
  one("#startQodButton")?.addEventListener("click", async () => {
    await controller.startQod();
    const qod = controller.getState().qod;
    showToast(qod.status === "active" ? "QoD ve HLS hazır" : "QoD kullanılamadı", qod.status === "active" ? `${qod.qosStatus} · ${qod.sessionId}` : "240p devam için ayrıca onay ver.");
  });

  one("#continueWithoutQodButton")?.addEventListener("click", async () => {
    await controller.continueWithoutQod();
    const state = controller.getState();
    showToast(
      state.hls.status === "ready" ? "240p akış hazır" : "240p akış hazırlanamadı",
      state.hls.status === "ready" ? "QoD olmadan düşük kaliteyle devam edebilirsin." : state.hls.error
    );
  });

  one("#startRecordingButton")?.addEventListener("click", async () => {
    await controller.startRecording();
    const recording = controller.getState().recording;
    showToast(recording.status === "ready" ? "video.mp4 hazır" : "Kayıt tamamlanamadı", recording.status === "ready" ? "113,92 saniyelik yayın bölümü 300 saniyelik QoD penceresi içinde MP4'e dönüştürüldü." : recording.error);
  });

  one("#shareRecordingButton")?.addEventListener("click", async () => {
    await controller.prepareAndShareArchive();
    const archive = controller.getState().archive;
    showToast(
      archive.status === "ready" ? "Lifebox paylaşımı hazır" : "Arşiv hazırlanamadı",
      archive.status === "ready" ? "video.zip kalite kaybı olmadan paylaşım menüsüne aktarıldı." : archive.error
    );
  });

  one("#uploadButton")?.addEventListener("click", async () => {
    await controller.uploadAndStartInference();
    const state = controller.getState();
    if (state.inference.status === "completed") {
      showToast("AI sonucu hazır", "results.json final şemasıyla doğrulandı.");
    } else if (state.upload.status === "failed" || state.inference.status === "failed") {
      showToast("İşlem tamamlanamadı", state.upload.error || state.inference.error);
    }
  });
}

export function initHomePage(controller) {
  renderEnvironment(controller);
  setupVideo(controller);
  bindAuth(controller);
  bindOperations(controller);
  let isInitialRender = true;

  const render = (state) => {
    const capabilities = getCapabilities(state);
    const traces = controller.getTraces();
    renderAuth(state, traces, { dismissImmediately: isInitialRender });
    renderHomeHeader(state);
    renderFlowStepper(state);
    renderSession(state);
    renderQod(state, capabilities);
    renderPlayback(state, controller);
    renderRecording(state, capabilities, controller.config);
    renderArchive(state, capabilities);
    renderUpload(state, capabilities);
    renderInference(state, capabilities);
    renderTraceSummary(traces);
    isInitialRender = false;
  };

  const unsubscribeState = controller.subscribe(render);
  const unsubscribeTraces = controller.subscribeTraces((traces) => renderTraceSummary(traces));
  window.addEventListener("pagehide", () => {
    unsubscribeState();
    unsubscribeTraces();
  }, { once: true });
}
