"""Validate the repository's official runtime contract without downloading models."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    errors: list[str] = []
    required_files = (
        "Dockerfile",
        "main.py",
        "weights_manifest.json",
        "README.md",
        "docs/OUTPUT_SCHEMA.md",
        "docs/ARCHITECTURE.md",
        "docs/MODEL_REGISTRY.md",
        "docs/VALIDATION.md",
    )
    for relative_path in required_files:
        if not (ROOT / relative_path).is_file():
            errors.append(f"missing required file: {relative_path}")

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for expected in (
        "FROM nvidia/cuda:12.1.0-base-ubuntu22.04",
        "COPY requirements.txt ./",
        "COPY weights_manifest.json ./",
        "COPY main.py ./",
        'CMD ["python", "main.py"]',
        "snapshot_download(",
    ):
        if expected not in dockerfile:
            errors.append(f"Dockerfile missing: {expected}")
    if re.search(r"^COPY\\s+weights(?:/|\\s)", dockerfile, flags=re.MULTILINE):
        errors.append("Dockerfile must not require a local weights directory")

    manifest = json.loads((ROOT / "weights_manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest.get("hf_repo"), str) or "/" not in manifest["hf_repo"]:
        errors.append("weights_manifest.json has no valid hf_repo")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        errors.append("weights_manifest.json has no model files")
    else:
        for index, item in enumerate(files, start=1):
            if not isinstance(item, dict):
                errors.append(f"manifest entry {index} is not an object")
                continue
            if not isinstance(item.get("dest"), str) or not item["dest"]:
                errors.append(f"manifest entry {index} has no destination")
            if not isinstance(item.get("repo_path"), str) or not item["repo_path"].startswith("weights/"):
                errors.append(f"manifest entry {index} has invalid repo_path")
            if not isinstance(item.get("bytes"), int) or item["bytes"] <= 0:
                errors.append(f"manifest entry {index} has invalid byte count")
            if not isinstance(item.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
                errors.append(f"manifest entry {index} has invalid sha256")

    if errors:
        print("Contract validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Contract validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
