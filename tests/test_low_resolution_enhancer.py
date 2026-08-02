from __future__ import annotations

from pathlib import Path

import torch

from pipeline.delivery.low_resolution_enhancer import _encoder_command
from pipeline.delivery.low_resolution_enhancer import _build_srvgg_model
from pipeline.delivery.low_resolution_enhancer import enhancement_dimensions


def test_enhancement_dimensions_raise_240p_landscape_to_720p() -> None:
    assert enhancement_dimensions(426, 240) == (1278, 720)


def test_enhancement_dimensions_preserve_portrait_orientation() -> None:
    assert enhancement_dimensions(240, 426) == (720, 1278)


def test_enhancement_dimensions_do_not_exceed_model_upscale() -> None:
    assert enhancement_dimensions(160, 90) == (640, 360)


def test_srvgg_architecture_matches_general_x4v3_weight_layout() -> None:
    model = _build_srvgg_model(torch)
    state = model.state_dict()

    assert tuple(state["body.0.weight"].shape) == (64, 3, 3, 3)
    assert tuple(state["body.66.weight"].shape) == (48, 64, 3, 3)


def test_gpu_encoder_preserves_full_rgb_chroma() -> None:
    command = _encoder_command(
        "ffmpeg",
        Path("video.mp4"),
        1278,
        720,
        25.0,
        use_gpu=True,
    )

    assert "h264_nvenc" in command
    pixel_formats = [command[index + 1] for index, value in enumerate(command) if value == "-pix_fmt"]
    assert pixel_formats[-1] == "gbrp"


def test_cpu_encoder_uses_rgb_h264_fallback() -> None:
    command = _encoder_command(
        "ffmpeg",
        Path("video.mp4"),
        1278,
        720,
        25.0,
        use_gpu=False,
    )

    assert "libx264rgb" in command
    pixel_formats = [command[index + 1] for index, value in enumerate(command) if value == "-pix_fmt"]
    assert pixel_formats[-1] == "gbrp"
