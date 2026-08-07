export const FINAL_TEST_MSISDN = "+905360303685";

export function normalizeMsisdn(value) {
  const compact = String(value || "").replace(/[^\d+]/g, "");
  if (compact.startsWith("00")) return `+${compact.slice(2)}`;
  if (compact.startsWith("0")) return `+90${compact.slice(1)}`;
  if (/^90\d+$/.test(compact)) return `+${compact}`;
  return compact;
}

export function validateMsisdn(value) {
  const normalized = normalizeMsisdn(value);
  if (!/^\+905\d{9}$/.test(normalized)) {
    return { valid: false, value: normalized, message: "Numarayı +905XXXXXXXXX biçiminde girin." };
  }
  return { valid: true, value: normalized, message: "" };
}

export function maskMsisdn(value) {
  const normalized = normalizeMsisdn(value);
  if (!/^\+90\d{10}$/.test(normalized)) return normalized || "—";
  return `+90 ${normalized.slice(3, 4)}•• ••• •• ${normalized.slice(-2)}`;
}
