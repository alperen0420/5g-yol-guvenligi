"""Plate-metric monocular speed estimation for the canonical live runtime.

The metric scale comes from the known physical size of the Turkish license plate
(standard 520x110 mm), not from a hand-picked gate distance or zebra-stripe scale.
For every frame in which the plate is visible we measure its pixel width with
sub-pixel gradient edge snapping, recover the camera-frame depth via the pinhole
ray ``Z = f * W / w_px``, accumulate a short 3D trajectory per track, and fit the
speed over a sliding time window. If a calibrated/auto-estimated focal is not
available, the estimator can use an explicit average camera profile expressed as
horizontal FOV. If the plate is too small or there are too few clean
observations, the estimator yields nothing and the caller leaves speed
unavailable.

This is a faithful, dependency-light (numpy + opencv) port of the offline
``speed_module`` plate-metric pipeline, reorganised for incremental per-track use.
The offline tool localised the plate with a fragile brightness/aspect heuristic;
here the plate box is supplied by the runtime's YOLO plate detector and only the
sub-pixel width refinement is reused, which is the part that gives metric-grade
width. The downstream math (ray depth, sliding-window speed) is unchanged.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from math import atan2, degrees, radians, tan
from typing import Any, Deque

import cv2
import numpy as np

PLATE_FULL_WIDTH_M = 0.520
PLATE_HEIGHT_M = 0.110


def focal_px_from_horizontal_fov(frame_width_px: int | float, horizontal_fov_deg: float) -> float:
    """Return pinhole focal length in pixels from horizontal field of view."""
    frame_width = float(frame_width_px)
    fov = float(horizontal_fov_deg)
    if frame_width <= 0.0:
        raise ValueError("frame_width_px must be positive")
    if not 10.0 <= fov <= 160.0:
        raise ValueError("horizontal_fov_deg must be between 10 and 160 degrees")
    return (frame_width * 0.5) / tan(radians(fov) * 0.5)


# ---------------------------------------------------------------------------
# Geometry helpers (ported verbatim from speed_module/plate_metric_speed.py)
# ---------------------------------------------------------------------------

def unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-9:
        return np.array([1.0, 0.0], dtype=np.float64)
    return vector / norm


def order_quad(points: np.ndarray) -> np.ndarray:
    """Order 4 points as TL, TR, BR, BL."""
    pts = np.asarray(points, dtype=np.float64).reshape(4, 2)
    sums = pts.sum(axis=1)
    diffs = pts[:, 0] - pts[:, 1]
    tl = pts[np.argmin(sums)]
    br = pts[np.argmax(sums)]
    tr = pts[np.argmax(diffs)]
    bl = pts[np.argmin(diffs)]
    return np.stack([tl, tr, br, bl])


def quad_metrics(quad: np.ndarray) -> tuple[float, float]:
    tl, tr, br, bl = quad
    width = (float(np.linalg.norm(tr - tl)) + float(np.linalg.norm(br - bl))) * 0.5
    height = (float(np.linalg.norm(bl - tl)) + float(np.linalg.norm(br - tr))) * 0.5
    return width, height


def bilinear_sample(channel: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Sample a single-channel float image at sub-pixel points (N,2)."""
    height, width = channel.shape[:2]
    x = np.clip(points[:, 0], 0.0, width - 1.001)
    y = np.clip(points[:, 1], 0.0, height - 1.001)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    fx = x - x0
    fy = y - y0
    top = channel[y0, x0] * (1 - fx) + channel[y0, x0 + 1] * fx
    bottom = channel[y0 + 1, x0] * (1 - fx) + channel[y0 + 1, x0 + 1] * fx
    return top * (1 - fy) + bottom * fy


