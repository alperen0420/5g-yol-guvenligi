"""Synthetic-geometry tests for automatic VP-based focal estimation.

A known pinhole camera (f=1200, centred principal point) projects two
world-orthogonal direction families into the image; line segments drawn toward
the corresponding vanishing points must let the estimator recover the focal
within tolerance. Degenerate scenes must be rejected (fail-closed).
"""

from __future__ import annotations

import numpy as np
import cv2

from pipeline.runtime.focal_estimation import estimate_focal_from_gray

WIDTH, HEIGHT = 1280, 720
FOCAL = 1200.0
PRINCIPAL = np.array([WIDTH / 2.0, HEIGHT / 2.0])


def _vanishing_point(direction: np.ndarray) -> np.ndarray:
    direction = direction / np.linalg.norm(direction)
    assert abs(direction[2]) > 1e-3, "direction must not be parallel to the image plane"
    return PRINCIPAL + FOCAL * direction[:2] / direction[2]


def _draw_family(gray: np.ndarray, vp: np.ndarray, anchors: list[tuple[float, float]], rng: np.random.Generator) -> None:
    for ax, ay in anchors:
        anchor = np.array([ax, ay], dtype=np.float64)
        direction = vp - anchor
        norm = float(np.linalg.norm(direction))
        if norm < 1e-6:
            continue
        direction = direction / norm
        length = float(rng.uniform(90, 220))
        end = anchor + direction * length
        cv2.line(
            gray,
            (int(round(anchor[0])), int(round(anchor[1]))),
            (int(round(end[0])), int(round(end[1]))),
            220,
            2,
            cv2.LINE_AA,
        )


def _synthetic_scene() -> np.ndarray:
    rng = np.random.default_rng(7)
    gray = np.full((HEIGHT, WIDTH), 40, dtype=np.uint8)

    # world-orthogonal directions, both with a z component so the VPs are finite
    d_road = np.array([0.66, 0.08, 0.75])
    d_road = d_road / np.linalg.norm(d_road)
    up_seed = np.array([0.06, 0.92, -0.38])
    d_vertical = up_seed - (up_seed @ d_road) * d_road
    d_vertical = d_vertical / np.linalg.norm(d_vertical)

    vp_road = _vanishing_point(d_road)
    vp_vertical = _vanishing_point(d_vertical)

    road_anchors = [(60 + 90 * i, 250 + 33 * i) for i in range(12)]
    vertical_anchors = [(120 + 95 * i, 120 + 14 * (i % 4)) for i in range(12)]
    _draw_family(gray, vp_road, road_anchors, rng)
    _draw_family(gray, vp_vertical, vertical_anchors, rng)
    return gray


def test_recovers_known_focal():
    gray = _synthetic_scene()
    estimate = estimate_focal_from_gray(gray, min_segments_per_family=6)
    assert estimate.accepted, f"rejected: {estimate.reason} meta={estimate.meta}"
    assert estimate.focal_px is not None
    relative_error = abs(estimate.focal_px - FOCAL) / FOCAL
    assert relative_error < 0.12, f"focal {estimate.focal_px:.0f} vs {FOCAL} (err {relative_error:.2%})"


def test_rejects_blank_scene():
    gray = np.full((HEIGHT, WIDTH), 60, dtype=np.uint8)
    estimate = estimate_focal_from_gray(gray)
    assert not estimate.accepted
    assert estimate.focal_px is None


def test_rejects_single_family():
    rng = np.random.default_rng(3)
    gray = np.full((HEIGHT, WIDTH), 40, dtype=np.uint8)
    d_road = np.array([0.66, 0.08, 0.75])
    vp = _vanishing_point(d_road / np.linalg.norm(d_road))
    _draw_family(gray, vp, [(60 + 90 * i, 250 + 33 * i) for i in range(12)], rng)
    estimate = estimate_focal_from_gray(gray)
    assert not estimate.accepted
