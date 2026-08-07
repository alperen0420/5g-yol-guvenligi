import { formatLabel, formatSeconds, normalizeFinalResult, resultToJson } from "../final/result-model.js";
import {
  copyText,
  createElement,
  downloadText,
  one,
  setHidden,
  setProgress,
  setText
} from "../ui/final-dom.js";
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

function renderDetectionList(result, filter) {
  const timeline = one("#detectionTimeline");
  if (!timeline) return;
  const detections = filter === "all"
    ? result.detections
    : result.detections.filter((detection) => detection.category === filter);
  timeline.replaceChildren();

  detections.forEach((detection) => {
    const row = createElement("li", { className: `detection-row ${detection.categoryTone}` });
    row.dataset.detectionId = detection.id;

    const time = createElement("time", { className: "detection-time", text: detection.formattedTime });
    time.dateTime = `PT${detection.seconds}S`;

    const copy = createElement("div", { className: "detection-copy" });
    copy.append(
      createElement("strong", { text: detection.displayLabel }),
      createElement("small", { text: `${detection.category} · ${detection.label}` })
    );

    const confidence = createElement("span", { className: "confidence-pill", text: detection.confidenceLabel });
    row.append(time, copy, confidence);
    timeline.append(row);
  });
  setText("[data-visible-detection-count]", `${detections.length} kayıt`);
}

function renderCompletedResult(rawResult, filter) {
  let result;
  try {
    result = normalizeFinalResult(rawResult);
  } catch (error) {
    return { error };
  }

  setText("[data-total-detections]", result.counts.total);
  setText("[data-driver-count]", result.counts.sofor_eylemi);
  setText("[data-passenger-count]", result.counts.yolcular);
  setText("[data-object-count]", result.counts.nesneler);
  setText("[data-unique-label-count]", `${result.uniqueLabelCount} farklı etiket`);
  setText("[data-result-time-range]", `${formatSeconds(result.timeRange.start)}–${formatSeconds(result.timeRange.end)}`);
  setText("[data-vehicle-confidence]", `${result.vehicle.confidenceLabel} güven`);
  setText("[data-vehicle-plate]", result.vehicle.plate);
  setText("[data-vehicle-type]", formatLabel(result.vehicle.type));
  setText("[data-vehicle-color]", formatLabel(result.vehicle.color));
  setText("[data-result-video-id]", result.videoId);
  setText("#rawJsonOutput", resultToJson(result));
  renderDetectionList(result, filter);
  return { result };
}

function stateView(state) {
  if (state.inference.status === "processing") return "processing";
  if (state.inference.status === "failed") return "error";
  if (state.inference.status === "completed" && state.result) return "completed";
  return "empty";
}

function showView(view) {
  setHidden("#resultEmptyState", view !== "empty");
  setHidden("#resultProcessingState", view !== "processing");
  setHidden("#resultErrorState", view !== "error");
  setHidden("#resultContent", view !== "completed");
}

export function initHistoryPage(controller) {
  let currentFilter = "all";
  let normalizedResult = null;

  const render = (state) => {
    let view = stateView(state);
    setText("[data-result-job-id]", state.inference.jobId || "—");
    setText("[data-result-processing-copy]", state.inference.jobId
      ? `AI işi ${state.inference.jobId} video.mp4 dosyasını işliyor.`
      : "Backend, video.mp4 dosyasını final Docker imajına aktardı.");
    setText("[data-result-error-copy]", state.inference.error || "Backend veya AI işi hata verdi.");
    setProgress(one("[data-result-progress-bar]"), one("[data-result-progress]"), state.inference.progress);

    if (view === "completed") {
      const rendered = renderCompletedResult(state.result, currentFilter);
      if (rendered.error) {
        view = "error";
        setText("[data-result-error-copy]", rendered.error.errors?.join(" ") || rendered.error.message);
      } else {
        normalizedResult = rendered.result;
      }
    }
    showView(view);

    const labels = {
      empty: ["Bekliyor", "neutral"],
      processing: ["PROCESSING", "primary"],
      error: ["FAILED", "danger"],
      completed: ["DONE", "success"]
    };
    renderStatusPill(one("[data-result-header-status]"), ...(labels[view] || labels.empty));
  };

  document.querySelectorAll("[data-result-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      currentFilter = button.dataset.resultFilter;
      document.querySelectorAll("[data-result-filter]").forEach((candidate) => candidate.classList.toggle("active", candidate === button));
      if (normalizedResult) renderDetectionList(normalizedResult, currentFilter);
    });
  });

  async function refresh() {
    const before = controller.getState().updatedAt;
    await controller.refreshResult();
    const after = controller.getState().updatedAt;
    showToast(before === after ? "Sonuç değişmedi" : "AI sonucu güncellendi", before === after ? "Backend yeni bir sonuç döndürmedi." : "results.json yeniden doğrulandı.");
  }

  one("#refreshResultButton")?.addEventListener("click", refresh);
  one("#retryResultButton")?.addEventListener("click", refresh);

  one("#copyJsonButton")?.addEventListener("click", async () => {
    if (!normalizedResult) return;
    await copyText(resultToJson(normalizedResult));
    showToast("JSON kopyalandı", "results.json panoya alındı.");
  });

  one("#downloadJsonButton")?.addEventListener("click", () => {
    if (!normalizedResult) return;
    downloadText("results.json", resultToJson(normalizedResult));
    showToast("İndirme hazır", "results.json dosyası oluşturuldu.");
  });

  const unsubscribe = controller.subscribe(render);
  window.addEventListener("pagehide", unsubscribe, { once: true });
}