def snap_edge_line(
    channel: np.ndarray,
    p_start: np.ndarray,
    p_end: np.ndarray,
    outward: np.ndarray,
    search_px: float,
    sample_count: int = 13,
    pick: str = "innermost",
) -> np.ndarray | None:
    """Snap one quad edge to a significant inside->outside intensity drop.

    Samples perpendicular profiles along the edge, finds the sub-pixel location
    of a significant negative-going gradient on each, then robust-fits a line.
    Gradient extrema stay centred under symmetric motion blur, so this is far
    more stable than binary-threshold contours.
    """
    step = 0.5
    offsets = np.arange(-search_px, search_px + 1e-6, step)
    snapped: list[np.ndarray] = []
    for fraction in np.linspace(0.12, 0.88, sample_count):
        anchor = p_start + (p_end - p_start) * fraction
        points = anchor[None, :] + outward[None, :] * offsets[:, None]
        profile = bilinear_sample(channel, points)
        # edge-padded smoothing: zero padding would fake huge drops at the ends
        profile = np.convolve(np.pad(profile, 2, mode="edge"), np.ones(3) / 3.0, mode="same")[2:-2]
        gradient = np.gradient(profile)
        strongest = float(np.min(gradient))
        if strongest > -2.0:
            continue
        significant = np.flatnonzero(gradient <= 0.60 * strongest)
        lobes: list[list[int]] = [[int(significant[0])]]
        for value in significant[1:]:
            if int(value) <= lobes[-1][-1] + 3:
                lobes[-1].append(int(value))
            else:
                lobes.append([int(value)])
        lobe = lobes[0] if pick == "innermost" else lobes[-1]
        index = lobe[int(np.argmin(gradient[lobe]))]
        if index <= 1 or index >= len(offsets) - 2:
            continue
        # parabola refinement around the extremum
        y0, y1, y2 = gradient[index - 1], gradient[index], gradient[index + 1]
        denominator = y0 - 2.0 * y1 + y2
        shift = 0.5 * (y0 - y2) / denominator if abs(denominator) > 1e-9 else 0.0
        shift = float(np.clip(shift, -1.0, 1.0))
        snapped.append(anchor + outward * (offsets[index] + shift * step))
    if len(snapped) < max(5, sample_count // 2):
        return None
    points = np.asarray(snapped)
    for _ in range(2):
        mean = points.mean(axis=0)
        _u, _s, vh = np.linalg.svd(points - mean)
        direction = vh[0]
        normal = np.array([-direction[1], direction[0]])
        residuals = (points - mean) @ normal
        mad = float(np.median(np.abs(residuals))) + 1e-9
        keep = np.abs(residuals) <= 3.5 * 1.4826 * mad
        if int(keep.sum()) < 4:
            break
        points = points[keep]
    mean = points.mean(axis=0)
    _u, _s, vh = np.linalg.svd(points - mean)
    direction = vh[0]
    normal = np.array([-direction[1], direction[0]])
    return np.array([normal[0], normal[1], -float(normal @ mean)], dtype=np.float64)


def snap_left_edge_blue_band(
    frame: np.ndarray,
    quad: np.ndarray,
    sample_count: int = 11,
) -> np.ndarray | None:
    """Snap the left edge to the outer boundary of the saturated blue TR band.

    The band forms a bright bump in a blue-weighted saturation profile between
    the white plate face (low saturation) and the dark bumper (low saturation).
    The outer half-maximum of that bump is the full-plate left boundary and is
    insensitive to grayscale thresholds and to symmetric motion blur.
    """
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0].astype(np.float64)
    blue_score = hsv[:, :, 1].astype(np.float64)
    blue_score[(hue < 90.0) | (hue > 145.0)] = 0.0

    width_px, _ = quad_metrics(quad)
    tl, _tr, _br, bl = quad
    edge_dir = unit(tl - bl)
    outward = np.array([edge_dir[1], -edge_dir[0]])
    center_dir = quad.mean(axis=0) - (tl + bl) * 0.5
    if float(outward @ center_dir) > 0:
        outward = -outward

    step = 0.5
    offsets = np.arange(-0.06 * width_px, 0.17 * width_px + 1e-6, step)
    snapped: list[np.ndarray] = []
    for fraction in np.linspace(0.18, 0.82, sample_count):
        anchor = bl + (tl - bl) * fraction
        points = anchor[None, :] + outward[None, :] * offsets[:, None]
        profile = bilinear_sample(blue_score, points)
        profile = np.convolve(np.pad(profile, 2, mode="edge"), np.ones(5) / 5.0, mode="same")[2:-2]
        peak_index = int(np.argmax(profile))
        peak = float(profile[peak_index])
        if peak < 45.0:
            continue
        half = 0.5 * peak
        outer = None
        for index in range(peak_index, len(offsets) - 1):
            if profile[index + 1] < half <= profile[index]:
                ratio = (profile[index] - half) / max(profile[index] - profile[index + 1], 1e-9)
                outer = offsets[index] + ratio * step
                break
        if outer is None:
            continue
        snapped.append(anchor + outward * outer)
    if len(snapped) < 5:
        return None
    points = np.asarray(snapped)
    for _ in range(2):
        mean = points.mean(axis=0)
        _u, _s, vh = np.linalg.svd(points - mean)
        direction = vh[0]
        normal = np.array([-direction[1], direction[0]])
        residuals = (points - mean) @ normal
        mad = float(np.median(np.abs(residuals))) + 1e-9
        keep = np.abs(residuals) <= 3.5 * 1.4826 * mad
        if int(keep.sum()) < 4:
            break
        points = points[keep]
    mean = points.mean(axis=0)
    _u, _s, vh = np.linalg.svd(points - mean)
    direction = vh[0]
    normal = np.array([-direction[1], direction[0]])
    return np.array([normal[0], normal[1], -float(normal @ mean)], dtype=np.float64)


