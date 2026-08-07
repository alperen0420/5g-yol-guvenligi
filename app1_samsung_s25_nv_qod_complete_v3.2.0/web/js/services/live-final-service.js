import { apiRequest } from "../api.js";
import { getConfig } from "../config.js";
import { NativeCommand, hasNativeFinalBridge, nativeRequest } from "../native/final-native-bridge.js";

let sessionAccessToken = "";

function serviceError(message, code, status = 0) {
  const error = new Error(message);
  error.code = code;
  error.status = status;
  return error;
}

function captureSessionAccessToken(payload) {
  const candidate = [
    payload?.accessToken,
    payload?.sessionAccessToken,
    payload?.token,
    payload?.session?.accessToken
  ].find((value) => typeof value === "string" && value.trim());
  if (candidate) sessionAccessToken = candidate.trim();
  return sessionAccessToken;
}

function bearerHeader({ required = false } = {}) {
  if (!sessionAccessToken && required) {
    throw serviceError("Backend oturum anahtarı eksik; Number Verification yeniden gerekli.", "REAUTH_REQUIRED", 401);
  }
  return sessionAccessToken ? `Bearer ${sessionAccessToken}` : "";
}

function endpoint(path) {
  try {
    const absolute = new URL(path);
    if (["http:", "https:"].includes(absolute.protocol)) return absolute.toString();
  } catch (_error) {
    // Relative API paths are resolved against the configured backend below.
  }
  const base = getConfig().apiBase.replace(/\/$/, "");
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return new URL(`${base}${suffix}`, window.location.href).toString();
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

function requestHeaders(context, idempotencyKey, { requireAuthorization = false } = {}) {
  const authorization = bearerHeader({ required: requireAuthorization });
  return {
    ...(authorization ? { Authorization: authorization } : {}),
    ...(context.flowId ? { "X-Flow-ID": context.flowId } : {}),
    ...(context.correlationId ? { "X-Correlation-ID": context.correlationId } : {}),
    ...(context.requestId ? { "X-Request-ID": context.requestId } : {}),
    ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {})
  };
}

function requiresCellular() {
  return Boolean(getConfig().requireCellular);
}

function networkPolicy() {
  return requiresCellular() ? "cellular-required" : "default";
}

async function ensureCellularRoute(context = {}, { blockWifi = false } = {}) {
  if (!requiresCellular()) return { bound: false };
  if (!hasNativeFinalBridge()) {
    throw serviceError(
      "Canlı Number Verification için Galaxy S25 Android hücresel ağ köprüsü gerekli.",
      "CELLULAR_BRIDGE_REQUIRED"
    );
  }
  if (blockWifi && getConfig().blockWifiDuringVerification) {
    const status = await nativeRequest(NativeCommand.GET_NETWORK_STATUS, {}, {
      signal: context.signal,
      timeoutMs: 10_000
    });
    if (status?.wifiEnabled) {
      throw serviceError(
        "Number Verification için Wi-Fi'yi kapatıp varsayılan veri SIM'inde mobil veriyi açık bırakın.",
        "WIFI_MUST_BE_DISABLED"
      );
    }
  }
  return nativeRequest(NativeCommand.ACQUIRE_CELLULAR_NETWORK, {
    timeoutMs: 15_000
  }, {
    signal: context.signal,
    timeoutMs: 20_000
  });
}

async function releaseCellularRoute(context = {}) {
  if (!hasNativeFinalBridge()) return { released: false };
  return nativeRequest(NativeCommand.RELEASE_CELLULAR_NETWORK, {}, {
    signal: context.signal,
    timeoutMs: 10_000
  });
}

function finalApiRequest(method, path, body, context = {}, idempotencyKey, options = {}) {
  const headers = requestHeaders(context, idempotencyKey, options);
  if (!hasNativeFinalBridge()) {
    return apiRequest(path, {
      ...requestContext(context, idempotencyKey),
      method,
      headers,
      body: body == null || method === "GET" || method === "DELETE" ? undefined : JSON.stringify(body)
    });
  }
  return nativeRequest(NativeCommand.HTTP_REQUEST, {
    endpointUrl: endpoint(path),
    method,
    bodyJson: body == null ? null : JSON.stringify(body),
    headers,
    networkPolicy: networkPolicy()
  }, {
    signal: context.signal,
    timeoutMs: getConfig().requestTimeoutMs + (requiresCellular() ? 30_000 : 15_000)
  });
}

