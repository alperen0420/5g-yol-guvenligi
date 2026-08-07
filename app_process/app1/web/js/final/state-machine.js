export const WORKFLOW_VERSION = 3;

export const VerificationStatus = Object.freeze({
  IDLE: "idle",
  PENDING: "pending",
  VERIFIED: "verified",
  FAILED: "failed"
});

export const QodStatus = Object.freeze({
  LOCKED: "locked",
  IDLE: "idle",
  PENDING: "pending",
  ACTIVE: "active",
  FAILED: "failed"
});

export const HlsStatus = Object.freeze({
  LOCKED: "locked",
  RESOLVING: "resolving",
  READY: "ready",
  FAILED: "failed"
});

export const RecordingStatus = Object.freeze({
  LOCKED: "locked",
  IDLE: "idle",
  RECORDING: "recording",
  READY: "ready",
  FAILED: "failed"
});

export const ArchiveStatus = Object.freeze({
  LOCKED: "locked",
  IDLE: "idle",
  PREPARING: "preparing",
  READY: "ready",
  FAILED: "failed"
});

export const UploadStatus = Object.freeze({
  LOCKED: "locked",
  IDLE: "idle",
  UPLOADING: "uploading",
  READY: "ready",
  FAILED: "failed"
});

export const InferenceStatus = Object.freeze({
  LOCKED: "locked",
  IDLE: "idle",
  PROCESSING: "processing",
  COMPLETED: "completed",
  FAILED: "failed"
});

export const WorkflowAction = Object.freeze({
  START_VERIFICATION: "START_VERIFICATION",
  START_REAUTHENTICATION: "START_REAUTHENTICATION",
  VERIFICATION_SUCCESS: "VERIFICATION_SUCCESS",
  VERIFICATION_FAILURE: "VERIFICATION_FAILURE",
  START_QOD: "START_QOD",
  QOD_SUCCESS: "QOD_SUCCESS",
  QOD_FAILURE: "QOD_FAILURE",
  QOD_REAUTH_REQUIRED: "QOD_REAUTH_REQUIRED",
  ACCEPT_QOD_FALLBACK: "ACCEPT_QOD_FALLBACK",
  START_HLS: "START_HLS",
  HLS_SUCCESS: "HLS_SUCCESS",
  HLS_FAILURE: "HLS_FAILURE",
  START_RECORDING: "START_RECORDING",
  RECORDING_PROGRESS: "RECORDING_PROGRESS",
  RECORDING_SUCCESS: "RECORDING_SUCCESS",
  RECORDING_FAILURE: "RECORDING_FAILURE",
  START_ARCHIVE: "START_ARCHIVE",
  ARCHIVE_SUCCESS: "ARCHIVE_SUCCESS",
  ARCHIVE_FAILURE: "ARCHIVE_FAILURE",
  START_UPLOAD: "START_UPLOAD",
  UPLOAD_PROGRESS: "UPLOAD_PROGRESS",
  UPLOAD_ACCEPTED: "UPLOAD_ACCEPTED",
  UPLOAD_FAILURE: "UPLOAD_FAILURE",
  INFERENCE_PROGRESS: "INFERENCE_PROGRESS",
  INFERENCE_SUCCESS: "INFERENCE_SUCCESS",
  INFERENCE_FAILURE: "INFERENCE_FAILURE",
  RESET: "RESET"
});