def intersect_two_lines(l1: np.ndarray, l2: np.ndarray) -> np.ndarray | None:
    cross = np.cross(
        np.array([l1[0], l1[1], l1[2]], dtype=np.float64),
        np.array([l2[0], l2[1], l2[2]], dtype=np.float64),
    )
    if abs(cross[2]) < 1e-12:
        return None
    return cross[:2] / cross[2]


def refine_quad_gradient(frame: np.ndarray, quad: np.ndarray) -> np.ndarray | None:
    """Snap left/right plate edges to blue-channel gradient maxima.

    The blue channel is bright on both the white plate face and the blue TR band
    but dark on the surrounding bumper/holder, so the strongest drop is the
    *outer* plate boundary on every side. The resulting quad therefore measures
    the full standard 520x110 mm plate, blue band included, independent of
    binarisation thresholds. Top/bottom stay on the seed quad: the metric only
    needs a stable width and the holder bars make vertical snapping unreliable.
    """
    blue = frame[:, :, 0].astype(np.float64)
    width_px, _ = quad_metrics(quad)
    tl, tr, br, bl = quad

    left_line = snap_left_edge_blue_band(frame, quad)
    if left_line is None:
        edge_dir = unit(tl - bl)
        outward = np.array([edge_dir[1], -edge_dir[0]])
        if float(outward @ (quad.mean(axis=0) - (tl + bl) * 0.5)) > 0:
            outward = -outward
        left_line = snap_edge_line(blue, bl, tl, outward, max(6.0, 0.13 * width_px), pick="outermost")
    if left_line is None:
        return None

    edge_dir = unit(br - tr)
    outward = np.array([-edge_dir[1], edge_dir[0]])
    if float(outward @ (np.array([1.0, 0.0]))) < 0:
        outward = -outward
    right_line = snap_edge_line(blue, tr, br, outward, max(5.0, 0.06 * width_px), pick="innermost")
    if right_line is None:
        return None

    top_line = np.cross([tl[0], tl[1], 1.0], [tr[0], tr[1], 1.0])
    top_line = top_line / max(float(np.linalg.norm(top_line[:2])), 1e-12)
    bottom_line = np.cross([br[0], br[1], 1.0], [bl[0], bl[1], 1.0])
    bottom_line = bottom_line / max(float(np.linalg.norm(bottom_line[:2])), 1e-12)

    corners = [
        intersect_two_lines(left_line, top_line),
        intersect_two_lines(top_line, right_line),
        intersect_two_lines(right_line, bottom_line),
        intersect_two_lines(bottom_line, left_line),
    ]
    if any(c is None for c in corners):
        return None
    refined = np.asarray(corners, dtype=np.float64)
    if np.max(np.linalg.norm(refined - quad, axis=1)) > max(10.0, 0.17 * width_px):
        return None
    new_w, new_h = quad_metrics(refined)
    if new_h <= 2.0 or not 3.4 <= new_w / new_h <= 6.6:
        return None
    return refined


