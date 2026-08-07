import { getEnvironmentLabel } from "../config.js";
import { tracesToText } from "../final/traces.js";
import { copyText, createElement, formatClock, one, setHidden, setText } from "../ui/final-dom.js";
import { showToast } from "../ui/toast.js";

const STATUS_TONES = ["success", "primary", "warning", "danger", "neutral"];

function renderStatusPill(element, label, tone = "neutral") {
  if (!element) return;
  const dot = element.querySelector("i") || document.createElement("i");
  element.textContent = "";
  element.append(dot, document.createTextNode(label));
  element.classList.remove(...STATUS_TONES);
  element.classList.add(tone);
}

function traceIcon(trace) {
  if (trace.tone === "success") return "check_circle";
  if (trace.tone === "danger") return "error";
  if (trace.tone === "warning") return "warning";
  if (trace.stage === "verification") return "verified_user";
  if (trace.stage === "qod") return "network_check";
  if (trace.stage === "recording") return "video_file";
  if (trace.stage === "archive") return "folder_zip";
  if (trace.stage === "upload") return "cloud_upload";
  if (trace.stage === "inference") return "neurology";
  return "info";
}

function renderTraceList(traces) {
  const list = one("#traceList");
  if (!list) return;
  list.replaceChildren();
  setHidden("#traceEmptyState", traces.length > 0);
  setText("[data-trace-count-pill]", `${traces.length} kayıt`);

  traces.forEach((trace) => {
    const entry = createElement("li", { className: `trace-entry ${trace.tone}` });
    const marker = createElement("span", { className: "trace-entry-marker" });
    marker.append(createElement("span", { className: "material-symbols-outlined", text: traceIcon(trace) }));

    const main = createElement("div", { className: "trace-entry-main" });
    const heading = createElement("div", { className: "trace-entry-heading" });
    heading.append(
      createElement("strong", { text: trace.event }),
      createElement("time", { text: formatClock(trace.createdAt), attributes: { datetime: trace.createdAt } })
    );
    main.append(heading);
    if (trace.message) main.append(createElement("p", { text: trace.message }));

    const metadata = [
      trace.httpStatus ? `HTTP ${trace.httpStatus}` : "",
      trace.endpoint,
      trace.referenceId ? `ref=${trace.referenceId}` : ""
    ].filter(Boolean);
    if (metadata.length) {
      const meta = createElement("div", { className: "trace-entry-meta" });
      metadata.forEach((item) => meta.append(createElement("span", { text: item })));
      main.append(meta);
    }

    entry.append(marker, main);
    list.append(entry);
  });
}

function updateReadinessItem(name, status) {
  const item = one(`[data-readiness="${name}"]`);
  if (!item) return;
  const icon = item.querySelector(".readiness-check");
  item.classList.toggle("is-complete", status === "complete");
  item.classList.toggle("is-warning", status === "warning");
  setText(icon, status === "complete" ? "check_circle" : status === "warning" ? "warning" : "radio_button_unchecked");
}

function renderState(state) {
  setText("[data-trace-flow-id]", state.flowId || "—");
  setText("[data-trace-correlation-id]", state.correlationId || "—");
  setText("[data-trace-qod-id]", state.qod.sessionId || "—");
  setText("[data-trace-job-id]", state.inference.jobId || "—");

  const readiness = {
    verification: state.verification.status === "verified" ? "complete" : "pending",
    qod: state.qod.status === "active" ? "complete" : state.qod.status === "failed" ? "warning" : "pending",
    recording: state.recording.status === "ready" ? "complete" : "pending",
    archive: state.archive.status === "ready" ? "complete" : state.archive.status === "failed" ? "warning" : "pending",
    upload: state.upload.status === "ready" ? "complete" : "pending",
    result: state.inference.status === "completed" && state.result ? "complete" : "pending"
  };
  Object.entries(readiness).forEach(([name, status]) => updateReadinessItem(name, status));
  const count = Object.values(readiness).filter((status) => status === "complete").length;
  setText("[data-readiness-count]", `${count} / 6`);

  const hasFailure = [state.qod.status, state.recording.status, state.archive.status, state.upload.status, state.inference.status].includes("failed");
  if (readiness.result === "complete") renderStatusPill(one("[data-overall-trace-status]"), "Tamamlandı", "success");
  else if (hasFailure) renderStatusPill(one("[data-overall-trace-status]"), "Kontrol gerekli", "warning");
  else if (readiness.verification === "complete") renderStatusPill(one("[data-overall-trace-status]"), "Akış açık", "primary");
  else renderStatusPill(one("[data-overall-trace-status]"), "Hazır", "neutral");
}

function configValues(controller) {
  setText("[data-config-mode]", getEnvironmentLabel(controller.config));
  setText("[data-config-api-base]", controller.config.apiBase);
  setText(
    "[data-config-network]",
    controller.config.requireCellular
      ? controller.config.blockWifiDuringVerification
        ? "SIM / hücresel zorunlu · NV'de Wi-Fi kapalı"
        : "SIM / hücresel zorunlu"
      : "Sistem varsayılanı"
  );
  setText("[data-config-docker-image]", controller.config.dockerImageName || "Teslim öncesi girilecek");
  const digest = controller.config.dockerImageSha256;
  setText("[data-config-docker-sha]", digest ? `${digest.slice(0, 12)}…${digest.slice(-8)}` : "—");
}

export function initSettingsPage(controller) {
  let currentTraces = controller.getTraces();
  renderState(controller.getState());
  renderTraceList(currentTraces);
  configValues(controller);

  const copyValues = () => ({
    flow: controller.getState().flowId,
    correlation: controller.getState().correlationId,
    qod: controller.getState().qod.sessionId,
    job: controller.getState().inference.jobId
  });

  document.querySelectorAll("[data-copy-value]").forEach((button) => {
    button.addEventListener("click", async () => {
      const value = copyValues()[button.dataset.copyValue];
      if (!value) return showToast("Kopyalanacak kimlik yok", "İlgili demo adımı henüz tamamlanmadı.");
      await copyText(value);
      showToast("Kimlik kopyalandı", value);
    });
  });

  one("#copyTracesButton")?.addEventListener("click", async () => {
    if (!currentTraces.length) return showToast("İz kaydı yok", "Önce canlı akışı başlatın.");
    await copyText(tracesToText(currentTraces));
    showToast("İzler kopyalandı", `${currentTraces.length} bağlantı kaydı panoya alındı.`);
  });

  const dialog = one("#resetDialog");
  const openDialog = () => {
    setHidden(dialog, false);
    one("#cancelResetButton")?.focus();
  };
  const closeDialog = () => {
    setHidden(dialog, true);
    one("#resetDemoButton")?.focus();
  };

  one("#resetDemoButton")?.addEventListener("click", openDialog);
  one("#cancelResetButton")?.addEventListener("click", closeDialog);
  dialog?.addEventListener("click", (event) => {
    if (event.target === dialog) closeDialog();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dialog?.hidden) closeDialog();
  });
  one("#confirmResetButton")?.addEventListener("click", async () => {
    await controller.reset();
    window.location.replace("home.html");
  });

  const unsubscribeState = controller.subscribe(renderState, { immediate: false });
  const unsubscribeTraces = controller.subscribeTraces((traces) => {
    currentTraces = traces;
    renderTraceList(traces);
  });
  window.addEventListener("pagehide", () => {
    unsubscribeState();
    unsubscribeTraces();
  }, { once: true });
}
