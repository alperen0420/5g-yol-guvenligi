const CATEGORY_META = Object.freeze({
  sofor_eylemi: { label: "Sürücü eylemi", tone: "driver", icon: "steering_wheel_heat" },
  yolcular: { label: "Yolcu", tone: "passenger", icon: "groups" },
  nesneler: { label: "Nesne", tone: "object", icon: "category" }
});

export class ResultSchemaError extends Error {
  constructor(errors) {
    super("results.json final şemasıyla uyumlu değil.");
    this.name = "ResultSchemaError";
    this.errors = errors;
  }
}

export function validateFinalResult(candidate) {
  const errors = [];
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
    return ["Kök değer bir JSON nesnesi olmalı."];
  }
  if (typeof candidate.video_id !== "string" || !candidate.video_id.trim()) errors.push("video_id zorunlu.");

  const vehicle = candidate.arac_bilgisi;
  if (!vehicle || typeof vehicle !== "object" || Array.isArray(vehicle)) {
    errors.push("arac_bilgisi nesnesi zorunlu.");
  } else {
    ["tip", "plaka", "renk"].forEach((key) => {
      if (typeof vehicle[key] !== "string" || !vehicle[key].trim()) errors.push(`arac_bilgisi.${key} zorunlu.`);
    });
    if (!Number.isFinite(Number(vehicle.confidence_score))) errors.push("arac_bilgisi.confidence_score sayısal olmalı.");
  }

  if (!Array.isArray(candidate.tespitler)) {
    errors.push("tespitler bir dizi olmalı.");
  } else {
    candidate.tespitler.forEach((detection, index) => {
      if (!detection || typeof detection !== "object") {
        errors.push(`tespitler[${index}] nesne olmalı.`);
        return;
      }
      if (!Number.isFinite(Number(detection.zaman_saniye))) errors.push(`tespitler[${index}].zaman_saniye sayısal olmalı.`);
      if (typeof detection.kategori !== "string" || !detection.kategori) errors.push(`tespitler[${index}].kategori zorunlu.`);
      if (typeof detection.etiket !== "string" || !detection.etiket) errors.push(`tespitler[${index}].etiket zorunlu.`);
      if (!Number.isFinite(Number(detection.confidence_score))) errors.push(`tespitler[${index}].confidence_score sayısal olmalı.`);
    });
  }
  return errors;
}

export function formatLabel(value) {
  const text = String(value || "").replaceAll("_", " ").trim();
  if (!text) return "Bilinmeyen";
  return text.charAt(0).toLocaleUpperCase("tr-TR") + text.slice(1);
}

export function formatSeconds(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "—";
  const minutes = Math.floor(numeric / 60);
  const seconds = (numeric % 60).toFixed(2).padStart(5, "0");
  return `${minutes}:${seconds}`;
}

export function formatConfidence(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "%—";
  return `%${new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 1 }).format(numeric * 100)}`;
}

export function normalizeFinalResult(candidate) {
  const errors = validateFinalResult(candidate);
  if (errors.length) throw new ResultSchemaError(errors);

  const raw = JSON.parse(JSON.stringify(candidate));
  const detections = candidate.tespitler.map((item, index) => {
    const category = CATEGORY_META[item.kategori] || { label: formatLabel(item.kategori), tone: "object", icon: "label" };
    return {
      id: `${String(index + 1).padStart(3, "0")}:${item.zaman_saniye}:${item.kategori}:${item.etiket}`,
      index,
      seconds: Number(item.zaman_saniye),
      formattedTime: formatSeconds(item.zaman_saniye),
      category: item.kategori,
      categoryLabel: category.label,
      categoryTone: category.tone,
      categoryIcon: category.icon,
      label: item.etiket,
      displayLabel: formatLabel(item.etiket),
      confidence: Number(item.confidence_score),
      confidenceLabel: formatConfidence(item.confidence_score)
    };
  });

  const counts = detections.reduce((accumulator, detection) => {
    accumulator[detection.category] = (accumulator[detection.category] || 0) + 1;
    return accumulator;
  }, {});

  const times = detections.map((item) => item.seconds);
  return {
    videoId: candidate.video_id,
    vehicle: {
      type: candidate.arac_bilgisi.tip,
      plate: candidate.arac_bilgisi.plaka,
      color: candidate.arac_bilgisi.renk,
      confidence: Number(candidate.arac_bilgisi.confidence_score),
      confidenceLabel: formatConfidence(candidate.arac_bilgisi.confidence_score)
    },
    detections,
    counts: {
      total: detections.length,
      sofor_eylemi: counts.sofor_eylemi || 0,
      yolcular: counts.yolcular || 0,
      nesneler: counts.nesneler || 0
    },
    uniqueLabelCount: new Set(detections.map((item) => item.label)).size,
    timeRange: detections.length ? { start: Math.min(...times), end: Math.max(...times) } : { start: 0, end: 0 },
    raw
  };
}

export function resultToJson(result) {
  return JSON.stringify(result?.raw || result || {}, null, 2);
}
