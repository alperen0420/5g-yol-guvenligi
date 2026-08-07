"""YAML config yardimcilari."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - fallback path depends on local environment
    yaml = None

from pipeline.exceptions import ConfigurationError


def load_yaml(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    if not config_path.exists():
        msg = f"Config dosyasi bulunamadi: {config_path}"
        raise ConfigurationError(msg)
    raw_text = config_path.read_text(encoding="utf-8")
    if yaml is not None:
        data = yaml.safe_load(raw_text) or {}
    else:
        data = json.loads(raw_text)
    if not isinstance(data, dict):
        msg = f"Config beklenen map formatinda degil: {config_path}"
        raise ConfigurationError(msg)
    return data
