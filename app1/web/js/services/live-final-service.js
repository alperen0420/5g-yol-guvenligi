import { apiRequest } from "../api.js";
import { getConfig } from "../config.js";
import { NativeCommand, hasNativeFinalBridge, nativeRequest } from "../native/final-native-bridge.js";

function endpoint(path) {
  const base = getConfig().apiBase.replace(/\/$/, "");
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return new URL(`${base}${suffix}`, window.location.href).toString();
}

function postRedirect(path, fields) {
  const form = document.createElement("form");
  form.method = "post";
  form.action = endpoint(path);
  form.hidden = true;
  Object.entries(fields).forEach(([name, value]) => {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = String(value ?? "");
    form.append(input);
  });
  document.body.append(form);
  window.setTimeout(() => form.submit(), 120);
}

function requestContext(context, idempotencyKey) {
  return {
    flowId: context.flowId,
    correlationId: context.correlationId,
    requestId: context.requestId,
    idempotencyKey,
    signal: context.signal
  };
}

function requestHeaders(context, idempotencyKey) {
  return {
    ...(context.flowId ? { "X-Flow-ID": context.flowId } : {}),
    ...(context.correlationId ? { "X-Correlation-ID": context.correlationId } : {}),
    ...(context.requestId ? { "X-Request-ID": context.requestId } : {}),
    ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {})
  };
}

function finalApiRequest(method, path, body, context = {}, idempotencyKey) {
  if (!hasNativeFinalBridge()) {
    return apiRequest(path, {
      ...requestContext(context, idempotencyKey),
      method,
      body: body == null || method === "GET" || method === "DELETE" ? undefined : JSON.stringify(body)
    });
  }
  return nativeRequest(NativeCommand.HTTP_REQUEST, {
    endpointUrl: endpoint(path),
    method,
    bodyJson: body == null ? null : JSON.stringify(body),
    headers: requestHeaders(context, idempotencyKey)
  }, {
    signal: context.signal,
    timeoutMs: getConfig().requestTimeoutMs + 15_000
  });
}

export const LiveFinalService = Object.freeze({
  mode: "live",

  async verifyNumber({ msisdn, flowId, correlationId }) {
    const returnUrl = getConfig().authReturnUrl || new URL("home.html?auth=callback", window.location.href).toString();
    postRedirect("/auth/number-verification", {
      phoneNumber: msisdn,
      flowId,
      correlationId,
      returnUrl
    });
    return { redirecting: true };
  },

  getSession(context = {}) {
    return finalApiRequest("GET", "/session", null, context);
  },

  createQodSession({ duration, ...context }) {
    return finalApiRequest("POST", "/qod/sessions", { duration }, context, `qod:${context.flowId}:${duration}`);
  },

  deleteQodSession({ sessionId, ...context }) {
    if (!sessionId) return Promise.resolve({ deleted: false });
    return finalApiRequest(
      "DELETE",
      `/qod/sessions/${encodeURIComponent(sessionId)}`,
      null,
      context,
      `qod-delete:${context.flowId}:${sessionId}`
    );
  },

  startRecording({ quality, hlsUrl, durationSeconds, deadlineSeconds, ...context }) {
    return nativeRequest(NativeCommand.RECORD_HLS, {
      flowId: context.flowId,
      correlationId: context.correlationId,
      hlsUrl,
      quality,
      expectedDurationSeconds: durationSeconds,
      deadlineSeconds,
      outputFileName: "video.mp4"
    }, {
      signal: context.signal,
      timeoutMs: 30_000
    });
  },

  getRecording(jobId, context = {}) {
    return nativeRequest(NativeCommand.GET_RECORDING_STATUS, { jobId }, {
      signal: context.signal,
      timeoutMs: 15_000
    });
  },

  cleanupRun({ recordingJobId, ...context }) {
    if (!recordingJobId) return Promise.resolve({ deleted: false });
    return nativeRequest(NativeCommand.CLEANUP_RUN, { jobId: recordingJobId }, {
      signal: context.signal,
      timeoutMs: 30_000
    });
  },

  prepareLifeboxArchive({ recording, ...context }) {
    return nativeRequest(NativeCommand.PREPARE_LIFEBOX_ARCHIVE, {
      flowId: context.flowId,
      sourceFileUri: recording.fileUri,
      sourceFileName: recording.fileName,
      sourceSha256: recording.sha256,
      archiveFileName: "video.zip",
      compression: "store"
    }, {
      signal: context.signal,
      timeoutMs: getConfig().nativeOperationTimeoutMs
    });
  },

  shareArchive({ archive, ...context }) {
    return nativeRequest(NativeCommand.SHARE_ARCHIVE, {
      fileUri: archive.fileUri,
      fileName: archive.fileName,
      mimeType: "application/zip",
      chooserTitle: "Lifebox ile paylaş"
    }, {
      signal: context.signal,
      timeoutMs: 120_000
    });
  },

  uploadRecording({ recordingId, recording, onProgress, ...context }) {
    return nativeRequest(NativeCommand.UPLOAD_VIDEO, {
      endpointUrl: endpoint("/uploads"),
      flowId: context.flowId,
      correlationId: context.correlationId,
      requestId: context.requestId,
      idempotencyKey: `upload:${context.flowId}:${recording.sha256 || recordingId}`,
      fileUri: recording.fileUri,
      fileName: recording.fileName || "video.mp4",
      mimeType: "video/mp4",
      fileSizeBytes: recording.fileSizeBytes,
      sha256: recording.sha256,
      durationSeconds: recording.durationSeconds
    }, {
      signal: context.signal,
      timeoutMs: getConfig().uploadTimeoutMs,
      onProgress
    });
  },

  getInference(jobId, context = {}) {
    return finalApiRequest("GET", `/ai/jobs/${encodeURIComponent(jobId)}`, null, context);
  },

  getResult(jobId, context = {}) {
    return finalApiRequest("GET", `/ai/jobs/${encodeURIComponent(jobId)}/results`, null, context);
  },

  async reset(context = {}) {
    try {
      await finalApiRequest("POST", "/session/logout", {}, context, `logout:${context.flowId}`);
    } catch (_error) {
      // Local state is still cleared; a missing optional logout endpoint is non-blocking.
    }
  },

  getPlaybackSource() {
    return getConfig().hlsUrl;
  }
});
