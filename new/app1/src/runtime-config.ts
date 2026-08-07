export type TrafikYzMode = 'live' | 'mock' | 'prototype';

function modeFromEnvironment(): TrafikYzMode {
  const requested = process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE?.trim().toLowerCase();
  if (requested === 'live' || requested === 'mock' || requested === 'prototype') return requested;
  return __DEV__ ? 'mock' : 'prototype';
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

export function getNativeRuntimeConfig(): Record<string, unknown> {
  const mode = modeFromEnvironment();
  return {
    mode,
    useMock: mode !== 'live',
    useNativeMedia: mode !== 'mock',
    prototypeQodResult: prototypeQodResultFromEnvironment(),
    apiBase: process.env.EXPO_PUBLIC_API_BASE?.trim() || '/api',
    authReturnUrl: 'trafikyz://auth/callback',
    hlsUrl: process.env.EXPO_PUBLIC_HLS_URL?.trim()
      || 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8',
    recordingDurationSeconds: finiteEnvironmentNumber(process.env.EXPO_PUBLIC_RECORDING_DURATION_SECONDS, 113.92),
    recordingDeadlineSeconds: finiteEnvironmentNumber(process.env.EXPO_PUBLIC_RECORDING_DEADLINE_SECONDS, 300),
    dockerImageName: process.env.EXPO_PUBLIC_DOCKER_IMAGE_NAME?.trim() || '',
    dockerImageSha256: process.env.EXPO_PUBLIC_DOCKER_IMAGE_SHA256?.trim() || '',
  };
}
