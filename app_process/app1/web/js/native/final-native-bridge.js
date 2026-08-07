import { createId } from "../final/ids.js";

const PROTOCOL = "trafik-yz-native-v1";
const pending = new Map();

function bridgeError(message, code = "NATIVE_BRIDGE_ERROR", details = {}) {
  const error = new Error(message);
  error.code = code;
  Object.assign(error, details || {});
  return error;
}

function parseMessage(input) {
  if (typeof input === "string") return JSON.parse(input);
  return input;
}

export function receiveNativeMessage(input) {
  let message;
  try {
    message = parseMessage(input);
  } catch (_error) {
    return false;
  }

  if (message?.protocol !== PROTOCOL || !message.requestId) return false;
  const request = pending.get(message.requestId);
  if (!request) return false;

  if (message.status === "progress") {
    request.onProgress?.(Number(message.progress) || 0, message.payload || {});
    return true;
  }

  window.clearTimeout(request.timeout);
  request.signal?.removeEventListener("abort", request.onAbort);
  pending.delete(message.requestId);

  if (message.status === "error") {
    request.reject(bridgeError(message.message || "Native işlem tamamlanamadı.", message.code, message.payload));
  } else {
    request.resolve(message.payload || {});
  }
  return true;
}

if (typeof window !== "undefined") {
  window.__TRAFIK_YZ_NATIVE_RECEIVE__ = receiveNativeMessage;
}

export function hasNativeFinalBridge() {
  return typeof window !== "undefined" && typeof window.ReactNativeWebView?.postMessage === "function";
}

export function nativeRequest(command, payload = {}, options = {}) {
  if (!hasNativeFinalBridge()) {
    return Promise.reject(bridgeError(
      "Bu işlem Android final uygulamasındaki native kayıt köprüsünü gerektirir.",
      "NATIVE_BRIDGE_UNAVAILABLE"
    ));
  }

  const requestId = createId("native");
  const timeoutMs = Math.max(1_000, Number(options.timeoutMs) || 30_000);

  return new Promise((resolve, reject) => {
    const onAbort = () => {
      window.clearTimeout(timeout);
      pending.delete(requestId);
      reject(new DOMException("İşlem iptal edildi.", "AbortError"));
    };
    const timeout = window.setTimeout(() => {
      pending.delete(requestId);
      options.signal?.removeEventListener("abort", onAbort);
      reject(bridgeError(`${command} işlemi zaman aşımına uğradı.`, "NATIVE_TIMEOUT"));
    }, timeoutMs);

    pending.set(requestId, {
      resolve,
      reject,
      timeout,
      onAbort,
      onProgress: options.onProgress,
      signal: options.signal
    });
    options.signal?.addEventListener("abort", onAbort, { once: true });

    window.ReactNativeWebView.postMessage(JSON.stringify({
      protocol: PROTOCOL,
      requestId,
      command,
      payload
    }));
  });
}

export const NativeCommand = Object.freeze({
  REQUEST_NOTIFICATION_PERMISSION: "REQUEST_NOTIFICATION_PERMISSION",
  ACQUIRE_CELLULAR_NETWORK: "ACQUIRE_CELLULAR_NETWORK",
  CLEANUP_RUN: "CLEANUP_RUN",
  RESOLVE_HLS_VARIANT: "RESOLVE_HLS_VARIANT",
  RECORD_HLS: "RECORD_HLS",
  GET_RECORDING_STATUS: "GET_RECORDING_STATUS",
  PREPARE_LIFEBOX_ARCHIVE: "PREPARE_LIFEBOX_ARCHIVE",
  SHARE_ARCHIVE: "SHARE_ARCHIVE",
  UPLOAD_VIDEO: "UPLOAD_VIDEO",
  HTTP_REQUEST: "HTTP_REQUEST",
  GET_NETWORK_STATUS: "GET_NETWORK_STATUS",
  RELEASE_CELLULAR_NETWORK: "RELEASE_CELLULAR_NETWORK"
});
