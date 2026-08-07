import { getConfig } from "../config.js";
import { getFinalService } from "../services/final-service.js";
import { createId } from "./ids.js";
import { WorkflowRepository } from "./repository.js";
import { normalizeFinalResult } from "./result-model.js";
import {
  InferenceStatus,
  RecordingStatus,
  VerificationStatus,
  WorkflowAction,
  createInitialWorkflow,
  getCapabilities,
  workflowReducer
} from "./state-machine.js";
import { TraceRepository } from "./traces.js";
import { maskMsisdn } from "./validation.js";

function errorMessage(error, fallback) {
  return error?.message || fallback;
}

function isAbortError(error) {
  return error?.name === "AbortError";
}

function normalizeStatus(value) {
  return String(value || "").toUpperCase();
}

function qodValidationError(message, response) {
  const error = new Error(message);
  error.code = "QOD_RESPONSE_INVALID";
  error.qodSessionId = String(response?.sessionId || "").trim() || null;
  return error;
}

export function validateQodResponse(response, { requireProviderStatus = false } = {}) {
  const sessionId = String(response?.sessionId || "").trim();
  if (!sessionId) {
    throw qodValidationError("QoD yanıtında sessionId bulunamadı.", response);
  }
  const qosStatus = normalizeStatus(response.qosStatus);
  if (qosStatus !== "REQUESTED") {
    throw qodValidationError(`QoD qosStatus REQUESTED değil (${qosStatus || "boş"}).`, response);
  }
  if (requireProviderStatus && Number(response.providerHttpStatus) !== 201) {
    throw qodValidationError("QoD yanıtı Open Gateway HTTP 201 kanıtını içermiyor.", response);
  }
  if (requireProviderStatus && String(response.qosProfile || "") !== "teknofest2026") {
    throw qodValidationError("QoD yanıtındaki qosProfile teknofest2026 değil.", response);
  }
  if (requireProviderStatus && !(Number(response.duration) > 0)) {
    throw qodValidationError("QoD yanıtında geçerli duration bulunmuyor.", response);
  }
  return {
    duration: Number(response.duration) > 0 ? Number(response.duration) : null,
    profile: response.qosProfile || "teknofest2026",
    providerHttpStatus: requireProviderStatus ? 201 : Number(response.providerHttpStatus) || null,
    qosStatus,
    sessionId
  };
}

function wait(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(resolve, milliseconds);
    signal?.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("İşlem iptal edildi.", "AbortError"));
    }, { once: true });
  });
}

export class WorkflowController {
  constructor(options = {}) {
    this.config = options.config || getConfig();
    this.service = options.service || getFinalService(this.config);
    this.repository = options.repository || new WorkflowRepository();
    this.traces = options.traces || new TraceRepository();
    this.state = this.repository.load();
    this.subscribers = new Set();
    this.operationVersion = 0;
    this.abortController = new AbortController();
    this.resumePromise = null;
  }

  getState() {
    return this.state;
  }

  getTraces() {
    return this.traces.all();
  }

  subscribeTraces(subscriber) {
    return this.traces.subscribe(subscriber);
  }

  subscribe(subscriber, { immediate = true } = {}) {
    this.subscribers.add(subscriber);
    if (immediate) subscriber(this.state);
    return () => this.subscribers.delete(subscriber);
  }

  dispatch(action) {
    this.state = workflowReducer(this.state, action);
    this.repository.save(this.state);
    this.subscribers.forEach((subscriber) => subscriber(this.state));
    return this.state;
  }

  addTrace(entry) {
    return this.traces.add({
      flowId: this.state.flowId,
      correlationId: this.state.correlationId,
      ...entry
    });
  }

  createContext(extra = {}) {
    return {
      flowId: this.state.flowId,
      correlationId: this.state.correlationId,
      requestId: createId("req"),
      signal: this.abortController.signal,
      ...extra
    };
  }

  beginOperation() {
    this.operationVersion += 1;
    this.abortController.abort();
    this.abortController = new AbortController();
    return this.operationVersion;
  }

