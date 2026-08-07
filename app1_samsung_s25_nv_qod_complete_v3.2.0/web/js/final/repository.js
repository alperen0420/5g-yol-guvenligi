import { STORAGE_KEYS } from "../config.js";
import { WORKFLOW_VERSION, createInitialWorkflow } from "./state-machine.js";

function mergeWorkflow(candidate) {
  const initial = createInitialWorkflow();
  return {
    ...initial,
    ...candidate,
    version: WORKFLOW_VERSION,
    verification: { ...initial.verification, ...(candidate.verification || {}) },
    qod: { ...initial.qod, ...(candidate.qod || {}) },
    hls: { ...initial.hls, ...(candidate.hls || {}) },
    recovery: { ...initial.recovery, ...(candidate.recovery || {}) },
    recording: { ...initial.recording, ...(candidate.recording || {}) },
    archive: { ...initial.archive, ...(candidate.archive || {}) },
    upload: { ...initial.upload, ...(candidate.upload || {}) },
    inference: { ...initial.inference, ...(candidate.inference || {}) }
  };
}

export class WorkflowRepository {
  constructor(storage = window.sessionStorage) {
    this.storage = storage;
  }

  load() {
    try {
      const parsed = JSON.parse(this.storage.getItem(STORAGE_KEYS.workflow));
      if (!parsed || parsed.version !== WORKFLOW_VERSION) return createInitialWorkflow();
      return mergeWorkflow(parsed);
    } catch (_error) {
      return createInitialWorkflow();
    }
  }

  save(state) {
    this.storage.setItem(STORAGE_KEYS.workflow, JSON.stringify(state));
    return state;
  }

  clear() {
    this.storage.removeItem(STORAGE_KEYS.workflow);
  }
}
