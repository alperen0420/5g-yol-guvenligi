#!/usr/bin/env python3
"""Compare an official results.json with timestamped ground truth."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


EventKey = tuple[str, str]


def evaluate_results(
    ground_truth: dict[str, Any],
    prediction: dict[str, Any],
    *,
    tolerance_s: float,
) -> dict[str, Any]:
    gt_groups = _group_events(ground_truth)
    pred_groups = _group_events(prediction)
    labels: dict[str, Any] = {}
    totals = {"tp": 0, "fp": 0, "fn": 0}
    timing_errors: list[float] = []
    for key in sorted(set(gt_groups) | set(pred_groups)):
        gt_times = sorted(gt_groups.get(key, []))
        pred_times = sorted(pred_groups.get(key, []))
        matches = _match_times(gt_times, pred_times, tolerance_s=tolerance_s)
        tp = len(matches)
        fp = len(pred_times) - tp
        fn = len(gt_times) - tp
        errors = [round(abs(gt_times[gt_index] - pred_times[pred_index]), 4) for gt_index, pred_index in matches]
        timing_errors.extend(errors)
        totals["tp"] += tp
        totals["fp"] += fp
        totals["fn"] += fn
        labels[f"{key[0]}/{key[1]}"] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            **_prf(tp, fp, fn),
            "mean_abs_timing_error_s": round(sum(errors) / len(errors), 4) if errors else None,
            "matches": [
                {
                    "ground_truth_s": gt_times[gt_index],
                    "prediction_s": pred_times[pred_index],
                    "absolute_error_s": error,
                }
                for (gt_index, pred_index), error in zip(matches, errors, strict=True)
            ],
        }
    vehicle_gt = ground_truth.get("arac_bilgisi") or {}
    vehicle_pred = prediction.get("arac_bilgisi") or {}
    return {
        "tolerance_s": tolerance_s,
        "vehicle": {
            field: {
                "ground_truth": vehicle_gt.get(field),
                "prediction": vehicle_pred.get(field),
                "correct": _normalized(vehicle_gt.get(field)) == _normalized(vehicle_pred.get(field)),
            }
            for field in ("tip", "plaka", "renk")
        },
        "overall": {
            **totals,
            **_prf(totals["tp"], totals["fp"], totals["fn"]),
            "mean_abs_timing_error_s": (
                round(sum(timing_errors) / len(timing_errors), 4) if timing_errors else None
            ),
        },
        "labels": labels,
    }


def _group_events(payload: dict[str, Any]) -> dict[EventKey, list[float]]:
    groups: dict[EventKey, list[float]] = defaultdict(list)
    for event in payload.get("tespitler") or []:
        if not isinstance(event, dict):
            continue
        category = str(event.get("kategori") or "")
        label = str(event.get("etiket") or "")
        try:
            timestamp = float(event["zaman_saniye"])
        except (KeyError, TypeError, ValueError):
            continue
        if category and label:
            groups[(category, label)].append(timestamp)
    return groups


def _match_times(
    ground_truth: list[float],
    prediction: list[float],
    *,
    tolerance_s: float,
) -> list[tuple[int, int]]:
    """Maximize one-to-one matches, then minimize total timestamp error."""

    rows = len(ground_truth) + 1
    columns = len(prediction) + 1
    scores = [[(0, 0.0) for _ in range(columns)] for _ in range(rows)]
    choices = [["" for _ in range(columns)] for _ in range(rows)]
    for gt_index in range(1, rows):
        choices[gt_index][0] = "skip_gt"
    for pred_index in range(1, columns):
        choices[0][pred_index] = "skip_pred"
    for gt_index in range(1, rows):
        for pred_index in range(1, columns):
            candidates = [
                (scores[gt_index - 1][pred_index], "skip_gt"),
                (scores[gt_index][pred_index - 1], "skip_pred"),
            ]
            error = abs(ground_truth[gt_index - 1] - prediction[pred_index - 1])
            if error <= tolerance_s:
                previous_tp, previous_negative_error = scores[gt_index - 1][pred_index - 1]
                candidates.append(((previous_tp + 1, previous_negative_error - error), "match"))
            score, choice = max(candidates, key=lambda item: item[0])
            scores[gt_index][pred_index] = score
            choices[gt_index][pred_index] = choice
    matches: list[tuple[int, int]] = []
    gt_index = len(ground_truth)
    pred_index = len(prediction)
    while gt_index > 0 or pred_index > 0:
        choice = choices[gt_index][pred_index]
        if choice == "match":
            matches.append((gt_index - 1, pred_index - 1))
            gt_index -= 1
            pred_index -= 1
        elif choice == "skip_gt":
            gt_index -= 1
        else:
            pred_index -= 1
    return list(reversed(matches))


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def _normalized(value: Any) -> str:
    return "".join(character for character in str(value or "").casefold() if character.isalnum())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ground-truth", required=True, type=Path)
    parser.add_argument("--prediction", required=True, type=Path)
    parser.add_argument("--tolerance-s", type=float, default=2.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate_results(
        json.loads(args.ground_truth.read_text(encoding="utf-8")),
        json.loads(args.prediction.read_text(encoding="utf-8")),
        tolerance_s=max(0.0, args.tolerance_s),
    )
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
