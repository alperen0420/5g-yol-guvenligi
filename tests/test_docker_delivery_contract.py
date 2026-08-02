from __future__ import annotations

import json
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_matches_official_delivery_contract() -> None:
    dockerfile = ROOT / "Dockerfile"

    text = dockerfile.read_text(encoding="utf-8")

    assert text.startswith("# syntax=docker/dockerfile:")
    assert "FROM nvidia/cuda:12.1.0-base-ubuntu22.04" in text
    assert "WORKDIR /app" in text
    assert "python3.11" in text
    assert "python3.14" not in text
    assert "torch==2.4.1+cu121" in text
    assert "torchvision==0.19.1+cu121" in text
    assert "torch==2.3.1+cu121" not in text
    assert "torch==2.10.0" not in text
    assert "LD_LIBRARY_PATH=" in text
    assert "nvidia/cudnn/lib" in text
    assert "libegl1" in text
    assert "libgles2" in text
    assert "apt-get purge -y --auto-remove" in text
    assert "rm -rf /var/lib/apt/lists/* /tmp/*" in text
    assert 'python -m pip install --force-reinstall "six>=1.16.0"' in text
    assert "rm -rf /usr/local/lib/python3.11/dist-packages/polars*" in text
    assert "/usr/local/lib/python3.11/dist-packages/triton" in text
    assert "/usr/local/lib/python3.11/dist-packages/pip" in text
    assert "/usr/local/lib/python3.11/dist-packages/Cython" in text
    assert "/usr/local/lib/python3.11/dist-packages/sklearn" in text
    assert "strip --strip-unneeded" in text
    assert "find /usr/local/lib/python3.11/dist-packages/nvidia" not in text
    assert "/tmp/ultralytics" in text
    assert "COPY requirements.txt ./" in text
    assert "COPY weights_manifest.json ./" in text
    assert "COPY main.py ./" in text
    assert "COPY src ./src" in text
    assert "COPY configs ./configs" in text
    assert "COPY third_party/GlobustVP ./third_party/GlobustVP" in text
    assert "HF_REPO=5g-guvenlik/5g-yol-guvenligi" in text
    assert "snapshot_download" in text
    assert "--mount=type=secret,id=hf_token" in text
    assert "/run/secrets/hf_token" in text
    assert 'local_dir="/app/models"' in text
    assert "allow_patterns=[" in text and "weights/**" in text
    assert "python main.py" in text
    assert "ENV HF_TOKEN" not in text


def test_dockerignore_keeps_context_small_and_excludes_private_files() -> None:
    dockerignore = ROOT / ".dockerignore"

    lines = {
        line.strip()
        for line in dockerignore.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }

    assert "**" in lines
    assert "!.dockerignore" in lines
    assert "!Dockerfile" in lines
    assert "!main.py" in lines
    assert "!src/**" in lines
    assert "!configs/**" in lines
    assert "!third_party/GlobustVP/**" in lines
    assert "!requirements.txt" in lines
    assert "!weights_manifest.json" in lines
    assert "!pyproject.toml" not in lines
    assert ".env" in lines
    assert "*.mp4" in lines
    assert "rapor_materyali/" in lines
    assert "test_verisi_5g/" in lines


def test_dockerfile_installs_onnx_paddleocr_outside_resolver() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")

    assert "onnx_paddleocr==0.2.4" not in requirements
    assert "torch==" not in requirements
    assert "torch>=" not in requirements
    assert "torchvision==" not in requirements
    assert "torchvision>=" not in requirements
    assert "ultralytics==8.4.30" not in requirements
    assert "mediapipe==0.10.33" not in requirements
    assert "sixdrepnet==0.1.6" not in requirements
    assert "numpy==1.26.4" in requirements
    assert "numpy==2.4.3" not in requirements
    assert "opencv-python-headless==4.10.0.84" in requirements
    assert "opencv-python==" not in requirements
    assert "opencv-contrib-python==" not in requirements
    assert "opencv-contrib-python-headless==" not in requirements
    assert "six>=1.16.0" in requirements
    assert "pyclipper>=1.3.0.post6" in requirements
    assert "shapely>=2.1.2" in requirements
    assert "pandas==" not in requirements
    assert "scipy==" not in requirements
    assert "toml>=" not in requirements
    assert "pymupdf>=" not in requirements
    assert "pdf2image>=" not in requirements
    assert "typer>=" not in requirements
    assert "onnxruntime-gpu==" not in requirements
    assert "onnxruntime==" not in requirements
    assert "git+https://github.com/ultralytics/CLIP.git" in requirements
    assert "python -m pip install --no-deps ultralytics==8.4.30" in dockerfile
    assert "python -m pip install --no-deps mediapipe==0.10.33" in dockerfile
    assert "python -m pip install --no-deps sixdrepnet==0.1.6" in dockerfile
    assert "python -m pip install --no-deps onnxruntime-gpu==1.19.2" in dockerfile
    assert "python -m pip install --no-deps onnxruntime==1.19.2" not in dockerfile
    assert "python -m pip install --no-deps onnx_paddleocr==0.2.4" in dockerfile


def test_official_runtime_config_uses_only_manifested_enabled_model_weights() -> None:
    config = yaml.safe_load((ROOT / "configs" / "runtime.yaml").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "weights_manifest.json").read_text(encoding="utf-8"))
    manifested = {str(entry["dest"]) for entry in manifest["files"]}

    assert "helmet_detector" not in config
    assert "helmet:absent" not in config["derived_label_rules"]["aggregate_risk_sources"]

    missing: list[tuple[str, str]] = []
    for section_name, section in config.items():
        if not isinstance(section, dict):
            continue
        if section.get("enabled") is False:
            continue
        for key, value in section.items():
            if not isinstance(value, str):
                continue
            if not (key.endswith("model_path") or key in {"det_model_path", "rec_model_path", "rec_char_dict_path"}):
                continue
            if value.startswith("artifacts/") or value.endswith((".pt", ".pth", ".onnx", ".task")):
                if value not in manifested:
                    missing.append((f"{section_name}.{key}", value))

    assert missing == []


def test_delivery_entrypoint_auxiliary_models_are_manifested() -> None:
    manifest = json.loads((ROOT / "weights_manifest.json").read_text(encoding="utf-8"))
    manifested = {str(entry["dest"]) for entry in manifest["files"]}
    manage_weights_text = (ROOT / "scripts" / "manage-weights.py").read_text(encoding="utf-8")
    required = {
        "yolov8s.pt",
        "artifacts/models/driver_anchor/yolo_face/yolov10l-face/model.pt",
        "artifacts/models/driver_anchor/insightface/models/buffalo_l/det_10g.onnx",
        "artifacts/models/seatbelt_classifier/combined_yolov8n_cls/best.pt",
        "artifacts/models/seatbelt_selector/public40_selector_v1/models/seatbelt_classifier/public_yolov8n_cls_40/best.pt",
        "artifacts/models/super_resolution/realesr-general-x4v3.pth",
    }

    assert required <= manifested
    for dest in required:
        assert f'"{dest}"' in manage_weights_text
