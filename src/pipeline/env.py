"""Ortam dogrulama yardimcilari."""

from __future__ import annotations

import importlib
import os
import platform
import subprocess
import sys
from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class DependencyStatus:
    name: str
    available: bool
    version: str | None
    detail: str


def load_project_env(project_root: str | Path) -> None:
    env_path = Path(project_root) / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def _probe_module(module_name: str) -> DependencyStatus:
    try:
        module = importlib.import_module(module_name)
        version = getattr(module, "__version__", None)
        return DependencyStatus(module_name, True, version, "ok")
    except Exception as exc:  # pragma: no cover - module import detail is environment specific
        return DependencyStatus(module_name, False, None, exc.__class__.__name__)


def _probe_alias(name: str, module_name: str) -> DependencyStatus:
    status = _probe_module(module_name)
    return DependencyStatus(name, status.available, status.version, status.detail)


def create_onnxruntime_session(model_path: str | Path):
    import onnxruntime as ort

    providers = list(ort.get_available_providers())
    if "CPUExecutionProvider" not in providers:
        msg = f"ONNX Runtime CPUExecutionProvider bulunamadi: providers={providers}"
        raise RuntimeError(msg)
    preferred = [
        provider
        for provider in ("CUDAExecutionProvider", "CPUExecutionProvider")
        if provider in providers
    ]
    return ort.InferenceSession(str(model_path), providers=preferred)


def probe_onnxruntime_session(model_path: str | Path | None = None) -> dict[str, object]:
    result: dict[str, object] = {
        "providers": [],
        "cpu_provider_available": False,
        "session_uses_cpu": False,
        "detail": "not_checked",
    }
    try:
        import onnxruntime as ort
    except Exception as exc:  # pragma: no cover - environment specific
        result["detail"] = f"{exc.__class__.__name__}: {exc}"
        return result

    providers = list(ort.get_available_providers())
    result["providers"] = providers
    result["cpu_provider_available"] = "CPUExecutionProvider" in providers

    if model_path is None:
        result["detail"] = "provider_check_only"
        return result

    probe_model_path = Path(model_path)
    if not probe_model_path.exists():
        result["detail"] = f"probe_model_missing: {probe_model_path}"
        return result

    try:
        session = create_onnxruntime_session(probe_model_path)
        session_providers = list(session.get_providers())
        result["session_uses_cpu"] = "CPUExecutionProvider" in session_providers
        result["detail"] = "ok" if session_providers else "session_has_no_provider"
    except Exception as exc:  # pragma: no cover - environment specific
        result["detail"] = f"session_failed: {exc.__class__.__name__}: {exc}"
    return result


def _probe_gpu() -> dict[str, str | bool]:
    result: dict[str, str | bool] = {
        "nvidia_smi_available": False,
        "cuda_available": False,
        "device_name": "",
    }
    try:
        completed = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            check=False,
            text=True,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            result["nvidia_smi_available"] = True
            result["device_name"] = completed.stdout.strip().splitlines()[0]
    except FileNotFoundError:
        return result

    try:
        torch = importlib.import_module("torch")
        result["cuda_available"] = bool(torch.cuda.is_available())
        if torch.cuda.is_available():
            result["device_name"] = str(torch.cuda.get_device_name(0))
    except Exception:
        pass

    return result


def check_environment(project_root: str | Path) -> dict[str, object]:
    root = Path(project_root)
    dependencies = [
        _probe_module("torch"),
        _probe_module("torchvision"),
        _probe_module("cv2"),
        _probe_module("ultralytics"),
        _probe_module("insightface"),
        _probe_module("lap"),
        _probe_module("onnxruntime"),
        _probe_alias("onnx_paddleocr", "onnx_ocr"),
        _probe_module("numpy"),
        _probe_module("yaml"),
        _probe_module("pydantic"),
    ]
    required_dirs = {
        "configs": (root / "configs").exists(),
        "src": (root / "src").exists(),
        "scripts": (root / "scripts").exists(),
        "tests": (root / "tests").exists(),
    }
    probe_model = root / "artifacts" / "models" / "ocr" / "paddle" / "ch_PP-OCRv5_server_det.onnx"
    if not probe_model.exists():
        probe_model = root / "artifacts" / "models" / "ocr" / "paddle" / "ch_PP-OCRv5_mobile_det.onnx"
    return {
        "python_version": sys.version,
        "platform": platform.platform(),
        "executable": sys.executable,
        "gpu": _probe_gpu(),
        "onnxruntime": probe_onnxruntime_session(probe_model if probe_model.exists() else None),
        "dependencies": [asdict(dependency) for dependency in dependencies],
        "required_dirs": required_dirs,
    }
