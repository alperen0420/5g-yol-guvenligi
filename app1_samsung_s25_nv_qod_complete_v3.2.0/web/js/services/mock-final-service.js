import { getConfig, STORAGE_KEYS } from "../config.js";
import { createId } from "../final/ids.js";
import { FINAL_TEST_MSISDN, maskMsisdn } from "../final/validation.js";

const MOCK_JOB_VERSION = 1;

function wait(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(resolve, milliseconds);
    if (!signal) return;
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("İşlem iptal edildi.", "AbortError"));
    }, { once: true });
  });
}

function loadJobs() {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(STORAGE_KEYS.mockJobs));
    if (parsed?.version === MOCK_JOB_VERSION) return parsed;
  } catch (_error) {
    // A corrupt demo cache should never block a new mock run.
  }
  return { version: MOCK_JOB_VERSION, recordings: {}, inference: {} };
}

function saveJobs(jobs) {
  sessionStorage.setItem(STORAGE_KEYS.mockJobs, JSON.stringify(jobs));
}

function requireJob(collection, id, label) {
  const job = collection[id];
  if (!job) throw new Error(`${label} bulunamadı: ${id}`);
  return job;
}

async function loadFixture() {
  const fixtureUrl = new URL("../../assets/faz2_gt.json", import.meta.url);
  const response = await fetch(fixtureUrl, { cache: "no-store" });
  if (!response.ok) throw new Error("Mock results.json yüklenemedi.");
  return response.json();
}

export const MockFinalService = Object.freeze({
  mode: "mock",

  async verifyNumber({ msisdn, signal }) {
    await wait(1100, signal);
    const verified = msisdn === FINAL_TEST_MSISDN;
    return {
      status: verified ? "COMPLETED" : "FAILED",
      devicePhoneNumberVerified: verified,
      maskedMsisdn: maskMsisdn(msisdn)
    };
  },

  async getSession() {
    return { authenticated: false, devicePhoneNumberVerified: false };
  },

  async createQodSession({ duration, signal }) {
    await wait(850, signal);
    return {
      sessionId: createId("qod"),
      qosStatus: "REQUESTED",
      providerHttpStatus: 201,
      duration,
      qosProfile: "teknofest2026",
      applicationServer: { ipv4Address: "0.0.0.0/0" }
    };
  },

  async deleteQodSession() {
    return { deleted: true, simulated: true };
  },

  async resolveHlsVariant({ quality, signal }) {
    await wait(180, signal);
    const highQuality = quality === "1080p";
    return {
      bandwidth: highQuality ? 9_160_000 : 289_000,
      height: highQuality ? 1080 : 240,
      quality: highQuality ? "1080p" : "240p",
      segmentCount: 56,
      url: getConfig().streamFallback,
      width: highQuality ? 1920 : 426
    };
  },

  async cleanupRun() {
    return { deleted: true, simulated: true };
  },

  async startRecording({ quality, signal }) {
    await wait(350, signal);
    const jobs = loadJobs();
    const jobId = createId("rec");
    jobs.recordings[jobId] = {
      id: jobId,
      startedAt: Date.now(),
      durationMs: 9000,
      quality
    };
    saveJobs(jobs);
    return { jobId, status: "CAPTURING", progress: 0 };
  },

  async getRecording(jobId, { signal } = {}) {
    await wait(180, signal);
    const job = requireJob(loadJobs().recordings, jobId, "Kayıt işi");
    const ratio = Math.min(1, (Date.now() - job.startedAt) / job.durationMs);
    const progress = Math.min(100, Math.round(ratio * 100));
    const phase = ratio < 0.82 ? "CAPTURING" : ratio < 1 ? "TRANSCODING" : "READY";
    const highQuality = job.quality === "1080p";
    return {
      jobId,
      status: phase,
      phase,
      progress,
      fileName: phase === "READY" ? "video.mp4" : null,
      fileSizeBytes: phase === "READY" ? (highQuality ? 130_400_000 : 4_120_000) : null,
      fileUri: phase === "READY" ? "assets/road-demo.mp4" : null,
      sha256: phase === "READY" ? "bc07e455884a46595280d820f09db48d3367d71344b002ee221cc9c128913d12" : null,
      durationSeconds: phase === "READY" ? getConfig().recordingDurationSeconds : null,
      outputHeight: phase === "READY" ? (highQuality ? 1080 : 240) : null,
      outputWidth: phase === "READY" ? (highQuality ? 1920 : 426) : null,
      segmentCount: phase === "READY" ? 56 : null,
      selectedBandwidth: phase === "READY" ? (highQuality ? 5_000_000 : 450_000) : null,
      selectedHeight: phase === "READY" ? (highQuality ? 1080 : 240) : null,
      selectedWidth: phase === "READY" ? (highQuality ? 1920 : 426) : null,
      completedWithinDeadline: phase === "READY",
      downloadUrl: phase === "READY" ? getConfig().streamFallback : null
    };
  },

  async prepareLifeboxArchive({ recording, signal }) {
    await wait(720, signal);
    return {
      fileName: "video.zip",
      fileSizeBytes: Number(recording.fileSizeBytes || 0) + 2048,
      fileUri: "mock://video.zip",
      sha256: recording.sha256,
      simulated: true
    };
  },

  async shareArchive({ signal }) {
    await wait(420, signal);
    return { shared: true, target: "lifebox", simulated: true };
  },

  async uploadRecording({ recordingId, onProgress, signal }) {
    const checkpoints = [8, 24, 46, 68, 86, 100];
    for (const progress of checkpoints) {
      await wait(260, signal);
      onProgress?.(progress);
    }

    const jobs = loadJobs();
    if (!jobs.recordings[recordingId]) {
      jobs.recordings[recordingId] = { id: recordingId, native: true };
    }
    const uploadId = createId("upload");
    const jobId = createId("ai");
    jobs.inference[jobId] = {
      id: jobId,
      uploadId,
      startedAt: Date.now(),
      durationMs: 6200
    };
    saveJobs(jobs);
    return { status: "PROCESSING", uploadId, jobId, accepted: true };
  },

  async getInference(jobId, { signal } = {}) {
    await wait(180, signal);
    const job = requireJob(loadJobs().inference, jobId, "AI işi");
    const ratio = Math.min(1, (Date.now() - job.startedAt) / job.durationMs);
    const progress = Math.min(100, Math.round(ratio * 100));
    if (ratio < 1) return { jobId, status: "PROCESSING", progress };
    return { jobId, status: "DONE", progress: 100, result: await loadFixture() };
  },

  async getResult() {
    return loadFixture();
  },

  reset() {
    sessionStorage.removeItem(STORAGE_KEYS.mockJobs);
  },

  invalidateSession() {},

  getPlaybackSource() {
    return getConfig().streamFallback;
  }
});
