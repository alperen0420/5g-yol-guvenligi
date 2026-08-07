from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from pipeline import env


def test_create_onnxruntime_session_uses_available_cpu_provider(
    monkeypatch,
    tmp_path: Path,
) -> None:
    calls: list[dict[str, object]] = []

    class FakeSession:
        def __init__(self, model_path: str, providers: list[object]) -> None:
            calls.append({"model_path": model_path, "providers": providers})

    fake_ort = SimpleNamespace(
        InferenceSession=FakeSession,
        get_available_providers=lambda: ["CPUExecutionProvider"],
    )
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"onnx")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    session = env.create_onnxruntime_session(model_path)

    assert isinstance(session, FakeSession)
    assert calls == [
        {
            "model_path": str(model_path),
            "providers": ["CPUExecutionProvider"],
        }
    ]


def test_create_onnxruntime_session_prefers_cuda_with_cpu_fallback(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from pipeline import env

    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"model")
    calls: list[dict[str, object]] = []
    fake_ort = SimpleNamespace(
        get_available_providers=lambda: ["CPUExecutionProvider", "CUDAExecutionProvider"],
        InferenceSession=lambda path, providers: calls.append(
            {"model_path": path, "providers": providers}
        )
        or object(),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    env.create_onnxruntime_session(model_path)

    assert calls == [
        {
            "model_path": str(model_path),
            "providers": ["CUDAExecutionProvider", "CPUExecutionProvider"],
        }
    ]
