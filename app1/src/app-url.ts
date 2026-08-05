import Constants from 'expo-constants';
import { Platform } from 'react-native';

import { ensureAssetServer } from 'trafik-yz-final';

const DEFAULT_APP_PORT = '4173';

type LegacyExpoConstants = typeof Constants & {
  manifest?: { debuggerHost?: string | null } | null;
};

function hostnameFrom(candidate?: string | null): string | null {
  const value = candidate?.trim();
  if (!value) return null;

  try {
    const url = new URL(value.includes('://') ? value : `http://${value}`);
    return url.hostname || null;
  } catch {
    return null;
  }
}

function hostForUrl(hostname: string): string {
  if (hostname.includes(':') && !hostname.startsWith('[')) return `[${hostname}]`;
  return hostname;
}

function normalizeExplicitUrl(value: string): string {
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol)) {
    throw new Error('EXPO_PUBLIC_APP_URL yalnızca http veya https olabilir.');
  }
  if (url.pathname === '/' || url.pathname === '') url.pathname = '/home.html';
  return url.toString();
}

export async function resolveAppUrl(): Promise<string> {
  const explicitUrl = process.env.EXPO_PUBLIC_APP_URL?.trim();
  if (explicitUrl) return normalizeExplicitUrl(explicitUrl);

  if (Platform.OS === 'android' && !__DEV__) {
    return ensureAssetServer();
  }

  const legacyConstants = Constants as LegacyExpoConstants;
  const hostname = [
    Constants.expoConfig?.hostUri,
    legacyConstants.manifest?.debuggerHost,
    Constants.linkingUri,
  ]
    .map(hostnameFrom)
    .find((value): value is string => Boolean(value));

  const port = process.env.EXPO_PUBLIC_APP_PORT?.trim() || DEFAULT_APP_PORT;
  return `http://${hostForUrl(hostname || '127.0.0.1')}:${port}/home.html`;
}
