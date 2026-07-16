"""Degerlendirme metrikleri."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from pipeline.schemas import EventRecord
from pipeline.utils.jsonl import read_jsonl


def _macro_f1(y_true: list[str], y_pred: list[str]) -> float:
    labels = sorted(set(y_true) | set(y_pred))
    f1_values: list[float] = []
    for label in labels:
        tp = sum(1 for truth, pred in zip(y_true, y_pred, strict=True) if truth == label and pred == label)
        fp = sum(1 for truth, pred in zip(y_true, y_pred, strict=True) if truth != label and pred == label)
        fn = sum(1 for truth, pred in zip(y_true, y_pred, strict=True) if truth == label and pred != label)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        if precision + recall == 0:
            f1_values.append(0.0)
            continue
        f1_values.append((2 * precision * recall) / (precision + recall))
    return sum(f1_values) / len(f1_values) if f1_values else 0.0


def evaluate_pipeline(events_path: Path, ground_truth_path: Path) -> dict[str, object]:
    events = read_jsonl(events_path, EventRecord)
    ground_truth = read_jsonl(ground_truth_path, EventRecord)
    if len(events) != len(ground_truth):
        return {
            "error": "Prediction ve ground truth kayit sayisi uyusmuyor.",
            "prediction_count": len(events),
            "ground_truth_count": len(ground_truth),
        }
    y_true = [record.behavior_label for record in ground_truth]
    y_pred = [record.behavior_label for record in events]
    qod_true = Counter(record.qod_state for record in ground_truth)
    qod_pred = Counter(record.qod_state for record in events)
    return {
        "macro_f1": _macro_f1(y_true, y_pred),
        "qod_distribution_true": dict(qod_true),
        "qod_distribution_pred": dict(qod_pred),
    }
