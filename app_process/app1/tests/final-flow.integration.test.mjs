import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import { WorkflowController } from '../web/js/final/workflow-controller.js';
import { WorkflowRepository } from '../web/js/final/repository.js';
import { TraceRepository } from '../web/js/final/traces.js';

class MemoryStorage {
  values = new Map();

  getItem(key) {
    return this.values.get(key) ?? null;
  }

  setItem(key, value) {
    this.values.set(key, String(value));
  }

  removeItem(key) {
    this.values.delete(key);
  }
}

test('NV → QoD → mobil MP4 → ZIP → upload → AI zinciri tamamlanır', async () => {
  globalThis.window = {
    setTimeout,
    clearTimeout,
  };
  const fixture = JSON.parse(await readFile(new URL('../web/assets/faz2_gt.json', import.meta.url), 'utf8'));
  const storage = new MemoryStorage();
  let recordingInput = null;
  const imageDigest = `sha256:${'d'.repeat(64)}`;
  const service = {
    async verifyNumber({ msisdn }) {
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async createQodSession({ duration }) {
      return { sessionId: 'qod_test', qosStatus: 'REQUESTED', providerHttpStatus: 201, duration, qosProfile: 'teknofest2026' };
    },
    async resolveHlsVariant({ quality }) {
      return {
        bandwidth: quality === '1080p' ? 9_160_000 : 289_000,
        height: quality === '1080p' ? 1080 : 240,
        segmentCount: 56,
        url: 'https://stream.example/selected.m3u8',
        width: quality === '1080p' ? 1920 : 426,
      };
    },
    async startRecording(input) {
      recordingInput = input;
      return {
        jobId: 'rec_test',
        status: 'READY',
        fileName: 'video.mp4',
        fileUri: 'file:///video.mp4',
        fileSizeBytes: 130_400_000,
        sha256: 'a'.repeat(64),
        durationSeconds: input.durationSeconds,
        outputHeight: 1080,
        outputWidth: 1920,
        segmentCount: 56,
        selectedBandwidth: 5_000_000,
        selectedHeight: 1080,
        selectedWidth: 1920,
        audioPresent: true,
        audioVideoDurationDeltaSeconds: 0.04,
        elapsedSeconds: 128.5,
        observedInBackground: true,
        completedWithinDeadline: true,
      };
    },
    async prepareLifeboxArchive({ recording }) {
      return {
        fileName: 'video.zip',
        fileUri: 'file:///video.zip',
        fileSizeBytes: recording.fileSizeBytes + 2048,
        sha256: recording.sha256,
      };
    },
    async shareArchive() {
      return { shared: true };
    },
    async uploadRecording({ onProgress }) {
      onProgress(50);
      onProgress(100);
      return { accepted: true, status: 'PROCESSING', uploadId: 'upload_test', jobId: 'ai_test' };
    },
    async getBuildInfo() {
      return {
        digestVerified: true,
        imageDigest,
        imageReference: `teknofest-2026/5g-yol-guvenligi@${imageDigest}`,
      };
    },
    async getInference() {
      return { status: 'DONE', progress: 100, result: fixture };
    },
    async getResult() {
      return fixture;
    },
    async reset() {},
  };
  const controller = new WorkflowController({
    config: {
      mode: 'live',
      useMock: false,
      hlsUrl: 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8',
      qodDurationSeconds: 300,
      recordingDurationSeconds: 113.92,
      recordingDeadlineSeconds: 300,
      pollIntervalMs: 1,
      dockerImageName: `teknofest-2026/5g-yol-guvenligi@${imageDigest}`,
      dockerImageSha256: imageDigest,
    },
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });

  await controller.verifyNumber('+905390000020');
  await controller.startQod();
  // Çağıran daha düşük kalite istese bile kayıt, QoD sonrası hazırlanmış tek HLS kararına kilitlidir.
  await controller.startRecording('240p');
  await controller.prepareAndShareArchive();
  await controller.uploadAndStartInference();

  const state = controller.getState();
  assert.equal(state.verification.status, 'verified');
  assert.equal(state.qod.status, 'active');
  assert.equal(state.hls.url, 'https://stream.example/selected.m3u8');
  assert.equal(recordingInput.hlsUrl, state.hls.url);
  assert.equal(recordingInput.quality, '1080p');
  assert.equal(state.hls.quality, '1080p');
  assert.equal(recordingInput.masterHlsUrl, 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8');
  assert.equal(recordingInput.durationSeconds, 113.92);
  assert.equal(state.qod.duration, 300);
  assert.equal(state.recording.status, 'ready');
  assert.equal(state.archive.status, 'ready');
  assert.equal(state.upload.status, 'ready');
  assert.equal(state.inference.status, 'completed');
  assert.equal(state.result.tespitler.length, 34);
  assert.ok(controller.getTraces().some((trace) => trace.event === 'Lifebox paylaşımı açıldı'));

  controller.dispose();
  delete globalThis.window;
});

test('QoD 401 alınca NV otomatik yenilenir ve QoD yalnız bir kez tekrar edilir', async () => {
  globalThis.window = { setTimeout, clearTimeout };
  const storage = new MemoryStorage();
  let verificationAttempts = 0;
  let qodAttempts = 0;
  let invalidations = 0;
  const service = {
    invalidateSession() { invalidations += 1; },
    async verifyNumber({ msisdn }) {
      verificationAttempts += 1;
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async createQodSession({ duration }) {
      qodAttempts += 1;
      if (qodAttempts === 1) {
        const error = new Error('reauth_required');
        error.status = 401;
        error.code = 'REAUTH_REQUIRED';
        throw error;
      }
      return { sessionId: 'qod_recovered', qosStatus: 'AVAILABLE', providerHttpStatus: 201, duration, qosProfile: 'teknofest2026' };
    },
    async resolveHlsVariant() {
      return { bandwidth: 9_160_000, height: 1080, segmentCount: 56, url: 'https://stream.example/1080p.m3u8', width: 1920 };
    },
  };
  const controller = new WorkflowController({
    config: { mode: 'live', qodDurationSeconds: 300, recordingDurationSeconds: 113.92 },
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });

  await controller.verifyNumber('+905390000020');
  await controller.startQod();

  assert.equal(verificationAttempts, 2);
  assert.equal(qodAttempts, 2);
  assert.equal(invalidations, 1);
  assert.equal(controller.getState().qod.status, 'active');
  assert.equal(controller.getState().qod.qosStatus, 'AVAILABLE');
  assert.equal(controller.getState().hls.status, 'ready');
  assert.equal(controller.getState().recovery.qodRetryCount, 0);

  controller.dispose();
  delete globalThis.window;
});

test('yeniden doğrulama sonrası ikinci QoD 401 üçüncü kez denenmez', async () => {
  globalThis.window = { setTimeout, clearTimeout };
  const storage = new MemoryStorage();
  let verificationAttempts = 0;
  let qodAttempts = 0;
  const service = {
    invalidateSession() {},
    async verifyNumber({ msisdn }) {
      verificationAttempts += 1;
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async createQodSession() {
      qodAttempts += 1;
      const error = new Error('expired');
      error.code = 'HTTP_401';
      throw error;
    },
  };
  const controller = new WorkflowController({
    config: { mode: 'live', qodDurationSeconds: 300, recordingDurationSeconds: 113.92 },
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });

  await controller.verifyNumber('+905390000020');
  await controller.startQod();

  assert.equal(verificationAttempts, 2);
  assert.equal(qodAttempts, 2);
  assert.equal(controller.getState().qod.status, 'failed');
  assert.equal(controller.getState().recording.status, 'locked');

  controller.dispose();
  delete globalThis.window;
});

test('302 dönüşünden sonra saklanan reauth durumu QoD tekrarını otomatik sürdürür', async () => {
  globalThis.window = {
    setTimeout,
    clearTimeout,
    location: { href: 'https://app.example/home.html', search: '' },
  };
  const storage = new MemoryStorage();
  let verificationAttempts = 0;
  let qodAttempts = 0;
  const service = {
    invalidateSession() {},
    async verifyNumber({ msisdn }) {
      verificationAttempts += 1;
      if (verificationAttempts === 2) return { redirecting: true };
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async getSession() {
      return {
        authenticated: true,
        devicePhoneNumberVerified: true,
        phoneNumber: '+905390000020',
        maskedMsisdn: '+90 5•• ••• •• 20',
      };
    },
    async createQodSession({ duration }) {
      qodAttempts += 1;
      if (qodAttempts === 1) {
        const error = new Error('expired');
        error.status = 401;
        throw error;
      }
      return { sessionId: 'qod_after_callback', qosStatus: 'REQUESTED', providerHttpStatus: 201, duration, qosProfile: 'teknofest2026' };
    },
    async resolveHlsVariant() {
      return { bandwidth: 9_160_000, height: 1080, segmentCount: 56, url: 'https://stream.example/1080p.m3u8', width: 1920 };
    },
  };
  const config = { mode: 'live', qodDurationSeconds: 300, recordingDurationSeconds: 113.92 };
  const first = new WorkflowController({
    config,
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });
  await first.verifyNumber('+905390000020');
  await first.startQod();
  assert.equal(first.getState().recovery.qodReauthPending, true);
  first.dispose();

  const resumed = new WorkflowController({
    config,
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });
  await resumed.init();

  assert.equal(qodAttempts, 2);
  assert.equal(resumed.getState().qod.status, 'active');
  assert.equal(resumed.getState().hls.status, 'ready');
  assert.equal(resumed.getState().recovery.qodReauthPending, false);

  resumed.dispose();
  delete globalThis.window;
});
