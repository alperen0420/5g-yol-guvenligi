/*
 * Final deployment switchboard.
 *
 * Keep secrets out of this file. Open Gateway client_id/client_secret and
 * access tokens belong to the backend. Android builds inject mock, prototype,
 * or live mode; use live only when the API_CONTRACT.md backend is available.
 */
window.TRAFIK_YZ_CONFIG = {
  mode: "live",
  useMock: false,
  useNativeMedia: true,
  prototypeQodResult: "success",
  requireCellular: true,
  blockWifiDuringVerification: true,
  apiBase: "http://34.171.128.125:8080/api/v1",
  authStartUrl: "http://34.171.128.125:8080/api/v1/auth/start",
  authReturnUrl: "trafikyz://auth/callback",
  numberVerificationPrompt: "",
  hlsUrl: "https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8",
  streamFallback: "assets/road-demo.mp4",
  requestTimeoutMs: 15000,
  nativeOperationTimeoutMs: 330000,
  uploadTimeoutMs: 600000,
  pollIntervalMs: 2000,
  qodDurationSeconds: 60,
  recordingDurationSeconds: 60,
  recordingDeadlineSeconds: 300,
  // 7 Ağustos 21.00 dondurmasından sonra gerçek değerleri girin.
  dockerImageName: "",
  dockerImageSha256: "",
  ...(window.__TRAFIK_YZ_NATIVE_CONFIG__ || {})
};
