import numpy as np

from pipeline.runtime import vehicle_color
from pipeline.runtime.vehicle_color import estimate_vehicle_color
from pipeline.schemas import BoundingBox


def _frame_with_vehicle_color(bgr: tuple[int, int, int]) -> tuple[np.ndarray, BoundingBox]:
    frame = np.zeros((120, 180, 3), dtype=np.uint8)
    bbox = BoundingBox(x_min=30, y_min=20, x_max=150, y_max=100)
    frame[bbox.y_min:bbox.y_max, bbox.x_min:bbox.x_max] = bgr
    return frame, bbox


def test_estimate_vehicle_color_maps_primary_body_colors():
    examples = [
        ((0, 0, 230), "kirmizi"),
        ((230, 0, 0), "mavi"),
        ((0, 220, 220), "sari"),
        ((40, 170, 40), "yesil"),
        ((0, 140, 255), "turuncu"),
    ]

    for bgr, expected in examples:
        frame, bbox = _frame_with_vehicle_color(bgr)
        result = estimate_vehicle_color(frame, bbox)
        assert result is not None
        assert result.color == expected
        assert 0.0 <= result.confidence <= 1.0


def test_estimate_vehicle_color_maps_neutral_body_colors():
    examples = [
        ((245, 245, 245), "beyaz"),
        ((8, 8, 8), "siyah"),
        ((125, 125, 125), "gri"),
    ]

    for bgr, expected in examples:
        frame, bbox = _frame_with_vehicle_color(bgr)
        result = estimate_vehicle_color(frame, bbox)
        assert result is not None
        assert result.color == expected


def test_estimate_vehicle_color_samples_central_body_region():
    frame = np.zeros((120, 180, 3), dtype=np.uint8)
    bbox = BoundingBox(x_min=30, y_min=20, x_max=150, y_max=100)
    frame[bbox.y_min:bbox.y_max, bbox.x_min:bbox.x_max] = (245, 245, 245)
    frame[45:75, 65:115] = (230, 0, 0)

    result = estimate_vehicle_color(frame, bbox)

    assert result is not None
    assert result.color == "mavi"


def test_normalize_vehicle_color_label_maps_hf_classes_to_official_schema():
    cases = {
        "yellow": "sari",
        "gold": "sari",
        "orange": "turuncu",
        "black": "siyah",
        "gray": "gri",
        "silver": "gri",
        "white": "beyaz",
        "blue": "mavi",
        "red": "kirmizi",
        "green": "yesil",
        "brown": "kahverengi",
        "tan": "kahverengi",
        "beige": "kahverengi",
    }
    for source, expected in cases.items():
        assert vehicle_color.normalize_vehicle_color_label(source) == expected
