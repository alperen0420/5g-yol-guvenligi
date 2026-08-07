export type TrafikYzMode = 'live' | 'mock' | 'prototype';

function modeFromEnvironment(): TrafikYzMode {
  const requested = process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE?.trim().toLowerCase();
  if (requested === 'live' || requested === 'mock' || requested === 'prototype') return requested;
  return __DEV__ ? 'mock' : 'live';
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

function requireCellularFromEnvironment(mode: TrafikYzMode): boolean {
  const requested = process.env.EXPO_PUBLIC_REQUIRE_CELLULAR?.trim().toLowerCase();
  if (requested === 'false' || requested === '0' || requested === 'no') return false;
  if (requested === 'true' || requested === '1' || requested === 'yes') return true;
  return mode === 'live';
}

function booleanFromEnvironment(rawValue: string | undefined, fallback: boolean): boolean {
  const requested = rawValue?.trim().toLowerCase();
  if (requested === 'false' || requested === '0' || requested === 'no') return false;
  if (requested === 'true' || requested === '1' || requested === 'yes') return true;
  return fallback;
}

function deriveAuthStartUrl(apiBase: string): string {
  return `${apiBase.replace(/\/$/, '').replace(/\/v1$/, '')}/auth/number-verification`;
}

export function getNativeRuntimeConfig(): Record<string, unknown> {
  const mode = modeFromEnvironment();
  const apiBase = process.env.EXPO_PUBLIC_API_BASE?.trim() || '/api/v1';
  const qodDurationSeconds = finiteEnvironmentNumber(process.env.EXPO_PUBLIC_QOD_DURATION_SECONDS, 300);
  const recordingDurationSeconds = finiteEnvironmentNumber(
    process.env.EXPO_PUBLIC_RECORDING_DURATION_SECONDS,
    113.92,
  );
  return {
    mode,
    useMock: mode !== 'live',
    useNativeMedia: mode !== 'mock',
    prototypeQodResult: prototypeQodResultFromEnvironment(),
    requireCellular: requireCellularFromEnvironment(mode),
    blockWifiDuringVerification: booleanFromEnvironment(
      process.env.EXPO_PUBLIC_BLOCK_WIFI_DURING_NV,
      mode === 'live',
    ),
    apiBase,
    authStartUrl: process.env.EXPO_PUBLIC_AUTH_START_URL?.trim() || deriveAuthStartUrl(apiBase),
    authReturnUrl: 'trafikyz://auth/callback',
    numberVerificationPrompt: booleanFromEnvironment(process.env.EXPO_PUBLIC_NV_PROMPT_NONE, false)
      ? 'none'
      : '',
    hlsUrl: process.env.EXPO_PUBLIC_HLS_URL?.trim()
      || 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8',
    qodDurationSeconds,
    recordingDurationSeconds,
    recordingDeadlineSeconds: finiteEnvironmentNumber(process.env.EXPO_PUBLIC_RECORDING_DEADLINE_SECONDS, 300),
    dockerImageName: process.env.EXPO_PUBLIC_DOCKER_IMAGE_NAME?.trim() || '',
    dockerImageSha256: process.env.EXPO_PUBLIC_DOCKER_IMAGE_SHA256?.trim() || '',
  };
}
