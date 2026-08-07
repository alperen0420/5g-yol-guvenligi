export type TrafikYzMode = 'live' | 'mock' | 'prototype';

function modeFromEnvironment(): TrafikYzMode {
  return 'live';
}

function finiteEnvironmentNumber(rawValue: string | undefined, fallback: number): number {
  const value = Number(rawValue);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function prototypeQodResultFromEnvironment(): 'failure' | 'success' {
  return process.env.EXPO_PUBLIC_PROTOTYPE_QOD_RESULT?.trim().toLowerCase() === 'failure'
    ? 'failure'
    : 'success';
}

function booleanFromEnvironment(rawValue: string | undefined, fallback: boolean): boolean {
  const requested = rawValue?.trim().toLowerCase();
  if (requested === 'false' || requested === '0' || requested === 'no') return false;
  if (requested === 'true' || requested === '1' || requested === 'yes') return true;
  return fallback;
}

function deriveAuthStartUrl(apiBase: string): string {
  return `${apiBase.replace(/\/$/, '')}/auth/start`;
}

export function getNativeRuntimeConfig(): Record<string, unknown> {
  const mode = modeFromEnvironment();
  const apiBase = process.env.EXPO_PUBLIC_API_BASE?.trim() || 'http://34.171.128.125:8080/api/v1';
  const qodDurationSeconds = finiteEnvironmentNumber(process.env.EXPO_PUBLIC_QOD_DURATION_SECONDS, 60);
  return {
    mode,
    useMock: false,
    useNativeMedia: true,
    prototypeQodResult: prototypeQodResultFromEnvironment(),
    requireCellular: true,
    blockWifiDuringVerification: true,
    apiBase,
    authStartUrl: process.env.EXPO_PUBLIC_AUTH_START_URL?.trim() || deriveAuthStartUrl(apiBase),
    authReturnUrl: 'trafikyz://auth/callback',
    numberVerificationPrompt: booleanFromEnvironment(process.env.EXPO_PUBLIC_NV_PROMPT_NONE, false)
      ? 'none'
      : '',
    hlsUrl: process.env.EXPO_PUBLIC_HLS_URL?.trim()
      || 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8',
    qodDurationSeconds,
    recordingDurationSeconds: qodDurationSeconds,
    recordingDeadlineSeconds: finiteEnvironmentNumber(process.env.EXPO_PUBLIC_RECORDING_DEADLINE_SECONDS, 300),
    dockerImageName: process.env.EXPO_PUBLIC_DOCKER_IMAGE_NAME?.trim() || '',
    dockerImageSha256: process.env.EXPO_PUBLIC_DOCKER_IMAGE_SHA256?.trim() || '',
  };
}