def oriented_seed_from_box(
    frame: np.ndarray,
    xyxy: tuple[float, float, float, float],
    *,
    pad_frac: float = 0.12,
) -> np.ndarray | None:
    """Fit a snug, correctly-oriented plate quad inside a YOLO plate box.

    The YOLO plate box is axis-aligned and often too tall (it includes the
    holder/frame above and below the plate, giving an aspect of ~2.8 instead of
    the real ~4.7). Feeding that loose box straight to ``refine_quad_gradient``
    makes it keep the wrong top/bottom and the aspect/corner gates reject it.
    Here we threshold the (already plate-dominated) box region, take the
    minAreaRect of the brightest plate contour, and return its oriented corners,
    so the downstream gradient refinement starts from a tight ~4.7-aspect seed —
    the same kind of seed the classic detector produced. Returns ``None`` if no
    plausible plate rectangle is found, so the caller can fall back to the box.
    """
    x1, y1, x2, y2 = xyxy
    box_w = float(x2 - x1)
    box_h = float(y2 - y1)
    if box_w < 16.0 or box_h < 6.0:
        return None
    pad_x = int(round(pad_frac * box_w))
    pad_y = int(round(pad_frac * box_h))
    rx1 = max(0, int(round(x1)) - pad_x)
    ry1 = max(0, int(round(y1)) - pad_y)
    rx2 = min(frame.shape[1], int(round(x2)) + pad_x)
    ry2 = min(frame.shape[0], int(round(y2)) + pad_y)
    roi = frame[ry1:ry2, rx1:rx2]
    if roi.size == 0 or roi.shape[0] < 8 or roi.shape[1] < 16:
        return None
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 7), np.uint8))
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    expected_plate_area = box_w * (box_w / 4.7)
    best_quad: np.ndarray | None = None
    best_score = 0.0
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < 0.12 * expected_plate_area:
            continue
        rect = cv2.minAreaRect(contour)
        (rw, rh) = rect[1]
        if rw <= 1.0 or rh <= 1.0:
            continue
        long_side, short_side = max(rw, rh), min(rw, rh)
        aspect = long_side / short_side
        if not 2.8 <= aspect <= 7.5:
            continue
        if long_side < 0.45 * box_w:
            continue
        quad = order_quad(cv2.boxPoints(rect))
        edge = unit(quad[1] - quad[0])
        if abs(degrees(atan2(float(edge[1]), float(edge[0])))) > 25.0:
            continue
        score = area * (1.0 - abs(aspect - 4.7) / 6.0)
        if score > best_score:
            best_score = score
            best_quad = quad
    if best_quad is None:
        return None
    return best_quad.astype(np.float64) + np.array([rx1, ry1], dtype=np.float64)


# ---------------------------------------------------------------------------
# Depth + speed math
# ---------------------------------------------------------------------------

def ray_position(
    center: np.ndarray,
    width_px: float,
    focal_px: float,
    principal: np.ndarray,
    plate_w_m: float,
) -> np.ndarray:
    """Camera-frame 3D position of the plate centre from its pixel width.

    ``Z = f * W / w_px`` is the pinhole relation for a fronto-parallel segment of
    known metric width ``W``; the centre back-projects along its image ray.
    """
    z = focal_px * plate_w_m / max(width_px, 1e-6)
    x = (float(center[0]) - principal[0]) / focal_px * z
    y = (float(center[1]) - principal[1]) / focal_px * z
    return np.array([x, y, z], dtype=np.float64)