export function createInitialWorkflow() {
  return {
    version: WORKFLOW_VERSION,
    flowId: null,
    correlationId: null,
    verification: {
      status: VerificationStatus.IDLE,
      verified: false,
      msisdn: "",
      maskedMsisdn: "",
      error: null,
      completedAt: null
    },
    qod: {
      status: QodStatus.LOCKED,
      sessionId: null,
      qosStatus: null,
      duration: null,
      profile: "teknofest2026",
      error: null,
      fallbackAccepted: false
    },
    hls: {
      status: HlsStatus.LOCKED,
      quality: null,
      url: null,
      width: null,
      height: null,
      bandwidth: null,
      segmentCount: null,
      error: null
    },
    recovery: {
      qodReauthPending: false,
      qodRetryCount: 0
    },
    recording: {
      status: RecordingStatus.LOCKED,
      jobId: null,
      progress: 0,
      phase: null,
      quality: "auto",
      selectedQuality: null,
      fileName: null,
      fileSizeBytes: null,
      fileUri: null,
      sha256: null,
      durationSeconds: null,
      outputHeight: null,
      outputWidth: null,
      segmentCount: null,
      selectedBandwidth: null,
      selectedHeight: null,
      selectedWidth: null,
      audioPresent: null,
      audioVideoDurationDeltaSeconds: null,
      elapsedSeconds: null,
      observedInBackground: false,
      completedWithinDeadline: null,
      downloadUrl: null,
      error: null
    },
    archive: {
      status: ArchiveStatus.LOCKED,
      fileName: null,
      fileSizeBytes: null,
      fileUri: null,
      sha256: null,
      sharedAt: null,
      error: null
    },
    upload: {
      status: UploadStatus.LOCKED,
      uploadId: null,
      progress: 0,
      error: null
    },
    inference: {
      status: InferenceStatus.LOCKED,
      jobId: null,
      progress: 0,
      error: null
    },
    result: null,
    updatedAt: null
  };
}

function withTimestamp(state, action, patch) {
  return {
    ...state,
    ...patch,
    updatedAt: action.at || new Date().toISOString()
  };
}

