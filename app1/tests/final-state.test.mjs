import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import {
  WorkflowAction,
  createInitialWorkflow,
  getCapabilities,
  getFlowSteps,
  workflowReducer,
} from '../web/js/final/state-machine.js';
import { normalizeFinalResult } from '../web/js/final/result-model.js';
import { validateQodResponse } from '../web/js/final/workflow-controller.js';

function reduce(state, action) {
  return workflowReducer(state, { ...action, at: '2026-08-03T12:00:00.000Z' });
}

test('NV başarısızlığı bütün final zincirini kilitler', () => {
  let state = createInitialWorkflow();
  state = reduce(state, {
    type: WorkflowAction.START_VERIFICATION,
    flowId: 'flow_test',
    correlationId: 'corr_test',
    msisdn: '+905390000020',
  });
  state = reduce(state, { type: WorkflowAction.VERIFICATION_FAILURE, error: 'eşleşmedi' });

  const capabilities = getCapabilities(state);
  assert.equal(capabilities.isVerified, false);
  assert.equal(capabilities.canStartQod, false);
  assert.equal(capabilities.canStartRecording, false);
  assert.equal(capabilities.canUpload, false);
});

test('QoD başarısızlığı 240p mobil kaydı açar', () => {
  let state = createInitialWorkflow();
  state = reduce(state, {
    type: WorkflowAction.START_VERIFICATION,
    flowId: 'flow_test',
    correlationId: 'corr_test',
    msisdn: '+905390000020',
  });
  state = reduce(state, {
    type: WorkflowAction.VERIFICATION_SUCCESS,
    maskedMsisdn: '+90 5•• ••• •• 20',
  });
  state = reduce(state, { type: WorkflowAction.START_QOD, duration: 300 });
  state = reduce(state, { type: WorkflowAction.QOD_FAILURE, error: 'timeout' });

  assert.equal(state.recording.selectedQuality, '240p');
  assert.equal(getCapabilities(state).canStartRecording, true);
  assert.equal(getFlowSteps(state).qod, 'skipped');
  assert.equal(getFlowSteps(state).recording, 'active');
});

test('canlı QoD yalnız Open Gateway 201 + REQUESTED kanıtıyla kabul edilir', () => {
  const valid = {
    sessionId: '8f42ac8a-4470-4abc-a7c7-cb7022dbfe71',
    qosStatus: 'REQUESTED',
    providerHttpStatus: 201,
    duration: 300,
    qosProfile: 'teknofest2026',
  };

  assert.equal(validateQodResponse(valid, { requireProviderStatus: true }).qosStatus, 'REQUESTED');
  assert.throws(
    () => validateQodResponse({ ...valid, providerHttpStatus: 200 }, { requireProviderStatus: true }),
    /HTTP 201/,
  );
  assert.throws(
    () => validateQodResponse({ ...valid, qosStatus: 'UNAVAILABLE' }, { requireProviderStatus: true }),
    /REQUESTED/,
  );
});

test('MP4 tamamlanınca ZIP ve gerçek dosya yükleme yolları açılır', () => {
  let state = createInitialWorkflow();
  state.verification = { ...state.verification, status: 'verified', verified: true };
  state.qod = { ...state.qod, status: 'active' };
  state.recording = { ...state.recording, status: 'recording' };
  state = reduce(state, {
    type: WorkflowAction.RECORDING_SUCCESS,
    fileName: 'video.mp4',
    fileUri: 'file:///video.mp4',
    fileSizeBytes: 130_400_000,
    sha256: 'a'.repeat(64),
    durationSeconds: 113.92,
    segmentCount: 56,
    completedWithinDeadline: true,
  });

  const capabilities = getCapabilities(state);
  assert.equal(capabilities.canPrepareArchive, true);
  assert.equal(capabilities.canUpload, true);
  assert.equal(state.recording.completedWithinDeadline, true);
  assert.equal(state.recording.sha256.length, 64);
});

test('aynı zaman damgasındaki iki tespit ayrı UI kimlikleriyle korunur', async () => {
  const fixture = JSON.parse(await readFile(new URL('../web/assets/faz2_gt.json', import.meta.url), 'utf8'));
  const result = normalizeFinalResult(fixture);
  const simultaneous = result.detections.filter((item) => item.seconds === 92.58);

  assert.equal(result.counts.total, 34);
  assert.equal(simultaneous.length, 2);
  assert.notEqual(simultaneous[0].id, simultaneous[1].id);
});
