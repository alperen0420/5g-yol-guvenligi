from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_model_layout_materializes_manifest_files_from_app_models(tmp_path: Path) -> None:
    from pipeline.delivery.model_layout import ensure_delivery_model_layout

    source_root = tmp_path / "models"
    app_root = tmp_path / "app"
    clip_cache_root = tmp_path / "clip-cache"
    model_data = b"model-weights"
    clip_data = b"clip-weights"
    (source_root / "weights" / "artifacts" / "models").mkdir(parents=True)
    (source_root / "weights" / "artifacts" / "models" / "demo.bin").write_bytes(model_data)
    (source_root / "weights" / "clip").mkdir(parents=True)
    (source_root / "weights" / "clip" / "ViT-B-32.pt").write_bytes(clip_data)
    manifest_path = tmp_path / "weights_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "files": [
                    {
                        "dest": "artifacts/models/demo.bin",
                        "repo_path": "weights/artifacts/models/demo.bin",
                        "bytes": len(model_data),
                        "sha256": _sha256(model_data),
                    },
                    {
                        "dest": "{CLIP_CACHE}/ViT-B-32.pt",
                        "repo_path": "weights/clip/ViT-B-32.pt",
                        "bytes": len(clip_data),
                        "sha256": _sha256(clip_data),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    materialized = ensure_delivery_model_layout(
        manifest_path=manifest_path,
        source_root=source_root,
        app_root=app_root,
        clip_cache_root=clip_cache_root,
    )

    assert sorted(path.relative_to(tmp_path).as_posix() for path in materialized) == [
        "app/artifacts/models/demo.bin",
        "clip-cache/ViT-B-32.pt",
    ]
    assert (app_root / "artifacts" / "models" / "demo.bin").read_bytes() == model_data
    assert (clip_cache_root / "ViT-B-32.pt").read_bytes() == clip_data


def test_model_layout_fails_fast_when_manifest_source_is_missing(tmp_path: Path) -> None:
    from pipeline.delivery.model_layout import ensure_delivery_model_layout

    manifest_path = tmp_path / "weights_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "files": [
                    {
                        "dest": "model.bin",
                        "repo_path": "weights/model.bin",
                        "bytes": 3,
                        "sha256": _sha256(b"abc"),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(FileNotFoundError, match="weights/model.bin"):
        ensure_delivery_model_layout(
            manifest_path=manifest_path,
            source_root=tmp_path / "models",
            app_root=tmp_path / "app",
            clip_cache_root=tmp_path / "clip-cache",
        )


def test_model_layout_rejects_wrong_hash(tmp_path: Path) -> None:
    from pipeline.delivery.model_layout import ensure_delivery_model_layout

    source_root = tmp_path / "models"
    source = source_root / "weights" / "model.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"wrong")
    manifest_path = tmp_path / "weights_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "files": [
                    {
                        "dest": "model.bin",
                        "repo_path": "weights/model.bin",
                        "bytes": 5,
                        "sha256": _sha256(b"right"),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="sha256 mismatch"):
        ensure_delivery_model_layout(
            manifest_path=manifest_path,
            source_root=source_root,
            app_root=tmp_path / "app",
            clip_cache_root=tmp_path / "clip-cache",
        )
