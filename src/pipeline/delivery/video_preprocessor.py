"""Resolution normalization for the official single-video delivery flow."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable, Sequence


MAX_ANALYSIS_WIDTH = 1920
MAX_ANALYSIS_HEIGHT = 1080
FFMPEG_TIMEOUT_S = 180
LOW_RESOLUTION_MAX_SHORT_SIDE = 480

CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
LowResolutionEnhancer = Callable[..., Path]


def prepare_analysis_video(
    input_path: Path | str,
    *,
    work_dir: Path | str,
    max_width: int = MAX_ANALYSIS_WIDTH,
    max_height: int = MAX_ANALYSIS_HEIGHT,
    command_runner: CommandRunner | None = None,
    low_resolution_enhancer: LowResolutionEnhancer | None = None,
) -> Path:
    """Return the original video or a temporally equivalent downscaled copy.

    Models are validated at up to 1080p. Normalizing larger inputs once avoids
    decoding and resizing the same 4K frames independently in every selector.
    """

    input_path = Path(input_path).resolve()
    width, height = _probe_dimensions(input_path)
    if min(width, height) <= LOW_RESOLUTION_MAX_SHORT_SIDE:
        from pipeline.delivery.low_resolution_enhancer import enhancement_dimensions

        if enhancement_dimensions(width, height) != (width, height):
            if low_resolution_enhancer is None:
                from pipeline.delivery.low_resolution_enhancer import enhance_low_resolution_video

                low_resolution_enhancer = enhance_low_resolution_video
            return Path(low_resolution_enhancer(input_path=input_path, work_dir=work_dir))
    if width <= max_width and height <= max_height:
        return input_path

    target_width, target_height = _fit_dimensions(
        width,
        height,
        max_width=max_width,
        max_height=max_height,
    )
    output_dir = Path(work_dir).resolve() / "_normalized"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "video.mp4"
    output_path.unlink(missing_ok=True)

    runner = command_runner or _run_command
    attempts = (
        _gpu_ffmpeg_command(input_path, output_path, target_width, target_height),
        _cpu_ffmpeg_command(input_path, output_path, target_width, target_height),
    )
    errors: list[str] = []
    for command in attempts:
        output_path.unlink(missing_ok=True)
        try:
            completed = runner(command)
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            continue
        if completed.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
            return output_path
        errors.append(_error_summary(completed))

    output_path.unlink(missing_ok=True)
    raise RuntimeError("video normalization failed: " + " | ".join(errors))


def _probe_dimensions(path: Path) -> tuple[int, int]:
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise RuntimeError(f"video cannot be opened: {path}")
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    finally:
        capture.release()
    if width <= 0 or height <= 0:
        raise RuntimeError(f"video dimensions are unavailable: {path}")
    return width, height


def _fit_dimensions(
    width: int,
    height: int,
    *,
    max_width: int,
    max_height: int,
) -> tuple[int, int]:
    if min(width, height, max_width, max_height) <= 0:
        raise ValueError("video dimensions must be positive")
    scale = min(max_width / width, max_height / height, 1.0)
    target_width = max(2, int(width * scale) // 2 * 2)
    target_height = max(2, int(height * scale) // 2 * 2)
    return target_width, target_height


def _gpu_ffmpeg_command(
    input_path: Path,
    output_path: Path,
    width: int,
    height: int,
) -> list[str]:
    return [
        _ffmpeg_binary(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-hwaccel",
        "cuda",
        "-hwaccel_output_format",
        "cuda",
        "-i",
        str(input_path),
        "-vf",
        f"scale_cuda={width}:{height}",
        "-an",
        "-c:v",
        "h264_nvenc",
        "-preset",
        "p1",
        "-tune",
        "hq",
        "-cq",
        "18",
        "-b:v",
        "0",
        str(output_path),
    ]


def _cpu_ffmpeg_command(
    input_path: Path,
    output_path: Path,
    width: int,
    height: int,
) -> list[str]:
    return [
        _ffmpeg_binary(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-vf",
        f"scale={width}:{height}",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        str(output_path),
    ]


def _ffmpeg_binary() -> str:
    binary = shutil.which("ffmpeg")
    if binary is None:
        raise RuntimeError("ffmpeg executable is unavailable")
    return binary


def _run_command(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        check=False,
        capture_output=True,
        text=True,
        timeout=FFMPEG_TIMEOUT_S,
    )


def _error_summary(completed: subprocess.CompletedProcess[str]) -> str:
    detail = " ".join((completed.stderr or completed.stdout or "no error output").split())
    return f"exit {completed.returncode}: {detail[-500:]}"
