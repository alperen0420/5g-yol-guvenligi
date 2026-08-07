import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import { WorkflowController } from '../web/js/final/workflow-controller.js';
import { WorkflowRepository } from '../web/js/final/repository.js';
import { TraceRepository } from '../web/js/final/traces.js';

class MemoryStorage {
  values = new Map();
  getItem(key) { return this.values.get(key) ?? null; }
  setItem(key, value) { this.values.set(key, String(value)); }
  removeItem(key) { this.values.delete(key); }
}

function rehearsalService(fixture, options = {}) {
  let run = 0;
  let quality = null;
  const deletedQodSessions = [];
  const cleanedRecordingJobs = [];
  const imageDigest = `sha256:${'d'.repeat(64)}`;
  return {
    get cleanedRecordingJobs() { return [...cleanedRecordingJobs]; },
    get quality() { return quality; },
    get deletedQodSessions() { return [...deletedQodSessions]; },
    async verifyNumber({ msisdn }) {
      run += 1;
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async createQodSession({ duration }) {
      if (options.qodFails) throw new Error('QoD prova hatası');
      if (options.qodResponse) return { ...options.qodResponse, sessionId: options.qodResponse.sessionId || `qod_${run}` };
      return { sessionId: `qod_${run}`, qosStatus: 'REQUESTED', providerHttpStatus: 201, duration, qosProfile: 'teknofest2026' };
    },
    async resolveHlsVariant({ quality }) {
      return {
        bandwidth: quality === '1080p' ? 9_160_000 : 289_000,
        height: quality === '1080p' ? 1080 : 240,
        segmentCount: 56,
        url: `https://stream.example/${quality}.m3u8`,
        width: quality === '1080p' ? 1920 : 426,
      };
    },
    async deleteQodSession({ sessionId }) { deletedQodSessions.push(sessionId); },
    async cleanupRun({ recordingJobId }) { cleanedRecordingJobs.push(recordingJobId); },
    async startRecording(input) {
      quality = input.quality;
      return {
        jobId: `rec_${run}`,
        status: 'READY',
        fileName: 'video.mp4',
        fileUri: `file:///final_runs/rec_${run}/video.mp4`,
        fileSizeBytes: 4_120_000,
        sha256: String(run).padStart(64, 'a').slice(-64),
        durationSeconds: input.durationSeconds,
        outputHeight: input.quality === '1080p' ? 1080 : 240,
        outputWidth: input.quality === '1080p' ? 1920 : 426,
        segmentCount: 56,
        selectedBandwidth: input.quality === '1080p' ? 5_000_000 : 450_000,
        selectedHeight: input.quality === '1080p' ? 1080 : 240,
        selectedWidth: input.quality === '1080p' ? 1920 : 426,
        audioPresent: true,
        audioVideoDurationDeltaSeconds: 0.05,
        elapsedSeconds: 132.4,
        observedInBackground: run === 1,
        completedWithinDeadline: true,
      };
    },
    async prepareLifeboxArchive({ recording }) {
      return { fileName: 'video.zip', fileUri: `file:///final_runs/rec_${run}/video.zip`, fileSizeBytes: recording.fileSizeBytes + 128, sha256: recording.sha256 };
    },
    async shareArchive() { return { shared: true }; },
    async uploadRecording({ onProgress }) {
      onProgress(35);
      onProgress(100);
      return { accepted: true, status: 'PROCESSING', uploadId: `upload_${run}`, jobId: `ai_${run}` };
    },
    async getBuildInfo() {
      return {
        digestVerified: true,
        imageDigest,
        imageReference: `teknofest-2026/5g-yol-guvenligi@${imageDigest}`,
      };
    },
    async getInference() { return { status: 'DONE', progress: 100, result: fixture }; },
    async getResult() { return fixture; },
    async reset() {},
  };
}

function createController(service, storage) {
  return new WorkflowController({
    config: {
      mode: 'live',
      useMock: false,
      qodDurationSeconds: 300,
      recordingDurationSeconds: 113.92,
      recordingDeadlineSeconds: 300,
      pollIntervalMs: 1,
      dockerImageName: `teknofest-2026/5g-yol-guvenligi@sha256:${'d'.repeat(64)}`,
      dockerImageSha256: `sha256:${'d'.repeat(64)}`,
    },
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });
}

async function completeRun(controller) {
  await controller.verifyNumber('+905390000020');
  await controller.startQod();
  if (controller.getState().qod.status === 'failed') await controller.continueWithoutQod();
  await controller.startRecording('auto');
  await controller.prepareAndShareArchive();
  await controller.uploadAndStartInference();
  return controller.getState();
}

test('final zinciri üç kez arka arkaya eski kimlik sızdırmadan tamamlanır', async () => {
  globalThis.window = { setTimeout, clearTimeout };
  const fixture = JSON.parse(await readFile(new URL('../web/assets/faz2_gt.json', import.meta.url), 'utf8'));
  const storage = new MemoryStorage();
  const service = rehearsalService(fixture);
  const controller = createController(service, storage);
  const flowIds = new Set();
  const uploadIds = new Set();

  for (let index = 0; index < 3; index += 1) {
    const state = await completeRun(controller);
    flowIds.add(state.flowId);
    uploadIds.add(state.upload.uploadId);
    assert.equal(state.inference.status, 'completed');
    assert.equal(state.result.tespitler.length, 34);
    if (index < 2) await controller.reset();
  }

  assert.equal(flowIds.size, 3);
  assert.equal(uploadIds.size, 3);
  assert.deepEqual(service.cleanedRecordingJobs, ['rec_1', 'rec_2']);
  assert.deepEqual(service.deletedQodSessions, ['qod_1', 'qod_2']);
  controller.dispose();
  delete globalThis.window;
});

test('QoD başarısız provasındaki native kayıt açık onaydan sonra 240p ile devam eder', async () => {
  globalThis.window = { setTimeout, clearTimeout };
  const fixture = JSON.parse(await readFile(new URL('../web/assets/faz2_gt.json', import.meta.url), 'utf8'));
  const storage = new MemoryStorage();
  const service = rehearsalService(fixture, { qodFails: true });
  const controller = createController(service, storage);

  const state = await completeRun(controller);
  assert.equal(service.quality, '240p');
  assert.equal(state.qod.status, 'failed');
  assert.equal(state.recording.status, 'ready');
  assert.equal(state.inference.status, 'completed');

  controller.dispose();
  delete globalThis.window;
});

test('UNAVAILABLE canlı QoD yanıtı temizlenir ve açık onaydan sonra 240p fallback açılır', async () => {
  globalThis.window = { setTimeout, clearTimeout };
  const fixture = JSON.parse(await readFile(new URL('../web/assets/faz2_gt.json', import.meta.url), 'utf8'));
  const storage = new MemoryStorage();
  const service = rehearsalService(fixture, {
    qodResponse: {
      sessionId: 'qod_unavailable',
      qosStatus: 'UNAVAILABLE',
      providerHttpStatus: 201,
      duration: 300,
      qosProfile: 'teknofest2026',
    },
  });
  const controller = createController(service, storage);

  await controller.verifyNumber('+905390000020');
  await controller.startQod();

  assert.equal(controller.getState().qod.status, 'failed');
  assert.equal(controller.getState().recording.status, 'locked');
  assert.equal(controller.getState().qod.fallbackAccepted, false);
  await controller.continueWithoutQod();
  assert.equal(controller.getState().recording.status, 'idle');
  assert.equal(controller.getState().hls.quality, '240p');
  assert.deepEqual(service.deletedQodSessions, ['qod_unavailable']);

  controller.dispose();
  delete globalThis.window;
});