export function workflowReducer(state, action) {
  switch (action.type) {
    case WorkflowAction.START_VERIFICATION:
      return withTimestamp(createInitialWorkflow(), action, {
        flowId: action.flowId,
        correlationId: action.correlationId,
        verification: {
          ...createInitialWorkflow().verification,
          status: VerificationStatus.PENDING,
          msisdn: action.msisdn
        }
      });

    case WorkflowAction.START_REAUTHENTICATION:
      return withTimestamp(state, action, {
        verification: {
          ...state.verification,
          status: VerificationStatus.PENDING,
          verified: false,
          error: null
        },
        qod: {
          ...state.qod,
          status: QodStatus.PENDING,
          error: null
        },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED },
        recovery: {
          qodReauthPending: true,
          qodRetryCount: 1
        }
      });

    case WorkflowAction.VERIFICATION_SUCCESS:
      return withTimestamp(state, action, {
        flowId: action.flowId || state.flowId,
        correlationId: action.correlationId || state.correlationId,
        verification: {
          ...state.verification,
          status: VerificationStatus.VERIFIED,
          verified: true,
          msisdn: action.msisdn || state.verification.msisdn,
          maskedMsisdn: action.maskedMsisdn || state.verification.maskedMsisdn,
          error: null,
          completedAt: action.at || new Date().toISOString()
        },
        qod: {
          ...state.qod,
          status: state.qod.status === QodStatus.LOCKED ? QodStatus.IDLE : state.qod.status
        }
      });

    case WorkflowAction.VERIFICATION_FAILURE:
      return withTimestamp(state, action, {
        verification: {
          ...state.verification,
          status: VerificationStatus.FAILED,
          verified: false,
          error: action.error || "Numara doğrulanamadı."
        },
        qod: { ...state.qod, status: QodStatus.LOCKED },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED },
        archive: { ...state.archive, status: ArchiveStatus.LOCKED },
        upload: { ...state.upload, status: UploadStatus.LOCKED },
        inference: { ...state.inference, status: InferenceStatus.LOCKED },
        recovery: { qodReauthPending: false, qodRetryCount: 0 }
      });

    case WorkflowAction.START_QOD:
      return withTimestamp(state, action, {
        qod: {
          ...state.qod,
          status: QodStatus.PENDING,
          sessionId: null,
          qosStatus: null,
          duration: action.duration,
          error: null,
          fallbackAccepted: false
        },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED },
        recovery: action.reauthRetry
          ? { ...state.recovery, qodReauthPending: false }
          : { qodReauthPending: false, qodRetryCount: 0 }
      });

    case WorkflowAction.QOD_REAUTH_REQUIRED:
      return withTimestamp(state, action, {
        verification: {
          ...state.verification,
          status: VerificationStatus.PENDING,
          verified: false,
          error: null
        },
        qod: {
          ...state.qod,
          status: QodStatus.PENDING,
          error: null,
          fallbackAccepted: false
        },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED },
        recovery: { qodReauthPending: true, qodRetryCount: 1 }
      });

    case WorkflowAction.QOD_SUCCESS:
      return withTimestamp(state, action, {
        qod: {
          ...state.qod,
          status: QodStatus.ACTIVE,
          sessionId: action.sessionId,
          qosStatus: action.qosStatus || "REQUESTED",
          duration: action.duration || state.qod.duration,
          profile: action.profile || "teknofest2026",
          error: null,
          fallbackAccepted: false
        },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED },
        recovery: { qodReauthPending: false, qodRetryCount: 0 }
      });

    case WorkflowAction.QOD_FAILURE:
      return withTimestamp(state, action, {
        qod: {
          ...state.qod,
          status: QodStatus.FAILED,
          sessionId: null,
          qosStatus: "FAILED",
          error: action.error || "QoD oturumu oluşturulamadı.",
          fallbackAccepted: false
        },
        hls: { ...createInitialWorkflow().hls },
        recording: { ...state.recording, status: RecordingStatus.LOCKED, selectedQuality: "240p" },
        recovery: { qodReauthPending: false, qodRetryCount: 0 }
      });

    case WorkflowAction.ACCEPT_QOD_FALLBACK:
      return withTimestamp(state, action, {
        qod: { ...state.qod, fallbackAccepted: true },
        hls: { ...createInitialWorkflow().hls }
      });

    case WorkflowAction.START_HLS:
      return withTimestamp(state, action, {
        hls: {
          ...createInitialWorkflow().hls,
          status: HlsStatus.RESOLVING,
          quality: action.quality
        },
        recording: { ...state.recording, status: RecordingStatus.LOCKED }
      });

    case WorkflowAction.HLS_SUCCESS:
      return withTimestamp(state, action, {
        hls: {
          status: HlsStatus.READY,
          quality: action.quality,
          url: action.url,
          width: action.width,
          height: action.height,
          bandwidth: action.bandwidth,
          segmentCount: action.segmentCount,
          error: null
        },
        recording: {
          ...state.recording,
          status: [RecordingStatus.LOCKED, RecordingStatus.FAILED].includes(state.recording.status)
            ? RecordingStatus.IDLE
            : state.recording.status,
          selectedQuality: action.quality
        }
      });

    case WorkflowAction.HLS_FAILURE:
      return withTimestamp(state, action, {
        qod: state.qod.status === QodStatus.FAILED
          ? { ...state.qod, fallbackAccepted: false }
          : state.qod,
        hls: {
          ...state.hls,
          status: HlsStatus.FAILED,
          error: action.error || "HLS varyantı hazırlanamadı."
        },
        recording: { ...state.recording, status: RecordingStatus.LOCKED }
      });

    case WorkflowAction.START_RECORDING:
      return withTimestamp(state, action, {
        recording: {
          ...state.recording,
          status: RecordingStatus.RECORDING,
          jobId: action.jobId,
          progress: 0,
          phase: "CAPTURING",
          quality: action.quality,
          selectedQuality: action.selectedQuality,
          fileName: null,
          fileSizeBytes: null,
          fileUri: null,
          sha256: null,
          durationSeconds: null,
          outputHeight: null,
          outputWidth: null,
          segmentCount: null,
          selectedBandwidth: null,
          selectedHeight: null,
          selectedWidth: null,
          audioPresent: null,
          audioVideoDurationDeltaSeconds: null,
          elapsedSeconds: null,
          observedInBackground: false,
          completedWithinDeadline: null,
          downloadUrl: null,
          error: null
        },
        archive: { ...state.archive, status: ArchiveStatus.LOCKED }
      });

    case WorkflowAction.RECORDING_PROGRESS:
      return withTimestamp(state, action, {
        recording: {
          ...state.recording,
          progress: Math.max(0, Math.min(100, Number(action.progress) || 0)),
          phase: action.phase || state.recording.phase
        }
      });

    case WorkflowAction.RECORDING_SUCCESS:
      return withTimestamp(state, action, {
        recording: {
          ...state.recording,
          status: RecordingStatus.READY,
          progress: 100,
          phase: "READY",
          fileName: action.fileName || "video.mp4",
          fileSizeBytes: action.fileSizeBytes || null,
          fileUri: action.fileUri || null,
          sha256: action.sha256 || null,
          durationSeconds: action.durationSeconds || null,
          outputHeight: action.outputHeight || null,
          outputWidth: action.outputWidth || null,
          segmentCount: action.segmentCount || null,
          selectedBandwidth: action.selectedBandwidth || null,
          selectedHeight: action.selectedHeight || null,
          selectedWidth: action.selectedWidth || null,
          audioPresent: action.audioPresent ?? null,
          audioVideoDurationDeltaSeconds: action.audioVideoDurationDeltaSeconds ?? null,
          elapsedSeconds: action.elapsedSeconds || null,
          observedInBackground: Boolean(action.observedInBackground),
          completedWithinDeadline: action.completedWithinDeadline ?? null,
          downloadUrl: action.downloadUrl || state.recording.downloadUrl,
          error: null
        },
        archive: {
          ...state.archive,
          status: ArchiveStatus.IDLE,
          error: null
        },
        upload: {
          ...state.upload,
          status: state.upload.status === UploadStatus.LOCKED ? UploadStatus.IDLE : state.upload.status
        }
      });

    case WorkflowAction.START_ARCHIVE:
      return withTimestamp(state, action, {
        archive: {
          ...state.archive,
          status: ArchiveStatus.PREPARING,
          error: null
        }
      });

    case WorkflowAction.ARCHIVE_SUCCESS:
      return withTimestamp(state, action, {
        archive: {
          ...state.archive,
          status: ArchiveStatus.READY,
          fileName: action.fileName || "video.zip",
          fileSizeBytes: action.fileSizeBytes || null,
          fileUri: action.fileUri || null,
          sha256: action.sha256 || state.recording.sha256 || null,
          sharedAt: action.sharedAt || new Date().toISOString(),
          error: null
        }
      });

    case WorkflowAction.ARCHIVE_FAILURE:
      return withTimestamp(state, action, {
        archive: {
          ...state.archive,
          status: ArchiveStatus.FAILED,
          error: action.error || "Lifebox arşivi hazırlanamadı."
        }
      });

    case WorkflowAction.RECORDING_FAILURE:
      return withTimestamp(state, action, {
        recording: {
          ...state.recording,
          status: RecordingStatus.FAILED,
          error: action.error || "HLS kaydı tamamlanamadı."
        }
      });

    case WorkflowAction.START_UPLOAD:
      return withTimestamp(state, action, {
        upload: {
          ...state.upload,
          status: UploadStatus.UPLOADING,
          progress: 0,
          error: null
        }
      });

    case WorkflowAction.UPLOAD_PROGRESS:
      return withTimestamp(state, action, {
        upload: {
          ...state.upload,
          progress: Math.max(0, Math.min(100, Number(action.progress) || 0))
        }
      });

    case WorkflowAction.UPLOAD_ACCEPTED:
      return withTimestamp(state, action, {
        upload: {
          ...state.upload,
          status: UploadStatus.READY,
          uploadId: action.uploadId,
          progress: 100,
          error: null
        },
        inference: {
          ...state.inference,
          status: InferenceStatus.PROCESSING,
          jobId: action.jobId,
          progress: 0,
          error: null
        }
      });

    case WorkflowAction.UPLOAD_FAILURE:
      return withTimestamp(state, action, {
        upload: {
          ...state.upload,
          status: UploadStatus.FAILED,
          error: action.error || "Video backend'e yüklenemedi."
        }
      });

    case WorkflowAction.INFERENCE_PROGRESS:
      return withTimestamp(state, action, {
        inference: {
          ...state.inference,
          status: InferenceStatus.PROCESSING,
          progress: Math.max(0, Math.min(100, Number(action.progress) || 0)),
          error: null
        }
      });

    case WorkflowAction.INFERENCE_SUCCESS:
      return withTimestamp(state, action, {
        inference: {
          ...state.inference,
          status: InferenceStatus.COMPLETED,
          progress: 100,
          error: null
        },
        result: action.result
      });

    case WorkflowAction.INFERENCE_FAILURE:
      return withTimestamp(state, action, {
        inference: {
          ...state.inference,
          status: InferenceStatus.FAILED,
          error: action.error || "Inference tamamlanamadı."
        }
      });

    case WorkflowAction.RESET:
      return createInitialWorkflow();

    default:
      return state;
  }
}

