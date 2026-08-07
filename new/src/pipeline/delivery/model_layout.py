"""Prepare the official /app/models weight layout for runtime inference."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any


CLIP_CACHE_PREFIX = "{CLIP_CACHE}/"


def ensure_delivery_model_layout(
    *,
    manifest_path: Path | str,
    source_root: Path | str,
    app_root: Path | str,
    clip_cache_root: Path | str | None = None,
) -> list[Path]:
    """Materialize manifest files from /app/models into runtime paths.

    The source layout is the Hugging Face repository layout downloaded under
    /app/models, for example /app/models/weights/yolov8s.pt. Destinations are
    the canonical paths used by configs/runtime.yaml.
    """

    manifest_path = Path(manifest_path)
    source_root = Path(source_root)
    app_root = Path(app_root)
    clip_cache_root = Path(clip_cache_root) if clip_cache_root is not None else Path.home() / ".cache" / "clip"

    if not manifest_path.exists():
        raise FileNotFoundError(f"weights manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError(f"weights manifest has no files: {manifest_path}")

    materialized: list[Path] = []
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError(f"invalid weights manifest entry: {entry!r}")
        source = _source_path(source_root, entry)
        dest = _dest_path(app_root, clip_cache_root, entry)
        _verify_source(source, entry)
        if dest.exists():
            _verify_existing_dest(dest, entry)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            _verify_existing_dest(dest, entry)
        materialized.append(dest)
    return materialized


def _source_path(source_root: Path, entry: dict[str, Any]) -> Path:
    repo_path = entry.get("repo_path")
    if not isinstance(repo_path, str) or not repo_path:
        raise ValueError(f"weights manifest entry missing repo_path: {entry!r}")
    return source_root / repo_path


def _dest_path(app_root: Path, clip_cache_root: Path, entry: dict[str, Any]) -> Path:
    dest = entry.get("dest")
    if not isinstance(dest, str) or not dest:
        raise ValueError(f"weights manifest entry missing dest: {entry!r}")
    if dest.startswith(CLIP_CACHE_PREFIX):
        return clip_cache_root / dest[len(CLIP_CACHE_PREFIX) :]
    return app_root / dest


def _verify_source(path: Path, entry: dict[str, Any]) -> None:
    if not path.exists():
        raise FileNotFoundError(
            f"model weight source not found: {entry.get('repo_path')} under {path.parent}"
        )
    _verify_file(path, entry, label="source")


def _verify_existing_dest(path: Path, entry: dict[str, Any]) -> None:
    _verify_file(path, entry, label="destination")


def _verify_file(path: Path, entry: dict[str, Any], *, label: str) -> None:
    expected_size = int(entry.get("bytes") or -1)
    if path.stat().st_size != expected_size:
        raise ValueError(
            f"{label} size mismatch for {entry.get('repo_path')}: "
            f"expected {expected_size}, found {path.stat().st_size}"
        )
    expected_hash = str(entry.get("sha256") or "")
    if _sha256(path) != expected_hash:
        raise ValueError(f"{label} sha256 mismatch for {entry.get('repo_path')}: {path}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