def reject_outliers(times: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """Boolean mask of inliers based on per-axis quadratic residuals."""
    keep = np.ones(len(times), dtype=bool)
    if len(times) < 8:
        return keep
    t0 = times - times.mean()
    for axis in range(positions.shape[1]):
        coeffs = np.polyfit(t0, positions[:, axis], 2)
        residuals = positions[:, axis] - np.polyval(coeffs, t0)
        mad = float(np.median(np.abs(residuals - np.median(residuals)))) + 1e-9
        keep &= np.abs(residuals - np.median(residuals)) <= 5.0 * 1.4826 * mad
    return keep


def smooth_positions(times: np.ndarray, positions: np.ndarray, half_window_s: float = 0.15) -> np.ndarray:
    smoothed = np.empty_like(positions)
    for index, t in enumerate(times):
        mask = np.abs(times - t) <= half_window_s
        if int(mask.sum()) >= 3:
            tt = times[mask] - t
            for k in range(positions.shape[1]):
                coeffs = np.polyfit(tt, positions[mask][:, k], 1)
                smoothed[index, k] = coeffs[1]
        else:
            smoothed[index] = positions[index]
    return smoothed


def sliding_speeds(times: np.ndarray, positions: np.ndarray, window_s: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if len(times) < 4:
        return rows
    start = float(times[0])
    end = float(times[-1])
    step = max(window_s / 6.0, 0.04)
    t = start
    while t + window_s <= end + 1e-9:
        mask = (times >= t) & (times <= t + window_s)
        if int(mask.sum()) >= 5:
            tt = times[mask]
            span = float(tt[-1] - tt[0])
            if span >= window_s * 0.55:
                velocity = np.array(
                    [np.polyfit(tt, positions[mask][:, k], 1)[0] for k in range(positions.shape[1])],
                    dtype=np.float64,
                )
                rows.append(
                    {
                        "t_center_s": round(t + window_s / 2.0, 3),
                        "speed_mps": round(float(np.linalg.norm(velocity)), 4),
                        "speed_kmh": round(float(np.linalg.norm(velocity)) * 3.6, 3),
                        "samples": int(mask.sum()),
                    }
                )
        t += step
    return rows


# ---------------------------------------------------------------------------
# Incremental per-track estimator
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class PlateMetricSpeedResult:
    speed_kmh: float
    speed_kmh_max: float
    speed_kmh_median: float
    speed_kmh_current: float
    observation_count: int
    window_count: int
    accelerating: bool
    focal_px_effective: float
    focal_source: str | None
    status: str = "ok"


@dataclass(slots=True)
class _PlateTrack:
    times_s: Deque[float] = field(default_factory=deque)
    positions: Deque[np.ndarray] = field(default_factory=deque)
    widths_px: Deque[float] = field(default_factory=deque)
    plate_width_m: float | None = None


def _bbox_to_xyxy(plate_bbox: Any) -> tuple[float, float, float, float] | None:
    """Accept a BoundingBox-like object or a 4-tuple; return (x1, y1, x2, y2)."""
    if plate_bbox is None:
        return None
    if hasattr(plate_bbox, "x_min"):
        return (
            float(plate_bbox.x_min),
            float(plate_bbox.y_min),
            float(plate_bbox.x_max),
            float(plate_bbox.y_max),
        )
    try:
        x1, y1, x2, y2 = plate_bbox
        return float(x1), float(y1), float(x2), float(y2)
    except (TypeError, ValueError):
        return None


class PlateMetricSpeedEstimator:
    """Incremental plate-metric speed, fail-closed.

    Call :meth:`update` once per frame with the track id, timestamp, the YOLO
    plate bounding box (in ``source_frame`` pixel coordinates), and the full-res
    BGR frame the box was measured on. Returns a :class:`PlateMetricSpeedResult`
    once enough clean observations accumulate, otherwise ``None``. When
    ``focal_px`` is not configured the estimator is disabled and always returns
    ``None`` so the caller leaves speed unavailable.

    ``focal_px`` is a property of the specific camera + resolution it was
    calibrated on. If frames arrive at a different width than
    ``focal_calibration_frame_width_px`` the focal is rescaled linearly, because
    focal in pixels scales with the sensor sampling. For a brand-new camera the
    runtime first tries orthogonal vanishing-point auto-focal; if that fails and
    ``default_horizontal_fov_deg`` is configured, this estimator derives the
    focal from that explicit average camera profile.
    """

    def __init__(
        self,
        *,
        focal_px: float | None,
        plate_width_m: float = PLATE_FULL_WIDTH_M,
        focal_calibration_frame_width_px: float | None = None,
        default_horizontal_fov_deg: float | None = None,
        min_plate_width_px: float = 28.0,
        min_plate_aspect_ratio: float = 2.0,
        max_plate_aspect_ratio: float = 8.5,
        window_s: float = 0.6,
        min_observations: int = 8,
        min_windows: int = 3,
        history_seconds: float = 2.5,
        require_gradient_refine: bool = True,
        max_speed_kmh: float = 200.0,
        short_window_enabled: bool = False,
        short_min_observations: int = 4,
        short_min_duration_s: float = 0.20,
        short_max_segment_ratio: float = 2.0,
    ) -> None:
        self.focal_px = None if not focal_px or focal_px <= 0 else float(focal_px)
        self.default_horizontal_fov_deg = (
            None if default_horizontal_fov_deg is None else float(default_horizontal_fov_deg)
        )
        if self.default_horizontal_fov_deg is not None:
            focal_px_from_horizontal_fov(1.0, self.default_horizontal_fov_deg)
        self.focal_source = (
            "configured"
            if self.focal_px is not None
            else ("default_hfov" if self.default_horizontal_fov_deg is not None else None)
        )
        self.plate_width_m = float(plate_width_m)
        self.focal_calibration_frame_width_px = (
            None if not focal_calibration_frame_width_px else float(focal_calibration_frame_width_px)
        )
        self.min_plate_width_px = float(min_plate_width_px)
        self.min_plate_aspect_ratio = max(1.0, float(min_plate_aspect_ratio))
        self.max_plate_aspect_ratio = max(self.min_plate_aspect_ratio + 0.1, float(max_plate_aspect_ratio))
        self.window_s = float(window_s)
        self.min_observations = max(5, int(min_observations))
        self.min_windows = max(1, int(min_windows))
        self.history_seconds = float(history_seconds)
        self.require_gradient_refine = bool(require_gradient_refine)
        self.max_speed_kmh = float(max_speed_kmh)
        self.short_window_enabled = bool(short_window_enabled)
        # Short-window speed is for short, fast passes, not for two-frame bbox
        # jitter. Four observations over a real temporal span gives the
        # consistency checks enough information to reject camera shake.
        self.short_min_observations = max(4, int(short_min_observations))
        self.short_min_duration_s = max(0.25, float(short_min_duration_s))
        self.short_max_segment_ratio = max(1.0, float(short_max_segment_ratio))
        self._tracks: dict[str, _PlateTrack] = {}

    @property
    def enabled(self) -> bool:
        return self.focal_px is not None or self.default_horizontal_fov_deg is not None

    def reset_track(self, track_id: str) -> None:
        self._tracks.pop(str(track_id), None)

    def reset_all_tracks(self) -> None:
        self._tracks.clear()

    def set_focal(
        self,
        focal_px: float,
        calibration_frame_width_px: float | None,
        *,
        source: str = "configured",
    ) -> None:
        """Install a focal (e.g. auto-estimated per camera) and restart history.

        Existing per-track trajectories were built with the old focal and would
        mix scales, so they are discarded.
        """
        if float(focal_px) <= 0.0:
            raise ValueError("focal_px must be positive")
        self.focal_px = float(focal_px)
        self.focal_calibration_frame_width_px = (
            None if not calibration_frame_width_px else float(calibration_frame_width_px)
        )
        self.focal_source = str(source)
        self.reset_all_tracks()

    def _effective_focal(self, frame_width_px: int) -> float:
        if self.focal_px is None:
            if self.default_horizontal_fov_deg is None:
                raise RuntimeError("plate-metric focal is unavailable")
            return focal_px_from_horizontal_fov(frame_width_px, self.default_horizontal_fov_deg)
        if self.focal_calibration_frame_width_px is None:
            return self.focal_px
        return self.focal_px * (float(frame_width_px) / self.focal_calibration_frame_width_px)

    def _measure_plate(
        self,
        source_frame: np.ndarray,
        xyxy: tuple[float, float, float, float],
    ) -> tuple[np.ndarray, float] | None:
        """Return (center_xy, width_px) for the plate, sub-pixel refined when possible.

        The YOLO box is axis-aligned and usually too tall, so we first try to fit
        a snug oriented quad inside it; that oriented quad is the seed the
        gradient refinement needs. We fall back to the raw axis-aligned box only
        if the oriented fit fails, and to the box width itself only if gradient
        refinement is not required.
        """
        x1, y1, x2, y2 = xyxy
        axis_seed = order_quad(
            np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float64)
        )
        oriented = oriented_seed_from_box(source_frame, xyxy)
        for seed in ([oriented, axis_seed] if oriented is not None else [axis_seed]):
            refined = refine_quad_gradient(source_frame, seed)
            if refined is not None:
                width_px, height_px = quad_metrics(refined)
                if not self._valid_plate_shape(width_px, height_px):
                    continue
                return refined.mean(axis=0), float(width_px)
        if self.require_gradient_refine:
            return None
        # gradient refinement not required: prefer the snug oriented seed width
        seed = oriented if oriented is not None else axis_seed
        width_px, height_px = quad_metrics(seed)
        if not self._valid_plate_shape(width_px, height_px):
            return None
        return seed.mean(axis=0), float(width_px)

    def _valid_plate_shape(self, width_px: float, height_px: float) -> bool:
        if width_px <= 0.0 or height_px <= 0.0:
            return False
        aspect = float(width_px) / max(1e-6, float(height_px))
        return self.min_plate_aspect_ratio <= aspect <= self.max_plate_aspect_ratio

    def update(
        self,
        track_id: str,
        timestamp_ms: float,
        plate_bbox: Any,
        source_frame: np.ndarray,
        *,
        plate_width_m: float | None = None,
    ) -> PlateMetricSpeedResult | None:
        if not self.enabled:
            return None
        xyxy = _bbox_to_xyxy(plate_bbox)
        if xyxy is None or source_frame is None or source_frame.ndim != 3:
            return None

        frame_h, frame_w = source_frame.shape[:2]
        focal = self._effective_focal(frame_w)
        principal = np.array([frame_w * 0.5, frame_h * 0.5], dtype=np.float64)

        measured = self._measure_plate(source_frame, xyxy)
        track = self._tracks.setdefault(str(track_id), _PlateTrack())
        effective_plate_width_m = float(plate_width_m) if plate_width_m and plate_width_m > 0 else self.plate_width_m
        if track.plate_width_m is not None and abs(track.plate_width_m - effective_plate_width_m) > 1e-6:
            track.times_s.clear()
            track.positions.clear()
            track.widths_px.clear()
        track.plate_width_m = effective_plate_width_m
        if measured is not None:
            center, width_px = measured
            if width_px >= self.min_plate_width_px:
                t_s = float(timestamp_ms) / 1000.0
                position = ray_position(center, width_px, focal, principal, effective_plate_width_m)
                track.times_s.append(t_s)
                track.positions.append(position)
                track.widths_px.append(width_px)
                self._prune(track)

        return self._compute(track, focal)

    def _prune(self, track: _PlateTrack) -> None:
        if not track.times_s:
            return
        latest = track.times_s[-1]
        while track.times_s and (latest - track.times_s[0]) > self.history_seconds:
            track.times_s.popleft()
            track.positions.popleft()
            track.widths_px.popleft()

    def _compute(self, track: _PlateTrack, focal: float) -> PlateMetricSpeedResult | None:
        minimum_observations = self.min_observations
        if self.short_window_enabled:
            minimum_observations = min(minimum_observations, self.short_min_observations)
        if len(track.times_s) < minimum_observations:
            return None
        times = np.asarray(track.times_s, dtype=np.float64)
        positions = np.asarray(track.positions, dtype=np.float64)
        widths = np.asarray(track.widths_px, dtype=np.float64)

        order = np.argsort(times)
        times, positions, widths = times[order], positions[order], widths[order]

        # temporal width consistency: drop frames whose plate width disagrees
        # with the local median (a misdetection injects a spurious depth jump)
        keep = np.ones(len(times), dtype=bool)
        for index in range(len(times)):
            mask = np.abs(times - times[index]) <= 0.35
            local_median = float(np.median(widths[mask]))
            keep[index] = abs(widths[index] - local_median) <= max(6.0, 0.12 * local_median)
        if int(keep.sum()) < minimum_observations:
            return None
        times, positions = times[keep], positions[keep]

        inliers = reject_outliers(times, positions)
        if int(inliers.sum()) < minimum_observations:
            return None
        times, positions = times[inliers], positions[inliers]

        if len(times) < self.min_observations:
            return self._compute_short_window(times, positions, focal)

        smoothed = smooth_positions(times, positions)
        windows = sliding_speeds(times, smoothed, self.window_s)
        if len(windows) < self.min_windows:
            return self._compute_short_window(times, positions, focal)

        speeds = np.asarray([row["speed_kmh"] for row in windows], dtype=np.float64)
        if not np.all(np.isfinite(speeds)) or float(np.max(speeds)) > self.max_speed_kmh:
            return None

        third = max(1, len(speeds) // 3)
        accelerating = bool(float(np.mean(speeds[-third:])) > float(np.mean(speeds[:third])) * 1.15)
        return PlateMetricSpeedResult(
            speed_kmh=float(np.median(speeds)),
            speed_kmh_max=float(np.max(speeds)),
            speed_kmh_median=float(np.median(speeds)),
            speed_kmh_current=float(speeds[-1]),
            observation_count=int(len(times)),
            window_count=int(len(windows)),
            accelerating=accelerating,
            focal_px_effective=float(focal),
            focal_source=self.focal_source,
        )

    def _compute_short_window(
        self,
        times: np.ndarray,
        positions: np.ndarray,
        focal: float,
    ) -> PlateMetricSpeedResult | None:
        if not self.short_window_enabled or len(times) < self.short_min_observations:
            return None
        duration_s = float(times[-1] - times[0])
        if duration_s < self.short_min_duration_s:
            return None

        segment_speeds: list[float] = []
        for previous_time, current_time, previous_position, current_position in zip(
            times[:-1],
            times[1:],
            positions[:-1],
            positions[1:],
            strict=False,
        ):
            delta_t = float(current_time - previous_time)
            if delta_t <= 1e-6:
                return None
            delta_m = float(np.linalg.norm(current_position - previous_position))
            segment_speeds.append((delta_m / delta_t) * 3.6)
        if len(segment_speeds) < self.short_min_observations - 1:
            return None

        speeds = np.asarray(segment_speeds, dtype=np.float64)
        if not np.all(np.isfinite(speeds)):
            return None
        speed_max = float(np.max(speeds))
        speed_min = float(np.min(speeds))
        if speed_max > self.max_speed_kmh:
            return None
        if speed_max >= 2.0 and (speed_max / max(0.1, speed_min)) > self.short_max_segment_ratio:
            return None

        velocity = np.array(
            [np.polyfit(times, positions[:, axis], 1)[0] for axis in range(positions.shape[1])],
            dtype=np.float64,
        )
        speed_kmh = float(np.linalg.norm(velocity) * 3.6)
        if not np.isfinite(speed_kmh) or speed_kmh > self.max_speed_kmh:
            return None
        median_speed = float(np.median(speeds))
        larger = max(speed_kmh, median_speed)
        smaller = max(0.1, min(speed_kmh, median_speed))
        if larger >= 2.0 and (larger / smaller) > self.short_max_segment_ratio:
            return None

        return PlateMetricSpeedResult(
            speed_kmh=float(speed_kmh),
            speed_kmh_max=speed_max,
            speed_kmh_median=median_speed,
            speed_kmh_current=float(speeds[-1]),
            observation_count=int(len(times)),
            window_count=1,
            accelerating=False,
            focal_px_effective=float(focal),
            focal_source=self.focal_source,
            status="short_window",
        )
