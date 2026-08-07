from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "evaluate-faz2.py"
SPEC = importlib.util.spec_from_file_location("evaluate_faz2", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _payload(times: list[float]) -> dict[str, object]:
    return {
        "arac_bilgisi": {"tip": "suv", "plaka": "34 TC 8532", "renk": "siyah"},
        "tespitler": [
            {"kategori": "sofor_eylemi", "etiket": "slalom", "zaman_saniye": value}
            for value in times
        ],
    }


def test_evaluator_uses_one_to_one_timestamp_matching() -> None:
    result = MODULE.evaluate_results(_payload([1.0, 2.0]), _payload([1.4]), tolerance_s=1.0)

    assert result["overall"] == {
        "tp": 1,
        "fp": 0,
        "fn": 1,
        "precision": 1.0,
        "recall": 0.5,
        "f1": 0.6667,
        "mean_abs_timing_error_s": 0.4,
    }
    assert all(item["correct"] for item in result["vehicle"].values())


def test_matcher_maximizes_cardinality_before_timing_error() -> None:
    matches = MODULE._match_times([0.0, 1.0], [0.9, 1.9], tolerance_s=1.0)

    assert matches == [(0, 0), (1, 1)]
