"""Lightweight super-resolution for low-bandwidth final video variants."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any


MODEL_RELATIVE_PATH = (
    Path("artifacts")
    / "models"
    / "super_resolution"
    / "realesr-general-x4v3.pth"
)
MODEL_UPSCALE = 4
MODEL_FEATURES = 64
MODEL_CONVOLUTIONS = 32
TEMPORAL_STRIDE = 4
TARGET_LONG_SIDE = 1280
TARGET_SHORT_SIDE = 720
ENCODER_TIMEOUT_S = 180


def enhance_low_resolution_video(
    input_path: Path | str,
    *,
    work_dir: Path | str,
    model_path: Path | str | None = None,
    temporal_stride: int = TEMPORAL_STRIDE,
) -> Path:
    """Upscale a low-resolution video while preserving frame count and FPS.

    The canonical pipeline samples every fourth frame. One enhanced frame is
    therefore computed for each four-frame group and repeated for that group,
    avoiding redundant SR inference without changing the video time base.
    """

    if temporal_stride <= 0:
        raise ValueError("temporal_stride must be positive")

    import cv2
    import numpy as np
    import torch
    import torch.nn.functional as functional

    input_path = Path(input_path).resolve()
    app_root = Path(__file__).resolve().parents[3]
    model_path = Path(model_path).resolve() if model_path is not None else app_root / MODEL_RELATIVE_PATH
    if not model_path.is_file():
        raise FileNotFoundError(f"low-resolution enhancement model not found: {model_path}")

    capture = cv2.VideoCapture(str(input_path))
    if not capture.isOpened():
        raise RuntimeError(f"video cannot be opened: {input_path}")

    output_dir = Path(work_dir).resolve() / "_enhanced"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "video.mp4"
    output_path.unlink(missing_ok=True)

    process: subprocess.Popen[bytes] | None = None
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if fps <= 0.0 or width <= 0 or height <= 0:
            raise RuntimeError(f"video metadata is unavailable: {input_path}")

        target_width, target_height = enhancement_dimensions(width, height)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        use_half = device.type == "cuda"
        model = _load_model(model_path, device=device, use_half=use_half)
        process = _start_encoder(output_path, target_width, target_height, fps, use_gpu=use_half)
        assert process.stdin is not None

        group: list[Any] = []
        written_frames = 0
        while True:
            ok, frame = capture.read()
            if not ok or frame is None:
                break
            group.append(frame)
            if len(group) < temporal_stride:
                continue
            enhanced = _enhance_frame(
                group[-1],
                model=model,
                device=device,
                use_half=use_half,
                target_width=target_width,
                target_height=target_height,
                torch_module=torch,
                functional=functional,
                numpy_module=np,
            )
            for _ in group:
                process.stdin.write(enhanced.tobytes())
                written_frames += 1
            group.clear()

        if group:
            enhanced = _enhance_frame(
                group[-1],
                model=model,
                device=device,
                use_half=use_half,
                target_width=target_width,
                target_height=target_height,
                torch_module=torch,
                functional=functional,
                numpy_module=np,
            )
            for _ in group:
                process.stdin.write(enhanced.tobytes())
                written_frames += 1

        process.stdin.close()
        return_code = process.wait(timeout=ENCODER_TIMEOUT_S)
        error = _read_encoder_error(process)
        if return_code != 0:
            raise RuntimeError(f"low-resolution video encoder failed: {error}")
        if written_frames == 0 or not output_path.is_file() or output_path.stat().st_size <= 0:
            raise RuntimeError("low-resolution enhancement produced no video frames")
        return output_path
    except (BrokenPipeError, subprocess.SubprocessError) as exc:
        error = _read_encoder_error(process) if process is not None else "encoder did not start"
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"low-resolution enhancement failed: {exc}; {error}") from exc
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    finally:
        capture.release()
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()


def enhancement_dimensions(width: int, height: int) -> tuple[int, int]:
    """Return an even, aspect-preserving SR target bounded by 1280x720."""

    if width <= 0 or height <= 0:
        raise ValueError("video dimensions must be positive")
    long_side = max(width, height)
    short_side = min(width, height)
    scale = min(
        float(MODEL_UPSCALE),
        TARGET_LONG_SIDE / long_side,
        TARGET_SHORT_SIDE / short_side,
    )
    scale = max(1.0, scale)
    target_width = max(2, int(round(width * scale)) // 2 * 2)
    target_height = max(2, int(round(height * scale)) // 2 * 2)
    return target_width, target_height


def _load_model(model_path: Path, *, device: Any, use_half: bool) -> Any:
    import torch

    model = _build_srvgg_model(torch)
    checkpoint = torch.load(model_path, map_location="cpu", weights_only=True)
    state = checkpoint.get("params_ema") or checkpoint.get("params") or checkpoint
    model.load_state_dict(state, strict=True)
    model.eval().to(device)
    if use_half:
        model.half()
    return model


def _build_srvgg_model(torch_module: Any) -> Any:
    nn = torch_module.nn

    class SRVGGNetCompact(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            body: list[Any] = [nn.Conv2d(3, MODEL_FEATURES, 3, 1, 1), nn.PReLU(num_parameters=MODEL_FEATURES)]
            for _ in range(MODEL_CONVOLUTIONS):
                body.extend(
                    [
                        nn.Conv2d(MODEL_FEATURES, MODEL_FEATURES, 3, 1, 1),
                        nn.PReLU(num_parameters=MODEL_FEATURES),
                    ]
                )
            body.append(nn.Conv2d(MODEL_FEATURES, 3 * MODEL_UPSCALE * MODEL_UPSCALE, 3, 1, 1))
            self.body = nn.Sequential(*body)
            self.upsampler = nn.PixelShuffle(MODEL_UPSCALE)

        def forward(self, value: Any) -> Any:
            output = self.upsampler(self.body(value))
            base = nn.functional.interpolate(value, scale_factor=MODEL_UPSCALE, mode="nearest")
            return output + base

    return SRVGGNetCompact()


def _enhance_frame(
    frame: Any,
    *,
    model: Any,
    device: Any,
    use_half: bool,
    target_width: int,
    target_height: int,
    torch_module: Any,
    functional: Any,
    numpy_module: Any,
) -> Any:
    rgb = frame[:, :, ::-1].copy()
    tensor = torch_module.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(device)
    tensor = tensor.half() if use_half else tensor.float()
    tensor = tensor / 255.0
    with torch_module.inference_mode():
        output = model(tensor).clamp_(0.0, 1.0)
        if output.shape[-2:] != (target_height, target_width):
            output = functional.interpolate(
                output,
                size=(target_height, target_width),
                mode="bicubic",
                align_corners=False,
                antialias=True,
            ).clamp_(0.0, 1.0)
    output = output.squeeze(0).permute(1, 2, 0).float().cpu().numpy()
    return numpy_module.ascontiguousarray((output[:, :, ::-1] * 255.0).round().astype("uint8"))


def _start_encoder(
    output_path: Path,
    width: int,
    height: int,
    fps: float,
    *,
    use_gpu: bool,
) -> subprocess.Popen[bytes]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg executable is unavailable")
    command = _encoder_command(ffmpeg, output_path, width, height, fps, use_gpu=use_gpu)
    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _encoder_command(
    ffmpeg: str,
    output_path: Path,
    width: int,
    height: int,
    fps: float,
    *,
    use_gpu: bool,
) -> list[str]:
    encoder = [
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
        "-pix_fmt",
        "gbrp",
    ]
    if not use_gpu:
        encoder = ["-c:v", "libx264rgb", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "gbrp"]
    return [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s:v",
        f"{width}x{height}",
        "-r",
        f"{fps:.6f}",
        "-i",
        "-",
        "-an",
        *encoder,
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _read_encoder_error(process: subprocess.Popen[bytes] | None) -> str:
    if process is None or process.stderr is None:
        return "no encoder error output"
    detail = process.stderr.read().decode("utf-8", errors="replace")
    return " ".join(detail.split())[-500:] or "no encoder error output"