  isCurrent(version) {
    return version === this.operationVersion && !this.abortController.signal.aborted;
  }

  async init() {
    if (this.config.mode === "live") await this.restoreLiveSession();
    this.resumePending();
    return this.state;
  }

  async restoreLiveSession() {
    const params = new URLSearchParams(window.location.search);
    const callbackExpected = params.get("auth") === "callback";
    const hadClientSession = this.state.verification.status === VerificationStatus.VERIFIED
      || this.state.verification.status === VerificationStatus.PENDING;

    try {
      const session = await this.service.getSession(this.createContext());
      const verified = Boolean(
        session?.devicePhoneNumberVerified
        ?? session?.verified
        ?? session?.verification?.devicePhoneNumberVerified
      );
      if (session?.authenticated && verified) {
        const flowId = session.flowId || this.state.flowId || createId("flow");
        const correlationId = session.correlationId || this.state.correlationId || createId("corr");
        this.dispatch({
          type: WorkflowAction.VERIFICATION_SUCCESS,
          flowId,
          correlationId,
          msisdn: session.phoneNumber || this.state.verification.msisdn,
          maskedMsisdn: session.maskedMsisdn || maskMsisdn(session.phoneNumber || this.state.verification.msisdn),
          at: new Date().toISOString()
        });
        if (callbackExpected) {
          this.addTrace({
            stage: "verification",
            event: "Number Verification tamamlandı",
            message: "Backend oturumu devicePhoneNumberVerified: true ile doğrulandı.",
            tone: "success",
            endpoint: "GET /session",
            httpStatus: 200
          });
        }
      } else if (callbackExpected || hadClientSession) {
        this.dispatch({
          type: WorkflowAction.VERIFICATION_FAILURE,
          error: callbackExpected ? "Open Gateway doğrulaması başarısız oldu." : "Doğrulanmış backend oturumu sona erdi."
        });
      }
    } catch (error) {
      if (callbackExpected || hadClientSession) {
        this.dispatch({ type: WorkflowAction.VERIFICATION_FAILURE, error: errorMessage(error, "Backend oturumu doğrulanamadı.") });
        this.addTrace({
          stage: "verification",
          event: "Oturum kontrolü başarısız",
          message: errorMessage(error, "Backend oturumu doğrulanamadı."),
          tone: "danger",
          endpoint: "GET /session",
          httpStatus: error.status || null
        });
      }
    } finally {
      if (callbackExpected) {
        const cleanUrl = new URL(window.location.href);
        ["auth", "verified", "error"].forEach((key) => cleanUrl.searchParams.delete(key));
        window.history.replaceState({}, document.title, `${cleanUrl.pathname}${cleanUrl.search}${cleanUrl.hash}`);
      }
    }
  }