export function getCapabilities(state) {
  const verified = state.verification.status === VerificationStatus.VERIFIED && state.verification.verified;
  const hlsReady = state.hls?.status === HlsStatus.READY;
  const qodAllowsRecording = state.qod.status === QodStatus.ACTIVE
    || (state.qod.status === QodStatus.FAILED && state.qod.fallbackAccepted);
  return {
    isVerified: verified,
    canStartVerification: state.verification.status !== VerificationStatus.PENDING,
    canStartQod: verified
      && [QodStatus.IDLE, QodStatus.FAILED].includes(state.qod.status)
      && [RecordingStatus.LOCKED, RecordingStatus.IDLE, RecordingStatus.FAILED].includes(state.recording.status),
    canAcceptQodFallback: verified
      && state.qod.status === QodStatus.FAILED
      && !state.qod.fallbackAccepted
      && state.hls?.status !== HlsStatus.RESOLVING,
    canStartRecording: verified
      && qodAllowsRecording
      && hlsReady
      && [RecordingStatus.IDLE, RecordingStatus.FAILED].includes(state.recording.status),
    canUpload: state.recording.status === RecordingStatus.READY
      && [UploadStatus.IDLE, UploadStatus.READY, UploadStatus.FAILED].includes(state.upload.status),
    canPrepareArchive: state.recording.status === RecordingStatus.READY
      && [ArchiveStatus.IDLE, ArchiveStatus.FAILED].includes(state.archive.status),
    canShareArchive: state.archive.status === ArchiveStatus.READY,
    canRefreshInference: [InferenceStatus.PROCESSING, InferenceStatus.FAILED].includes(state.inference.status),
    hasResult: state.inference.status === InferenceStatus.COMPLETED && Boolean(state.result)
  };
}

