"""Unified motion-weaving state for reckless lateral vehicle motion."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from pipeline.schemas import BoundingBox


@dataclass(slots=True)
class MotionWeavingConfig:
    enabled: bool = True
    lateral_enabled: bool = True
    lateral_min_reversals: int = 3
    lateral_amplitude_car_widths: float = 0.6
    lateral_smooth_window: int = 7
    rapid_enabled: bool = True
    rapid_window_ms: float = 1800.0
    rapid_min_step_car_widths: float = 0.01
    rapid_min_window_amplitude_car_widths: float = 0.30
    rapid_min_flips: int = 2
    rapid_hold_ms: float = 900.0
    rapid_max_width_change_ratio: float = 0.20
    rapid_edge_margin_ratio: float = 0.05
    heading_enabled: bool = True
    heading_window_ms: float = 900.0
    heading_min_delta_deg: float = 4.0
    heading_min_amplitude_deg: float = 12.0
    heading_min_flips: int = 2
    heading_hold_ms: float = 700.0

    @classmethod
    def from_runtime_config(cls, config: dict[str, Any] | None) -> "MotionWeavingConfig":
        settings = dict(config or {})
        rapid_settings = dict(settings.get("rapid_swerving") or {})
        enabled = bool(settings.get("enabled", True))
        return cls(
            enabled=enabled,
            lateral_enabled=enabled and bool(settings.get("lateral_enabled", True)),
            lateral_min_reversals=max(1, int(settings.get("min_reversals", 3))),
            lateral_amplitude_car_widths=float(settings.get("amplitude_car_widths", 0.6)),
            lateral_smooth_window=max(3, int(settings.get("smooth_window", 7))),
            rapid_enabled=enabled and bool(rapid_settings.get("enabled", True)),
            rapid_window_ms=float(rapid_settings.get("window_ms", 1800.0)),
            rapid_min_step_car_widths=float(rapid_settings.get("min_step_car_widths", 0.01)),
            rapid_min_window_amplitude_car_widths=float(
                rapid_settings.get("min_window_amplitude_car_widths", 0.30)
            ),
            rapid_min_flips=max(1, int(rapid_settings.get("min_flips", 2))),
            rapid_hold_ms=float(rapid_settings.get("hold_ms", 900.0)),
            rapid_max_width_change_ratio=float(rapid_settings.get("max_width_change_ratio", 0.20)),
            rapid_edge_margin_ratio=max(0.0, float(rapid_settings.get("edge_margin_ratio", 0.05))),
            heading_enabled=enabled and bool(settings.get("heading_enabled", True)),
            heading_window_ms=float(settings.get("heading_window_ms", 900.0)),
            heading_min_delta_deg=float(settings.get("heading_min_delta_deg", 4.0)),
            heading_min_amplitude_deg=float(settings.get("heading_min_amplitude_deg", 12.0)),
            heading_min_flips=max(1, int(settings.get("heading_min_flips", 2))),
            heading_hold_ms=float(settings.get("heading_hold_ms", 700.0)),
        )


@dataclass(frozen=True, slots=True)
class MotionWeavingResult:
    active: bool
    signals: tuple[str, ...] = ()
    score: float = 0.0
    lateral_reversals: int = 0
    rapid_flips: int = 0
    heading_flips: int = 0


@dataclass(frozen=True, slots=True)
class _RapidSample:
    timestamp_ms: int
    center_x: float
    width: float


@dataclass(frozen=True, slots=True)
class _HeadingSample:
    timestamp_ms: int
    heading_deg: float


class MotionWeavingState:
    def __init__(self, config: MotionWeavingConfig | None = None) -> None:
        self.config = config or MotionWeavingConfig()
        self._lateral_history: dict[str, deque[float]] = {}
        self._rapid_history: dict[str, deque[_RapidSample]] = {}
        self._rapid_until: dict[str, float] = {}
        self._heading_history: dict[str, deque[_HeadingSample]] = {}
        self._heading_until: dict[str, float] = {}

    def reset(self) -> None:
        self._lateral_history.clear()
        self._rapid_history.clear()
        self._rapid_until.clear()
        self._heading_history.clear()
        self._heading_until.clear()

    def clear(self, track_id: str) -> None:
        self._lateral_history.pop(track_id, None)
        self._rapid_history.pop(track_id, None)
        self._rapid_until.pop(track_id, None)
        self._heading_history.pop(track_id, None)
        self._heading_until.pop(track_id, None)

    def update(
        self,
        track_id: str,
        timestamp_ms: int,
        vehicle_bbox: BoundingBox | None,
        frame_width: int | None,
        kinematic_metrics: Any | None,
    ) -> MotionWeavingResult:
        if not self.config.enabled:
            return MotionWeavingResult(active=False)

        lateral_active, lateral_reversals = self._update_lateral(track_id, vehicle_bbox, frame_width)
        rapid_active, rapid_flips = self._update_rapid(
            track_id,
            timestamp_ms,
            vehicle_bbox,
            frame_width,
        )
        heading_active, heading_flips = self._update_heading(
            track_id,
            timestamp_ms,
            kinematic_metrics,
        )

        signals: list[str] = []
        if lateral_active:
            signals.append("lateral_oscillation")
        if rapid_active:
            signals.append("rapid_swerving")
        if heading_active:
            signals.append("heading_swerving")

        lateral_score = lateral_reversals / max(1.0, float(self.config.lateral_min_reversals))
        rapid_score = rapid_flips / max(1.0, float(self.config.rapid_min_flips))
        heading_score = heading_flips / max(1.0, float(self.config.heading_min_flips))
        score = min(
            1.0,
            max(
                lateral_score if lateral_active else 0.0,
                rapid_score if rapid_active else 0.0,
                heading_score if heading_active else 0.0,
            ),
        )
        return MotionWeavingResult(
            active=bool(signals),
            signals=tuple(signals),
            score=score,
            lateral_reversals=lateral_reversals,
            rapid_flips=rapid_flips,
            heading_flips=heading_flips,
        )

    def _update_lateral(
        self,
        track_id: str,
        vehicle_bbox: BoundingBox | None,
        frame_width: int | None,
    ) -> tuple[bool, int]:
        if not self.config.lateral_enabled or vehicle_bbox is None:
            return False, 0

        width = max(1.0, float(vehicle_bbox.x_max - vehicle_bbox.x_min))
        center_x = (vehicle_bbox.x_min + vehicle_bbox.x_max) / 2.0
        if frame_width:
            center_x -= float(frame_width) / 2.0
        history = self._lateral_history.setdefault(track_id, deque(maxlen=256))
        history.append(center_x / width)
        if len(history) < self.config.lateral_smooth_window:
            return False, 0

        reversals = self._reversals(
            list(history),
            smooth_window=self.config.lateral_smooth_window,
            amplitude=self.config.lateral_amplitude_car_widths,
        )
        return reversals >= self.config.lateral_min_reversals, reversals

    def _update_rapid(
        self,
        track_id: str,
        timestamp_ms: int,
        vehicle_bbox: BoundingBox | None,
        frame_width: int | None,
    ) -> tuple[bool, int]:
        if not self.config.rapid_enabled:
            return False, 0

        hold_until = self._rapid_until.get(track_id)
        hold_active = hold_until is not None and float(timestamp_ms) <= hold_until
        if hold_until is not None and not hold_active:
            self._rapid_until.pop(track_id, None)
        sample, invalid_edge = self._rapid_sample(
            timestamp_ms,
            vehicle_bbox,
            frame_width,
            edge_margin_ratio=self.config.rapid_edge_margin_ratio,
        )
        if invalid_edge:
            self._rapid_history.pop(track_id, None)
            self._rapid_until.pop(track_id, None)
            return False, 0
        if sample is None:
            return hold_active, 0

        history = self._rapid_history.setdefault(track_id, deque(maxlen=128))
        history.append(sample)
        window_start_ms = int(timestamp_ms) - int(self.config.rapid_window_ms)
        while history and history[0].timestamp_ms < window_start_ms:
            history.popleft()
        if len(history) < 4:
            return hold_active, 0

        flips = self._rapid_flips(
            list(history),
            min_step_car_widths=self.config.rapid_min_step_car_widths,
            min_window_amplitude_car_widths=self.config.rapid_min_window_amplitude_car_widths,
            max_width_change_ratio=self.config.rapid_max_width_change_ratio,
        )
        if flips >= self.config.rapid_min_flips:
            self._rapid_until[track_id] = float(timestamp_ms) + self.config.rapid_hold_ms
            return True, flips
        return hold_active, flips if hold_active else 0

    def _update_heading(
        self,
        track_id: str,
        timestamp_ms: int,
        kinematic_metrics: Any | None,
    ) -> tuple[bool, int]:
        if not self.config.heading_enabled:
            return False, 0

        hold_until = self._heading_until.get(track_id)
        hold_active = hold_until is not None and float(timestamp_ms) <= hold_until
        if hold_until is not None and not hold_active:
            self._heading_until.pop(track_id, None)
        heading_deg = getattr(kinematic_metrics, "heading_deg", None)
        if heading_deg is None:
            return hold_active, 0

        history = self._heading_history.setdefault(track_id, deque(maxlen=128))
        history.append(_HeadingSample(timestamp_ms=int(timestamp_ms), heading_deg=float(heading_deg)))
        window_start_ms = int(timestamp_ms) - int(self.config.heading_window_ms)
        while history and history[0].timestamp_ms < window_start_ms:
            history.popleft()
        if len(history) < 4:
            return hold_active, 0

        samples = list(history)
        headings = [sample.heading_deg for sample in samples]
        if (max(headings) - min(headings)) < self.config.heading_min_amplitude_deg:
            return hold_active, 0

        flips = self._heading_flips(
            samples,
            min_delta_deg=self.config.heading_min_delta_deg,
        )
        if flips >= self.config.heading_min_flips:
            self._heading_until[track_id] = float(timestamp_ms) + self.config.heading_hold_ms
            return True, flips
        return hold_active, flips if hold_active else 0

    @staticmethod
    def _rapid_sample(
        timestamp_ms: int,
        vehicle_bbox: BoundingBox | None,
        frame_width: int | None,
        *,
        edge_margin_ratio: float,
    ) -> tuple[_RapidSample | None, bool]:
        if vehicle_bbox is None:
            return None, False
        if frame_width is not None and frame_width > 0 and edge_margin_ratio > 0.0:
            margin_px = float(frame_width) * float(edge_margin_ratio)
            if float(vehicle_bbox.x_min) <= margin_px or float(vehicle_bbox.x_max) >= float(frame_width) - margin_px:
                return None, True
        width = float(vehicle_bbox.x_max - vehicle_bbox.x_min)
        if width <= 1.0:
            return None, False
        center_x = float((vehicle_bbox.x_min + vehicle_bbox.x_max) / 2.0)
        return _RapidSample(timestamp_ms=int(timestamp_ms), center_x=center_x, width=width), False

    @staticmethod
    def _rapid_flips(
        samples: list[_RapidSample],
        *,
        min_step_car_widths: float,
        min_window_amplitude_car_widths: float,
        max_width_change_ratio: float,
    ) -> int:
        if len(samples) < 4:
            return 0
        widths = np.asarray([sample.width for sample in samples], dtype=float)
        median_width = float(np.median(widths))
        if median_width <= 1.0:
            return 0
        amplitude = (max(sample.center_x for sample in samples) - min(sample.center_x for sample in samples)) / median_width
        if amplitude < min_window_amplitude_car_widths:
            return 0

        signs: list[int] = []
        for previous, current in zip(samples, samples[1:], strict=False):
            mean_width = (previous.width + current.width) / 2.0
            if mean_width <= 1.0:
                return 0
            width_change_ratio = abs(current.width - previous.width) / mean_width
            if width_change_ratio > max_width_change_ratio:
                return 0
            delta_car_widths = (current.center_x - previous.center_x) / mean_width
            if abs(delta_car_widths) >= min_step_car_widths:
                signs.append(1 if delta_car_widths > 0 else -1)
        flips = 0
        previous_sign = 0
        for sign in signs:
            if previous_sign and sign != previous_sign:
                flips += 1
            previous_sign = sign
        return flips

    @staticmethod
    def _heading_flips(samples: list[_HeadingSample], *, min_delta_deg: float) -> int:
        signs: list[int] = []
        for previous, current in zip(samples, samples[1:], strict=False):
            delta = current.heading_deg - previous.heading_deg
            if abs(delta) >= min_delta_deg:
                signs.append(1 if delta > 0 else -1)
        flips = 0
        previous_sign = 0
        for sign in signs:
            if previous_sign and sign != previous_sign:
                flips += 1
            previous_sign = sign
        return flips

    @staticmethod
    def _reversals(values: list[float], *, smooth_window: int, amplitude: float) -> int:
        if not values:
            return 0
        series = np.asarray(values, dtype=float)
        if len(series) >= smooth_window:
            series = MotionWeavingState._edge_padded_moving_average(series, smooth_window)
        reversals = 0
        last_extremum = float(series[0])
        direction = 0
        for index in range(1, len(series)):
            delta = series[index] - series[index - 1]
            new_direction = 1 if delta > 0 else (-1 if delta < 0 else direction)
            if new_direction != 0 and new_direction != direction:
                if abs(series[index - 1] - last_extremum) > amplitude:
                    reversals += 1
                    last_extremum = float(series[index - 1])
                direction = new_direction
        return reversals

    @staticmethod
    def _edge_padded_moving_average(series: np.ndarray, window: int) -> np.ndarray:
        window = max(1, int(window))
        if window <= 1 or len(series) < window:
            return series
        left = window // 2
        right = window - 1 - left
        padded = np.pad(series, (left, right), mode="edge")
        kernel = np.ones(window, dtype=float) / float(window)
        return np.convolve(padded, kernel, mode="valid")
