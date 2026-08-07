import {
  NativeModule,
  requireOptionalNativeModule,
} from 'expo';
import type { EventSubscription } from 'expo-modules-core';
import { PermissionsAndroid, Platform } from 'react-native';

export type FinalNativeProgressEvent = {
  payload?: Record<string, unknown>;
  progress: number;
  requestId: string;
};

type FinalNativeEvents = {
  onProgress(event: FinalNativeProgressEvent): void;
};

export type HlsRecordingOptions = {
  correlationId?: string;
  deadlineSeconds: number;
  expectedDurationSeconds: number;
  expectedHeight?: number;
  expectedWidth?: number;
  flowId: string;
  hlsUrl: string;
  masterHlsUrl: string;
  outputFileName?: string;
  quality: string;
};

export type HlsVariantOptions = {
  hlsUrl: string;
  quality: string;
};

export type ArchiveOptions = {
  archiveFileName?: string;
  compression?: string;
  flowId: string;
  sourceFileName: string;
  sourceFileUri: string;
  sourceSha256: string;
};

export type ShareOptions = {
  chooserTitle?: string;
  fileName: string;
  fileUri: string;
  mimeType?: string;
};

export type UploadOptions = {
  authorization?: string;
  correlationId: string;
  durationSeconds: number;
  endpointUrl: string;
  fileName: string;
  fileSizeBytes: number;
  fileUri: string;
  flowId: string;
  idempotencyKey: string;
  mimeType?: string;
  networkPolicy?: 'cellular-required' | 'default';
  requestId: string;
  sha256: string;
};

export type HttpRequestOptions = {
  bodyJson?: string | null;
  endpointUrl: string;
  headers?: Record<string, string>;
  method?: string;
  networkPolicy?: 'cellular-required' | 'default';
};

export type CellularNetworkOptions = {
  timeoutMs?: number;
};

declare class TrafikYzFinalNativeModule extends NativeModule<FinalNativeEvents> {
  acquireCellularNetwork(options: CellularNetworkOptions): Promise<Record<string, unknown>>;
  cleanupRun(jobId: string): Promise<Record<string, unknown>>;
  ensureAssetServer(): Promise<string>;
  getRecordingStatus(jobId: string): Promise<Record<string, unknown>>;
  httpRequest(options: HttpRequestOptions): Promise<Record<string, unknown>>;
  getNetworkStatus(): Promise<Record<string, unknown>>;
  prepareLifeboxArchive(options: ArchiveOptions): Promise<Record<string, unknown>>;
  releaseCellularNetwork(): Promise<Record<string, unknown>>;
  resolveHlsVariant(options: HlsVariantOptions): Promise<Record<string, unknown>>;
  shareArchive(options: ShareOptions): Promise<Record<string, unknown>>;
  startHlsRecording(options: HlsRecordingOptions): Promise<Record<string, unknown>>;
  uploadVideo(options: UploadOptions): Promise<Record<string, unknown>>;
}

const nativeModule = requireOptionalNativeModule<TrafikYzFinalNativeModule>('TrafikYzFinal');

export function isFinalNativeAvailable(): boolean {
  return nativeModule !== null;
}

function requireModule(): TrafikYzFinalNativeModule {
  if (!nativeModule) {
    const error = new Error('Android final native modülü bu binary içinde bulunmuyor.');
    Object.assign(error, { code: 'NATIVE_BRIDGE_UNAVAILABLE' });
    throw error;
  }
  return nativeModule;
}

export function addFinalNativeProgressListener(
  listener: (event: FinalNativeProgressEvent) => void,
): EventSubscription | null {
  return nativeModule?.addListener('onProgress', listener) ?? null;
}

export function ensureAssetServer(): Promise<string> {
  return requireModule().ensureAssetServer();
}

async function requestNotificationPermission(): Promise<Record<string, unknown>> {
  if (Platform.OS !== 'android' || Number(Platform.Version) < 33) {
    return { granted: true, required: false };
  }
  const permission = PermissionsAndroid.PERMISSIONS.POST_NOTIFICATIONS;
  const alreadyGranted = await PermissionsAndroid.check(permission);
  if (alreadyGranted) return { granted: true, required: true };
  const result = await PermissionsAndroid.request(permission, {
    title: 'Kayıt bildirimi izni',
    message: 'HLS kaydı ve video yüklemesi sürerken Android foreground bildirimini göstermek için izin gerekir.',
    buttonPositive: 'İzin ver',
    buttonNegative: 'Vazgeç',
  });
  return {
    granted: result === PermissionsAndroid.RESULTS.GRANTED,
    required: true,
    result,
  };
}

export async function executeFinalNativeCommand(
  command: string,
  payload: Record<string, unknown> = {},
  requestId = '',
): Promise<Record<string, unknown>> {
  const module = requireModule();

  switch (command) {
    case 'REQUEST_NOTIFICATION_PERMISSION':
      return requestNotificationPermission();
    case 'ACQUIRE_CELLULAR_NETWORK':
      return module.acquireCellularNetwork(payload as CellularNetworkOptions);
    case 'CLEANUP_RUN':
      return module.cleanupRun(String(payload.jobId || ''));
    case 'RECORD_HLS':
      return module.startHlsRecording(payload as HlsRecordingOptions);
    case 'RESOLVE_HLS_VARIANT':
      return module.resolveHlsVariant(payload as HlsVariantOptions);
    case 'GET_RECORDING_STATUS':
      return module.getRecordingStatus(String(payload.jobId || ''));
    case 'PREPARE_LIFEBOX_ARCHIVE':
      return module.prepareLifeboxArchive(payload as ArchiveOptions);
    case 'SHARE_ARCHIVE':
      return module.shareArchive(payload as ShareOptions);
    case 'UPLOAD_VIDEO':
      return module.uploadVideo({ ...payload, requestId } as UploadOptions);
    case 'HTTP_REQUEST':
      return module.httpRequest(payload as HttpRequestOptions);
    case 'GET_NETWORK_STATUS':
      return module.getNetworkStatus();
    case 'RELEASE_CELLULAR_NETWORK':
      return module.releaseCellularNetwork();
    default: {
      const error = new Error(`Desteklenmeyen native komut: ${command}`);
      Object.assign(error, { code: 'NATIVE_COMMAND_UNSUPPORTED' });
      throw error;
    }
  }
}