function mapStep(status, complete, active, failed) {
  if (complete.includes(status)) return "complete";
  if (failed.includes(status)) return "failed";
  if (active.includes(status)) return "active";
  return "locked";
}

export function getFlowSteps(state) {
  const verification = mapStep(
    state.verification.status,
    [VerificationStatus.VERIFIED],
    [VerificationStatus.IDLE, VerificationStatus.PENDING],
    [VerificationStatus.FAILED]
  );
  const qod = state.qod.status === QodStatus.FAILED
    ? state.qod.fallbackAccepted ? "skipped" : "failed"
    : mapStep(state.qod.status, [QodStatus.ACTIVE], [QodStatus.IDLE, QodStatus.PENDING], []);
  const recording = mapStep(
    state.recording.status,
    [RecordingStatus.READY],
    [RecordingStatus.IDLE, RecordingStatus.RECORDING],
    [RecordingStatus.FAILED]
  );
  const upload = mapStep(state.upload.status, [UploadStatus.READY], [UploadStatus.IDLE, UploadStatus.UPLOADING], [UploadStatus.FAILED]);
  const inference = mapStep(
    state.inference.status,
    [InferenceStatus.COMPLETED],
    [InferenceStatus.IDLE, InferenceStatus.PROCESSING],
    [InferenceStatus.FAILED]
  );
  const result = state.result ? "complete" : state.inference.status === InferenceStatus.COMPLETED ? "active" : "locked";
  return { verification, qod, recording, upload, inference, result };
}