export const LiveFinalService = Object.freeze({
  mode: "live",

  async verifyNumber({ msisdn, flowId, correlationId, signal }) {
    await nativeRequest(NativeCommand.CLEAR_AUTH_COOKIES, {}, {
      signal,
      timeoutMs: 10_000
    });
    await ensureCellularRoute({ signal }, { blockWifi: true });
    const response = await finalApiRequest("POST", getConfig().authStartUrl, {
      phoneNumber: msisdn,
      clientMode: "mobile",
      prompt: getConfig().numberVerificationPrompt || "none"
    }, { flowId, correlationId, signal });
    const authorizationUrl = String(response?.authorizationUrl || "").trim();
    let authorization;
    try {
      authorization = new URL(authorizationUrl);
    } catch (_error) {
      throw serviceError(
        "Backend geçerli bir Open Gateway yetkilendirme adresi döndürmedi.",
        "AUTHORIZATION_URL_INVALID"
      );
    }
    if (!["http:", "https:"].includes(authorization.protocol)) {
      throw serviceError(
        "Open Gateway yetkilendirme adresi HTTP(S) olmalıdır.",
        "AUTHORIZATION_URL_INVALID"
      );
    }
    window.setTimeout(() => window.location.assign(authorization.toString()), 120);
    return {
      redirecting: true,
      flowId: response?.flowId,
      correlationId: response?.correlationId
    };
  },

  async getSession(context = {}) {
    const callbackParameters = new URLSearchParams(window.location.search);
    const mobileTicket = callbackParameters.get("ticket")?.trim();
    if (mobileTicket) {
      const exchanged = await finalApiRequest(
        "POST",
        "/auth/mobile/exchange",
        { ticket: mobileTicket },
        context
      );
      captureSessionAccessToken(exchanged);
      return {
        ...exchanged,
        authenticated: exchanged?.authenticated !== false,
        devicePhoneNumberVerified: Boolean(
          exchanged?.devicePhoneNumberVerified ?? exchanged?.verified
        )
      };
    }
    const session = await finalApiRequest("GET", "/session", null, context, null, { requireAuthorization: false });
    captureSessionAccessToken(session);
    return {
      ...session,
      devicePhoneNumberVerified: Boolean(
        session?.devicePhoneNumberVerified ?? session?.verified
      )
    };
  },

  createQodSession({ duration, ...context }) {
    return finalApiRequest(
      "POST",
      "/qod/sessions",
      { duration },
      context,
      `qod:${context.flowId}:${duration}`,
      { requireAuthorization: true }
    );
  },

  deleteQodSession({ sessionId, ...context }) {
    if (!sessionId) return Promise.resolve({ deleted: false });
    return finalApiRequest(
      "DELETE",
      `/qod/sessions/${encodeURIComponent(sessionId)}`,
      null,
      context,
      `qod-delete:${context.flowId}:${sessionId}`,
      { requireAuthorization: true }
    );
  },

  async resolveHlsVariant({ hlsUrl, quality, ...context }) {
    await ensureCellularRoute(context);
    return nativeRequest(NativeCommand.RESOLVE_HLS_VARIANT, {
      hlsUrl,
      quality
    }, {
      signal: context.signal,
      timeoutMs: 75_000
    });
  },

  async startRecording({
    quality,
    hlsUrl,
    masterHlsUrl,
    expectedWidth,
    expectedHeight,
    durationSeconds,
    deadlineSeconds,
    ...context
  }) {
    await ensureCellularRoute(context);
    return nativeRequest(NativeCommand.RECORD_HLS, {
      flowId: context.flowId,
      correlationId: context.correlationId,
      hlsUrl,
      masterHlsUrl,
      quality,
      expectedWidth,
      expectedHeight,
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

  async uploadRecording({ recordingId, recording, onProgress, ...context }) {
    await ensureCellularRoute(context);
    return nativeRequest(NativeCommand.UPLOAD_VIDEO, {
      endpointUrl: endpoint("/uploads"),
      authorization: bearerHeader({ required: true }),
      flowId: context.flowId,
      correlationId: context.correlationId,
      requestId: context.requestId,
      idempotencyKey: `upload:${context.flowId}:${recording.sha256 || recordingId}`,
      fileUri: recording.fileUri,
      fileName: recording.fileName || "video.mp4",
      mimeType: "video/mp4",
      networkPolicy: networkPolicy(),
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
    return finalApiRequest(
      "GET",
      `/ai/jobs/${encodeURIComponent(jobId)}`,
      null,
      context,
      null,
      { requireAuthorization: true }
    );
  },

  getResult(jobId, context = {}) {
    return finalApiRequest(
      "GET",
      `/ai/jobs/${encodeURIComponent(jobId)}/results`,
      null,
      context,
      null,
      { requireAuthorization: true }
    );
  },

  async reset(context = {}) {
    try {
      await finalApiRequest(
        "POST",
        "/session/logout",
        {},
        context,
        `logout:${context.flowId}`,
        { requireAuthorization: true }
      );
    } catch (_error) {
      // Local state is still cleared; a missing optional logout endpoint is non-blocking.
    } finally {
      sessionAccessToken = "";
      try {
        await releaseCellularRoute(context);
      } catch (_error) {
        // Android also releases the lease when the app process is destroyed.
      }
    }
  },

  getPlaybackSource() {
    return null;
  },

  invalidateSession() {
    sessionAccessToken = "";
  }
});
