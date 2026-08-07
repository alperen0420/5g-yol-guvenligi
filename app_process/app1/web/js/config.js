export const STORAGE_KEYS = Object.freeze({
  workflow: "trafficAIFinalWorkflowV3",
  traces: "trafficAIFinalTracesV1",
  mockJobs: "trafficAIFinalMockJobsV1",
  theme: "trafficAITheme"
});

const DEFAULT_CONFIG = Object.freeze({
  mode: "mock",
  useMock: true,
  useNativeMedia: false,
  prototypeQodResult: "success",
  requireCellular: false,
  blockWifiDuringVerification: false,
  apiBase: "/api/v1",
  authStartUrl: "/api/auth/number-verification",
  authReturnUrl: "trafikyz://auth/callback",
  numberVerificationPrompt: "",
  hlsUrl: "https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8",
  streamFallback: "assets/road-demo.mp4",
  requestTimeoutMs: 15000,
  nativeOperationTimeoutMs: 330000,
  uploadTimeoutMs: 600000,
  pollIntervalMs: 2000,
  qodDurationSeconds: 300,
  recordingDurationSeconds: 113.92,
  recordingDeadlineSeconds: 300,
  dockerImageName: "",
  dockerImageSha256: ""
});

function finiteNumber(value, fallback, minimum = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= minimum ? parsed : fallback;
}

function normalizeApiBase(value) {
  const candidate = typeof value === "string" ? value.trim() : "";
  return candidate || DEFAULT_CONFIG.apiBase;
}

export function getConfig() {
  const runtime = typeof window !== "undefined" ? (window.TRAFIK_YZ_CONFIG || {}) : {};
  const mode = ["mock", "prototype", "live"].includes(runtime.mode) ? runtime.mode : DEFAULT_CONFIG.mode;
  const qodDurationSeconds = finiteNumber(runtime.qodDurationSeconds, DEFAULT_CONFIG.qodDurationSeconds, 1);
  const recordingDurationSeconds = finiteNumber(
    runtime.recordingDurationSeconds,
    DEFAULT_CONFIG.recordingDurationSeconds,
    1
  );
  return Object.freeze({
    ...DEFAULT_CONFIG,
    ...runtime,
    mode,
    useMock: runtime.useMock ?? mode !== "live",
    useNativeMedia: runtime.useNativeMedia ?? mode !== "mock",
    prototypeQodResult: runtime.prototypeQodResult === "failure" ? "failure" : "success",
    requireCellular: Boolean(runtime.requireCellular ?? mode === "live"),
    blockWifiDuringVerification: Boolean(runtime.blockWifiDuringVerification ?? mode === "live"),
    apiBase: normalizeApiBase(runtime.apiBase),
    authStartUrl: String(runtime.authStartUrl || DEFAULT_CONFIG.authStartUrl),
    authReturnUrl: String(runtime.authReturnUrl || DEFAULT_CONFIG.authReturnUrl),
    numberVerificationPrompt: runtime.numberVerificationPrompt === "none" ? "none" : "",
    hlsUrl: runtime.hlsUrl || DEFAULT_CONFIG.hlsUrl,
    streamFallback: runtime.streamFallback || DEFAULT_CONFIG.streamFallback,
    requestTimeoutMs: finiteNumber(runtime.requestTimeoutMs, DEFAULT_CONFIG.requestTimeoutMs, 1000),
    nativeOperationTimeoutMs: finiteNumber(runtime.nativeOperationTimeoutMs, DEFAULT_CONFIG.nativeOperationTimeoutMs, 10000),
    uploadTimeoutMs: finiteNumber(runtime.uploadTimeoutMs, DEFAULT_CONFIG.uploadTimeoutMs, 30000),
    pollIntervalMs: finiteNumber(runtime.pollIntervalMs, DEFAULT_CONFIG.pollIntervalMs, 250),
    qodDurationSeconds,
    // 300 sn QoD penceresi, yarışma yayınının 113,92 sn bölümünü tamamen kapsar.
    recordingDurationSeconds,
    recordingDeadlineSeconds: finiteNumber(runtime.recordingDeadlineSeconds, DEFAULT_CONFIG.recordingDeadlineSeconds, 1),
    dockerImageName: String(runtime.dockerImageName || DEFAULT_CONFIG.dockerImageName),
    dockerImageSha256: String(runtime.dockerImageSha256 || DEFAULT_CONFIG.dockerImageSha256)
  });
}

export function getEnvironmentLabel(config = getConfig()) {
  if (config.mode === "prototype") return "Cihaz prototipi";
  return config.mode === "live" ? "Canlı sistem" : "Mock servis";
}
