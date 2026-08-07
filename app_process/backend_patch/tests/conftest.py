"""Allow the repo patch tests to run before the full AI pipeline is copied in."""

from __future__ import annotations

import sys
import types


try:
    from pipeline.delivery.teknofest_results import _validate_result as _real_validate_result
except ModuleNotFoundError:
    pipeline = types.ModuleType("pipeline")
    delivery = types.ModuleType("pipeline.delivery")
    results = types.ModuleType("pipeline.delivery.teknofest_results")

    def _validate_result(value):
        if not isinstance(value, dict) or "arac_bilgisi" not in value or "tespitler" not in value:
            raise ValueError("invalid final result")

    results._validate_result = _validate_result
    sys.modules.setdefault("pipeline", pipeline)
    sys.modules.setdefault("pipeline.delivery", delivery)
    sys.modules.setdefault("pipeline.delivery.teknofest_results", results)
