import { getConfig } from "./config.js";

function joinUrl(base, path) {
  if (/^https?:\/\//i.test(path)) return path;
  const normalizedBase = String(base || "").replace(/\/$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizedBase}${normalizedPath}` || normalizedPath;
}

export class ApiError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = "ApiError";
    this.status = details.status || 0;
    this.code = details.code || "API_ERROR";
    this.payload = details.payload;
    this.path = details.path;
  }
}

function createAbortSignal(timeoutMs, externalSignal) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort("timeout"), timeoutMs);

  if (externalSignal) {
    if (externalSignal.aborted) controller.abort(externalSignal.reason);
    externalSignal.addEventListener("abort", () => controller.abort(externalSignal.reason), { once: true });
  }

  return { controller, timeout };
}

async function readPayload(response) {
  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) return response.json();
  return response.text();
}

export async function apiRequest(path, options = {}) {
  const config = getConfig();
  const url = joinUrl(config.apiBase, path);
  const { controller, timeout } = createAbortSignal(options.timeoutMs || config.requestTimeoutMs, options.signal);
  const requestId = options.requestId || "";

  try {
    const response = await fetch(url, {
      method: options.method || "GET",
      credentials: "include",
      cache: "no-store",
      signal: controller.signal,
      body: options.body,
      headers: {
        Accept: "application/json",
        ...(options.body && !(options.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        ...(requestId ? { "X-Request-ID": requestId } : {}),
        ...(options.flowId ? { "X-Flow-ID": options.flowId } : {}),
        ...(options.correlationId ? { "X-Correlation-ID": options.correlationId } : {}),
        ...(options.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : {}),
        ...(options.headers || {})
      }
    });

    const payload = await readPayload(response);
    if (!response.ok) {
      throw new ApiError(payload?.message || `API ${response.status}`, {
        status: response.status,
        code: payload?.code || "HTTP_ERROR",
        payload,
        path
      });
    }

    return payload;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (controller.signal.aborted) {
      throw new ApiError("İstek zaman aşımına uğradı.", { code: "TIMEOUT", path });
    }
    throw new ApiError("Ağ isteği tamamlanamadı.", { code: "NETWORK_ERROR", path, payload: error?.message });
  } finally {
    window.clearTimeout(timeout);
  }
}

function jsonBody(body) {
  return JSON.stringify(body ?? {});
}

export const api = Object.freeze({
  get(path, options = {}) {
    return apiRequest(path, { ...options, method: "GET" });
  },
  post(path, body, options = {}) {
    return apiRequest(path, { ...options, method: "POST", body: jsonBody(body) });
  }
});
