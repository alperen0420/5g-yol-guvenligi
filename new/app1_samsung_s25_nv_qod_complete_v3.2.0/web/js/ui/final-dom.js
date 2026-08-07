const TONE_CLASSES = ["success", "primary", "warning", "danger", "neutral"];

export function one(selector, root = document) {
  return root.querySelector(selector);
}

export function all(selector, root = document) {
  return [...root.querySelectorAll(selector)];
}

export function setText(selectorOrElement, value, root = document) {
  const elements = typeof selectorOrElement === "string" ? all(selectorOrElement, root) : [selectorOrElement].filter(Boolean);
  elements.forEach((element) => { element.textContent = value ?? "—"; });
}

export function setHidden(selectorOrElement, hidden, root = document) {
  const elements = typeof selectorOrElement === "string" ? all(selectorOrElement, root) : [selectorOrElement].filter(Boolean);
  elements.forEach((element) => { element.hidden = Boolean(hidden); });
}

export function setDisabled(selectorOrElement, disabled, root = document) {
  const elements = typeof selectorOrElement === "string" ? all(selectorOrElement, root) : [selectorOrElement].filter(Boolean);
  elements.forEach((element) => {
    if ("disabled" in element) element.disabled = Boolean(disabled);
    element.setAttribute("aria-disabled", String(Boolean(disabled)));
  });
}

export function setTone(element, tone = "neutral") {
  if (!element) return;
  element.classList.remove(...TONE_CLASSES);
  element.classList.add(TONE_CLASSES.includes(tone) ? tone : "neutral");
}

export function setProgress(bar, label, progress) {
  const value = Math.max(0, Math.min(100, Math.round(Number(progress) || 0)));
  if (bar) bar.style.width = `${value}%`;
  if (label) label.textContent = `%${value}`;
}

export function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return "Boyut backend tarafından bildirilecek";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 1 }).format(bytes / (1024 ** index))} ${units[index]}`;
}

export function formatClock(isoValue) {
  if (!isoValue) return "—";
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(date);
}

export async function copyText(value) {
  const text = String(value ?? "");
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.append(textarea);
  textarea.select();
  document.execCommand("copy");
  textarea.remove();
}

export function downloadText(filename, text, mimeType = "application/json") {
  const blob = new Blob([text], { type: `${mimeType};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function createElement(tag, options = {}) {
  const element = document.createElement(tag);
  if (options.className) element.className = options.className;
  if (options.text !== undefined) element.textContent = options.text;
  Object.entries(options.attributes || {}).forEach(([name, value]) => element.setAttribute(name, value));
  return element;
}
