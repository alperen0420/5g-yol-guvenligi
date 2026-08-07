import { STORAGE_KEYS } from "../config.js";
import { createId } from "./ids.js";

const MAX_TRACE_ENTRIES = 120;

function safeText(value, maxLength = 500) {
  return String(value ?? "").slice(0, maxLength);
}

export class TraceRepository {
  constructor(storage = window.sessionStorage) {
    this.storage = storage;
    this.subscribers = new Set();
  }

  all() {
    try {
      const parsed = JSON.parse(this.storage.getItem(STORAGE_KEYS.traces));
      return Array.isArray(parsed) ? parsed : [];
    } catch (_error) {
      return [];
    }
  }

  latest() {
    return this.all()[0] || null;
  }

  add(entry) {
    const trace = {
      id: createId("trace"),
      stage: safeText(entry.stage || "system", 40),
      event: safeText(entry.event || "Durum", 100),
      message: safeText(entry.message || "", 500),
      tone: ["success", "primary", "warning", "danger", "neutral"].includes(entry.tone) ? entry.tone : "neutral",
      endpoint: safeText(entry.endpoint || "", 140),
      httpStatus: entry.httpStatus ? Number(entry.httpStatus) : null,
      referenceId: safeText(entry.referenceId || "", 140),
      flowId: safeText(entry.flowId || "", 140),
      correlationId: safeText(entry.correlationId || "", 140),
      createdAt: entry.createdAt || new Date().toISOString()
    };
    const next = [trace, ...this.all()].slice(0, MAX_TRACE_ENTRIES);
    this.storage.setItem(STORAGE_KEYS.traces, JSON.stringify(next));
    this.subscribers.forEach((subscriber) => subscriber(next));
    return trace;
  }

  subscribe(subscriber) {
    this.subscribers.add(subscriber);
    return () => this.subscribers.delete(subscriber);
  }

  clear() {
    this.storage.removeItem(STORAGE_KEYS.traces);
    this.subscribers.forEach((subscriber) => subscriber([]));
  }
}

export function tracesToText(traces) {
  return traces.map((trace) => {
    const meta = [
      trace.httpStatus ? `HTTP ${trace.httpStatus}` : "",
      trace.endpoint,
      trace.referenceId ? `ref=${trace.referenceId}` : "",
      trace.flowId ? `flow=${trace.flowId}` : "",
      trace.correlationId ? `correlation=${trace.correlationId}` : ""
    ].filter(Boolean).join(" · ");
    return `[${trace.createdAt}] ${trace.event}${meta ? ` · ${meta}` : ""}${trace.message ? `\n${trace.message}` : ""}`;
  }).join("\n\n");
}
