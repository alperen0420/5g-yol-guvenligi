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
  const service = {
    async verifyNumber({ msisdn }) {
      return { status: 'COMPLETED', devicePhoneNumberVerified: true, maskedMsisdn: msisdn };
    },
    async createQodSession({ duration }) {
      return { sessionId: 'qod_test', qosStatus: 'REQUESTED', providerHttpStatus: 201, duration, qosProfile: 'teknofest2026' };
    },
    async startRecording() {
      return {
        jobId: 'rec_test',
        status: 'READY',
        fileName: 'video.mp4',
        fileUri: 'file:///video.mp4',
        fileSizeBytes: 130_400_000,
        sha256: 'a'.repeat(64),
        durationSeconds: 113.92,
        outputHeight: 1080,
        outputWidth: 1920,
        segmentCount: 56,
        selectedBandwidth: 5_000_000,
        selectedHeight: 1080,
        selectedWidth: 1920,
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
      return { accepted: true, uploadId: 'upload_test', jobId: 'ai_test' };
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
      useMock: false,
      qodDurationSeconds: 300,
      recordingDurationSeconds: 113.92,
      recordingDeadlineSeconds: 300,
      pollIntervalMs: 1,
    },
    service,
    repository: new WorkflowRepository(storage),
    traces: new TraceRepository(storage),
  });

  await controller.verifyNumber('+905390000020');
  await controller.startQod();
  await controller.startRecording('auto');
  await controller.prepareAndShareArchive();
  await controller.uploadAndStartInference();

  const state = controller.getState();
  assert.equal(state.verification.status, 'verified');
  assert.equal(state.qod.status, 'active');
  assert.equal(state.recording.status, 'ready');
  assert.equal(state.archive.status, 'ready');
  assert.equal(state.upload.status, 'ready');
  assert.equal(state.inference.status, 'completed');
  assert.equal(state.result.tespitler.length, 34);
  assert.ok(controller.getTraces().some((trace) => trace.event === 'Lifebox paylaşımı açıldı'));

  controller.dispose();
  delete globalThis.window;
});
