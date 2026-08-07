function fallbackUuid() {
  const bytes = new Uint8Array(16);
  if (globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10).join("")}`;
}

export function createId(prefix) {
  const uuid = globalThis.crypto?.randomUUID?.() || fallbackUuid();
  return `${prefix}_${uuid}`;
}

export function shortId(value, head = 8, tail = 4) {
  const text = String(value || "");
  if (text.length <= head + tail + 2) return text || "—";
  return `${text.slice(0, head)}…${text.slice(-tail)}`;
}
