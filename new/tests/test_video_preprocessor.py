from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pipeline.delivery import video_preprocessor


def test_prepare_analysis_video_keeps_inputs_at_or_below_1080p(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (1920, 1080))

    result = video_preprocessor.prepare_analysis_video(
        input_path,
        work_dir=tmp_path / "runtime",
        command_runner=lambda _: pytest.fail("ffmpeg must not run"),
    )

    assert result == input_path.resolve()


def test_prepare_analysis_video_enhances_low_resolution_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    enhanced_path = tmp_path / "runtime" / "_enhanced" / "video.mp4"
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (426, 240))
    calls: list[dict[str, object]] = []

    def enhance(**kwargs: object) -> Path:
        calls.append(kwargs)
        enhanced_path.parent.mkdir(parents=True)
        enhanced_path.write_bytes(b"enhanced")
        return enhanced_path

    result = video_preprocessor.prepare_analysis_video(
        input_path,
        work_dir=tmp_path / "runtime",
        command_runner=lambda _: pytest.fail("normalization ffmpeg must not run"),
        low_resolution_enhancer=enhance,
    )

    assert result == enhanced_path
    assert calls == [{"input_path": input_path.resolve(), "work_dir": tmp_path / "runtime"}]


def test_prepare_analysis_video_keeps_wide_input_that_cannot_be_upscaled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (1920, 480))

    result = video_preprocessor.prepare_analysis_video(
        input_path,
        work_dir=tmp_path / "runtime",
        command_runner=lambda _: pytest.fail("ffmpeg must not run"),
        low_resolution_enhancer=lambda **_: pytest.fail("SR must not run"),
    )

    assert result == input_path.resolve()


def test_prepare_analysis_video_uses_gpu_downscale_for_4k(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (3840, 2160))
    commands: list[list[str]] = []

    def run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        Path(command[-1]).write_bytes(b"normalized")
        return subprocess.CompletedProcess(command, 0, "", "")

    result = video_preprocessor.prepare_analysis_video(
        input_path,
        work_dir=tmp_path / "runtime",
        command_runner=run,
    )

    assert result.read_bytes() == b"normalized"
    assert len(commands) == 1
    assert "scale_cuda=1920:1080" in commands[0]
    assert "h264_nvenc" in commands[0]


def test_prepare_analysis_video_falls_back_to_cpu_encoder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (2160, 3840))
    commands: list[list[str]] = []

    def run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if len(commands) == 1:
            return subprocess.CompletedProcess(command, 1, "", "CUDA unavailable")
        Path(command[-1]).write_bytes(b"normalized")
        return subprocess.CompletedProcess(command, 0, "", "")

    result = video_preprocessor.prepare_analysis_video(
        input_path,
        work_dir=tmp_path / "runtime",
        command_runner=run,
    )

    assert result.is_file()
    assert len(commands) == 2
    assert "scale=606:1080" in commands[1]
    assert "libx264" in commands[1]


def test_prepare_analysis_video_fails_when_both_encoders_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"video")
    monkeypatch.setattr(video_preprocessor, "_probe_dimensions", lambda _: (3840, 2160))

    def fail(command: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", "encoder failed")

    with pytest.raises(RuntimeError, match="video normalization failed"):
        video_preprocessor.prepare_analysis_video(
            input_path,
            work_dir=tmp_path / "runtime",
            command_runner=fail,
        )