  async verifyNumber(msisdn) {
    const version = this.beginOperation();
    const flowId = createId("flow");
    const correlationId = createId("corr");
    this.dispatch({ type: WorkflowAction.START_VERIFICATION, msisdn, flowId, correlationId });
    this.addTrace({
      stage: "verification",
      event: "Number Verification başlatıldı",
      message: "OIDC Authorization Code akışı hücresel ağ üzerinden başlatılıyor.",
      tone: "primary",
      endpoint: "POST /auth/number-verification"
    });

    try {
      const result = await this.service.verifyNumber({ msisdn, flowId, correlationId, signal: this.abortController.signal });
      if (!this.isCurrent(version)) return this.state;
      if (result?.redirecting) {
        this.addTrace({
          stage: "verification",
          event: "Open Gateway yönlendirmesi",
          message: "Yetkilendirme isteği backend üzerinden Open Gateway'e yönlendirildi.",
          tone: "primary",
          endpoint: "GET /oauth2/authorize",
          httpStatus: 302
        });
        return this.state;
      }

      const verified = normalizeStatus(result?.status) === "COMPLETED" && Boolean(result?.devicePhoneNumberVerified);
      if (!verified) {
        this.dispatch({ type: WorkflowAction.VERIFICATION_FAILURE, error: "Numara bu cihazın mobil hattıyla eşleşmedi." });
        this.addTrace({
          stage: "verification",
          event: "Number Verification reddedildi",
          message: "devicePhoneNumberVerified: false",
          tone: "danger",
          endpoint: "POST /number-verification/v1/verify",
          httpStatus: 200
        });
        return this.state;
      }

      this.dispatch({
        type: WorkflowAction.VERIFICATION_SUCCESS,
        flowId,
        correlationId,
        msisdn,
        maskedMsisdn: result.maskedMsisdn || maskMsisdn(msisdn)
      });
      this.addTrace({
        stage: "verification",
        event: "Number Verification tamamlandı",
        message: "COMPLETED · devicePhoneNumberVerified: true",
        tone: "success",
        endpoint: "POST /number-verification/v1/verify",
        httpStatus: 200
      });
      return this.state;
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "Number Verification tamamlanamadı.");
      this.dispatch({ type: WorkflowAction.VERIFICATION_FAILURE, error: message });
      this.addTrace({
        stage: "verification",
        event: "Number Verification hatası",
        message,
        tone: "danger",
        endpoint: "POST /auth/number-verification",
        httpStatus: error.status || null
      });
      return this.state;
    }
  }

  async startQod() {
    if (!getCapabilities(this.state).canStartQod) return this.state;
    const version = this.beginOperation();
    const duration = this.config.qodDurationSeconds;
    this.dispatch({ type: WorkflowAction.START_QOD, duration });
    this.addTrace({
      stage: "qod",
      event: "QoD Session isteği",
      message: `duration=${duration} · qosProfile=teknofest2026 · ipv4Address=0.0.0.0/0`,
      tone: "primary",
      endpoint: "POST /qod/sessions"
    });

    try {
      const response = await this.service.createQodSession(this.createContext({ duration }));
      if (!this.isCurrent(version)) return this.state;
      const validated = validateQodResponse(response, { requireProviderStatus: this.config.mode === "live" });
      this.dispatch({
        type: WorkflowAction.QOD_SUCCESS,
        sessionId: validated.sessionId,
        qosStatus: validated.qosStatus,
        duration: validated.duration || duration,
        profile: validated.profile
      });
      this.addTrace({
        stage: "qod",
        event: "QoD Session oluşturuldu",
        message: `qosStatus=${validated.qosStatus} · providerHttpStatus=${validated.providerHttpStatus || 201}`,
        tone: "success",
        endpoint: "POST /quality-on-demand/v1/sessions",
        httpStatus: 201,
        referenceId: validated.sessionId
      });
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      if (error?.qodSessionId) await this.cleanupQodSession(error.qodSessionId);
      if (!this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "QoD oturumu oluşturulamadı.");
      this.dispatch({ type: WorkflowAction.QOD_FAILURE, error: message });
      this.addTrace({
        stage: "qod",
        event: "QoD başarısız · streaming açık",
        message: `${message} Düşük kalite 240p ile devam edilebilir.`,
        tone: "warning",
        endpoint: "POST /qod/sessions",
        httpStatus: error.status || null
      });
    }
    return this.state;
  }

  async cleanupQodSession(sessionId) {
    if (!sessionId || typeof this.service.deleteQodSession !== "function") return false;
    try {
      await this.service.deleteQodSession(this.createContext({ sessionId }));
      return true;
    } catch (error) {
      if (!isAbortError(error)) {
        this.addTrace({
          stage: "qod",
          event: "QoD oturumu temizlenemedi",
          message: errorMessage(error, "QoD oturumu backend üzerinden kapatılamadı."),
          tone: "warning",
          endpoint: "DELETE /qod/sessions/:id",
          httpStatus: error.status || null,
          referenceId: sessionId
        });
      }
      return false;
    }
  }

  async cleanupNativeRun(recordingJobId) {
    if (!recordingJobId || typeof this.service.cleanupRun !== "function") return false;
    try {
      await this.service.cleanupRun(this.createContext({ recordingJobId }));
      return true;
    } catch (error) {
      if (!isAbortError(error)) {
        this.addTrace({
          stage: "recording",
          event: "Yerel kayıt temizlenemedi",
          message: errorMessage(error, "Eski MP4/ZIP dosyaları cihazdan temizlenemedi."),
          tone: "warning",
          endpoint: "NATIVE CLEANUP_RUN",
          referenceId: recordingJobId
        });
      }
      return false;
    }
  }

  async startRecording(quality = "auto") {
    if (!getCapabilities(this.state).canStartRecording) return this.state;
    const version = this.beginOperation();
    const selectedQuality = quality === "auto"
      ? (this.state.qod.status === "active" ? "1080p" : "240p")
      : (this.state.qod.status === "failed" && quality === "1080p" ? "240p" : quality);

    this.dispatch({ type: WorkflowAction.START_RECORDING, jobId: null, quality, selectedQuality });
    this.addTrace({
      stage: "recording",
      event: "HLS kaydı başlatılıyor",
      message: `ABR stratejisi=${quality} · seçilen kalite=${selectedQuality} · süre=${this.config.recordingDurationSeconds} sn`,
      tone: "primary",
      endpoint: "NATIVE RECORD_HLS"
    });

    try {
      const response = await this.service.startRecording(this.createContext({
        quality: selectedQuality,
        hlsUrl: this.config.hlsUrl,
        durationSeconds: this.config.recordingDurationSeconds,
        deadlineSeconds: this.config.recordingDeadlineSeconds
      }));
      if (!this.isCurrent(version)) return this.state;
      if (!response?.jobId) throw new Error("Kayıt yanıtında jobId bulunamadı.");
      this.dispatch({ type: WorkflowAction.START_RECORDING, jobId: response.jobId, quality, selectedQuality });
      const responseStatus = normalizeStatus(response.status || response.phase);
      if (["READY", "DONE", "COMPLETED"].includes(responseStatus)) {
        this.completeRecording(response, response.jobId);
      } else {
        await this.pollRecording(response.jobId, version);
      }
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "HLS kaydı tamamlanamadı.");
      this.dispatch({ type: WorkflowAction.RECORDING_FAILURE, error: message });
      this.addTrace({
        stage: "recording",
        event: "HLS kaydı başarısız",
        message,
        tone: "danger",
        endpoint: "NATIVE GET_RECORDING_STATUS",
        httpStatus: error.status || null,
        referenceId: this.state.recording.jobId
      });
    }
    return this.state;
  }

  async pollRecording(jobId, version) {
    while (this.isCurrent(version)) {
      const response = await this.service.getRecording(jobId, this.createContext());
      if (!this.isCurrent(version)) return;
      const status = normalizeStatus(response?.status || response?.phase);
      if (status === "FAILED") throw new Error(response?.message || "Kayıt işi başarısız oldu.");
      this.dispatch({
        type: WorkflowAction.RECORDING_PROGRESS,
        progress: response?.progress,
        phase: response?.phase || status
      });
      if (status === "READY" || status === "DONE" || status === "COMPLETED") {
        this.completeRecording(response, jobId);
        return;
      }
      await wait(this.config.pollIntervalMs, this.abortController.signal);
    }
  }

  completeRecording(response, jobId) {
    if (this.config.mode !== "mock") {
      if (!response.fileUri) throw new Error("Native kayıt yanıtında video.mp4 dosya URI'si yok.");
      if (!Number.isFinite(Number(response.fileSizeBytes)) || Number(response.fileSizeBytes) <= 0) {
        throw new Error("Native kayıt yanıtında geçerli MP4 dosya boyutu yok.");
      }
      if (!/^[a-f0-9]{64}$/i.test(String(response.sha256 || ""))) {
        throw new Error("Native kayıt yanıtında geçerli SHA-256 yok.");
      }
      if (response.completedWithinDeadline !== true) {
        throw new Error("Mobil kayıt 5 dakikalık tamamlama sınırını aştı.");
      }
      const expectedHeight = this.state.recording.selectedQuality === "1080p" ? 1080 : 240;
      if (Number(response.selectedHeight) !== expectedHeight || Number(response.outputHeight) !== expectedHeight) {
        throw new Error(
          `Native kayıt ${expectedHeight}p yerine seçili=${Number(response.selectedHeight) || "?"}p, MP4=${Number(response.outputHeight) || "?"}p üretti.`
        );
      }
    }
    this.dispatch({
      type: WorkflowAction.RECORDING_SUCCESS,
      fileName: response.fileName || "video.mp4",
      fileSizeBytes: response.fileSizeBytes,
      fileUri: response.fileUri,
      sha256: response.sha256,
      durationSeconds: response.durationSeconds || this.config.recordingDurationSeconds,
      outputHeight: response.outputHeight,
      outputWidth: response.outputWidth,
      segmentCount: response.segmentCount,
      selectedBandwidth: response.selectedBandwidth,
      selectedHeight: response.selectedHeight,
      selectedWidth: response.selectedWidth,
      completedWithinDeadline: response.completedWithinDeadline ?? true,
      downloadUrl: response.downloadUrl
    });
    this.addTrace({
      stage: "recording",
      event: "Mobil kayıt MP4'e dönüştürüldü",
      message: `${response.fileName || "video.mp4"} · ${response.outputWidth || "?"}×${response.outputHeight || "?"} · ${response.segmentCount || "tüm"} segment · 5 dakika sınırı içinde`,
      tone: "success",
      endpoint: "NATIVE RECORD_HLS",
      referenceId: jobId
    });
  }

  async prepareAndShareArchive() {
    const capabilities = getCapabilities(this.state);
    if (!capabilities.canPrepareArchive && !capabilities.canShareArchive) return this.state;
    const version = this.beginOperation();
    if (capabilities.canShareArchive) {
      try {
        await this.service.shareArchive(this.createContext({ archive: this.state.archive }));
        if (this.isCurrent(version)) {
          this.addTrace({
            stage: "archive",
            event: "Lifebox paylaşımı yeniden açıldı",
            message: `${this.state.archive.fileName || "video.zip"} cihaz paylaşım menüsüne aktarıldı.`,
            tone: "success",
            endpoint: "NATIVE SHARE_ARCHIVE",
            referenceId: this.state.archive.sha256
          });
        }
      } catch (error) {
        if (!isAbortError(error) && this.isCurrent(version)) {
          this.addTrace({
            stage: "archive",
            event: "Paylaşım menüsü açılamadı",
            message: errorMessage(error, "Lifebox paylaşımı açılamadı."),
            tone: "warning",
            endpoint: "NATIVE SHARE_ARCHIVE"
          });
        }
      }
      return this.state;
    }
    this.dispatch({ type: WorkflowAction.START_ARCHIVE });
    this.addTrace({
      stage: "archive",
      event: "Lifebox arşivi hazırlanıyor",
      message: "video.mp4 yeniden kodlanmadan video.zip içine alınıyor.",
      tone: "primary",
      endpoint: "NATIVE PREPARE_LIFEBOX_ARCHIVE",
      referenceId: this.state.recording.jobId
    });

    try {
      const archive = await this.service.prepareLifeboxArchive(this.createContext({ recording: this.state.recording }));
      if (!this.isCurrent(version)) return this.state;
      if (!archive?.fileName) throw new Error("Arşiv yanıtında dosya adı bulunamadı.");
      await this.service.shareArchive(this.createContext({ archive }));
      if (!this.isCurrent(version)) return this.state;
      this.dispatch({
        type: WorkflowAction.ARCHIVE_SUCCESS,
        ...archive,
        sharedAt: new Date().toISOString()
      });
      this.addTrace({
        stage: "archive",
        event: "Lifebox paylaşımı açıldı",
        message: `${archive.fileName} · MP4 kalite ve dosya bütünlüğü korunuyor.`,
        tone: "success",
        endpoint: "NATIVE SHARE_ARCHIVE",
        referenceId: archive.sha256 || this.state.recording.sha256
      });
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "Lifebox arşivi hazırlanamadı.");
      this.dispatch({ type: WorkflowAction.ARCHIVE_FAILURE, error: message });
      this.addTrace({
        stage: "archive",
        event: "Lifebox arşivi başarısız",
        message,
        tone: "danger",
        endpoint: "NATIVE PREPARE_LIFEBOX_ARCHIVE"
      });
    }
    return this.state;
  }

  async uploadAndStartInference() {
    if (!getCapabilities(this.state).canUpload) return this.state;
    const version = this.beginOperation();
    const recordingId = this.state.recording.jobId;
    let inferenceJobId = null;
    this.dispatch({ type: WorkflowAction.START_UPLOAD });
    this.addTrace({
      stage: "upload",
      event: "video.mp4 backend'e yükleniyor",
      message: "Mobil video.mp4 dosyası yükleniyor; 202 yanıtı AI işini otomatik tetikleyecek.",
      tone: "primary",
      endpoint: "POST /uploads",
      referenceId: recordingId
    });

    try {
      const response = await this.service.uploadRecording(this.createContext({
        recordingId,
        recording: this.state.recording,
        onProgress: (progress) => {
          if (this.isCurrent(version)) this.dispatch({ type: WorkflowAction.UPLOAD_PROGRESS, progress });
        }
      }));
      if (!this.isCurrent(version)) return this.state;
      if (!response?.uploadId || !response?.jobId) throw new Error("202 yanıtında uploadId veya jobId bulunamadı.");
      inferenceJobId = response.jobId;
      this.dispatch({ type: WorkflowAction.UPLOAD_ACCEPTED, uploadId: response.uploadId, jobId: response.jobId });
      this.addTrace({
        stage: "upload",
        event: "Yükleme kabul edildi",
        message: "202 Accepted · Aynı final Docker imajında AI inference otomatik başlatıldı.",
        tone: "success",
        endpoint: "POST /uploads",
        httpStatus: 202,
        referenceId: response.uploadId
      });
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "Video backend'e yüklenemedi.");
      this.dispatch({ type: WorkflowAction.UPLOAD_FAILURE, error: message });
      this.addTrace({
        stage: "upload",
        event: "Backend yüklemesi başarısız",
        message,
        tone: "danger",
        endpoint: "POST /uploads",
        httpStatus: error.status || null,
        referenceId: recordingId
      });
      return this.state;
    }

    try {
      await this.pollInference(inferenceJobId, version);
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "AI işi tamamlanamadı.");
      this.dispatch({ type: WorkflowAction.INFERENCE_FAILURE, error: message });
      this.addTrace({
        stage: "inference",
        event: "AI işi başarısız",
        message,
        tone: "danger",
        endpoint: "GET /ai/jobs/:id",
        httpStatus: error.status || null,
        referenceId: inferenceJobId
      });
    }
    return this.state;
  }

  async pollInference(jobId, version) {
    while (this.isCurrent(version)) {
      const response = await this.service.getInference(jobId, this.createContext());
      if (!this.isCurrent(version)) return;
      const status = normalizeStatus(response?.status);
      if (status === "FAILED") throw new Error(response?.message || response?.error || "AI işi başarısız oldu.");
      if (["DONE", "COMPLETED", "SUCCESS"].includes(status)) {
        const rawResult = response.result || await this.service.getResult(jobId, this.createContext());
        const result = normalizeFinalResult(rawResult).raw;
        this.dispatch({ type: WorkflowAction.INFERENCE_SUCCESS, result });
        this.addTrace({
          stage: "inference",
          event: "AI sonucu hazır",
          message: "EXECUTION COMPLETED · status: SUCCESS · results.json şeması geçerli.",
          tone: "success",
          endpoint: "GET /ai/jobs/:id/results",
          httpStatus: 200,
          referenceId: jobId
        });
        return;
      }
      this.dispatch({ type: WorkflowAction.INFERENCE_PROGRESS, progress: response?.progress || 0 });
      await wait(this.config.pollIntervalMs, this.abortController.signal);
    }
  }

  async refreshInference() {
    const jobId = this.state.inference.jobId;
    if (!jobId || !getCapabilities(this.state).canRefreshInference) return this.state;
    const version = this.beginOperation();
    this.dispatch({ type: WorkflowAction.INFERENCE_PROGRESS, progress: this.state.inference.progress || 0 });
    try {
      await this.pollInference(jobId, version);
    } catch (error) {
      if (isAbortError(error) || !this.isCurrent(version)) return this.state;
      const message = errorMessage(error, "AI sonucu sorgulanamadı.");
      this.dispatch({ type: WorkflowAction.INFERENCE_FAILURE, error: message });
      this.addTrace({
        stage: "inference",
        event: "AI sonucu alınamadı",
        message,
        tone: "danger",
        endpoint: "GET /ai/jobs/:id",
        httpStatus: error.status || null,
        referenceId: jobId
      });
    }
    return this.state;
  }

  async refreshResult() {
    if (this.state.inference.status !== InferenceStatus.COMPLETED) return this.refreshInference();
    const jobId = this.state.inference.jobId;
    if (!jobId) return this.state;
    const version = this.beginOperation();
    try {
      const rawResult = await this.service.getResult(jobId, this.createContext());
      if (!this.isCurrent(version)) return this.state;
      const result = normalizeFinalResult(rawResult).raw;
      this.dispatch({ type: WorkflowAction.INFERENCE_SUCCESS, result });
      this.addTrace({
        stage: "inference",
        event: "AI sonucu yenilendi",
        message: "results.json backend'den yeniden alındı ve şema kontrolünden geçti.",
        tone: "success",
        endpoint: "GET /ai/jobs/:id/results",
        httpStatus: 200,
        referenceId: jobId
      });
    } catch (error) {
      if (!isAbortError(error) && this.isCurrent(version)) {
        this.addTrace({
          stage: "inference",
          event: "Sonuç yenileme başarısız",
          message: errorMessage(error, "results.json yeniden alınamadı."),
          tone: "warning",
          endpoint: "GET /ai/jobs/:id/results",
          httpStatus: error.status || null,
          referenceId: jobId
        });
      }
    }
    return this.state;
  }

  resumePending() {
    if (this.resumePromise) return this.resumePromise;
    if (this.state.recording.status === RecordingStatus.RECORDING && this.state.recording.jobId) {
      const version = this.beginOperation();
      this.resumePromise = this.pollRecording(this.state.recording.jobId, version)
        .catch((error) => {
          if (!isAbortError(error) && this.isCurrent(version)) {
            this.dispatch({ type: WorkflowAction.RECORDING_FAILURE, error: errorMessage(error, "Kayıt işi sürdürülemedi.") });
          }
        })
        .finally(() => { this.resumePromise = null; });
    } else if (this.state.inference.status === InferenceStatus.PROCESSING && this.state.inference.jobId) {
      const version = this.beginOperation();
      this.resumePromise = this.pollInference(this.state.inference.jobId, version)
        .catch((error) => {
          if (!isAbortError(error) && this.isCurrent(version)) {
            this.dispatch({ type: WorkflowAction.INFERENCE_FAILURE, error: errorMessage(error, "AI işi sürdürülemedi.") });
          }
        })
        .finally(() => { this.resumePromise = null; });
    }
    return this.resumePromise;
  }

  async reset() {
    const recordingJobId = this.state.recording.jobId;
    const qodSessionId = this.state.qod.sessionId;
    this.beginOperation();
    await this.cleanupNativeRun(recordingJobId);
    await this.cleanupQodSession(qodSessionId);
    await this.service.reset?.(this.createContext());
    this.repository.clear();
    this.traces.clear();
    this.state = createInitialWorkflow();
    this.subscribers.forEach((subscriber) => subscriber(this.state));
    return this.state;
  }

  dispose() {
    this.operationVersion += 1;
    this.abortController.abort();
    this.subscribers.clear();
  }
}
