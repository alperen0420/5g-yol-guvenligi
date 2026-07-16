from pipeline.runtime.cabin_objects import bbox_center_inside
from pipeline.runtime.cabin_objects import bbox_iou
from pipeline.runtime.cabin_objects import build_cabin_exclusion_regions
from pipeline.runtime.cabin_objects import filter_cabin_object_detections
from pipeline.runtime.cabin_objects import normalize_cabin_label
from pipeline.runtime.components import ObjectDetectionResult
from pipeline.schemas import BoundingBox


def test_normalize_cabin_label_maps_known_labels() -> None:
    assert normalize_cabin_label("tissue box") == "cabin:tissue_box"
    assert normalize_cabin_label("child-seat") == "cabin:child_seat"
    assert normalize_cabin_label("Hand Bag") == "cabin:handbag"
    assert normalize_cabin_label("computer") == "cabin:computer"
    assert normalize_cabin_label("laptop computer") == "cabin:laptop"
    assert normalize_cabin_label("notebook computer") == "cabin:laptop"
    assert normalize_cabin_label("plush toy") == "cabin:toy"
    assert normalize_cabin_label("Teddy Bear") == "cabin:toy"


def test_normalize_cabin_label_rejects_blacklist() -> None:
    assert normalize_cabin_label("cell phone") is None
    assert normalize_cabin_label("cigarette") is None
    assert normalize_cabin_label("person") is None


def test_bbox_helpers_work() -> None:
    first = BoundingBox(x_min=10, y_min=10, x_max=30, y_max=30)
    second = BoundingBox(x_min=20, y_min=20, x_max=40, y_max=40)
    assert round(bbox_iou(first, second), 3) == 0.143
    assert bbox_center_inside(first, BoundingBox(x_min=0, y_min=0, x_max=25, y_max=25)) is True


def test_build_cabin_exclusion_regions_collects_roi_and_boxes() -> None:
    face_bbox = BoundingBox(x_min=10, y_min=10, x_max=30, y_max=30)
    phone_box = ObjectDetectionResult(label="cell phone", confidence=0.9, bbox=BoundingBox(x_min=40, y_min=40, x_max=55, y_max=60))
    cigarette_box = ObjectDetectionResult(label="cigarette", confidence=0.9, bbox=BoundingBox(x_min=70, y_min=50, x_max=78, y_max=58))
    regions = build_cabin_exclusion_regions(
        face_anchor_bbox=face_bbox,
        driver_roi_bbox=None,
        phone_search_roi=None,
        mouth_roi=None,
        phone_boxes=[phone_box],
        cigarette_boxes=[cigarette_box],
    )
    assert regions == [face_bbox, phone_box.bbox, cigarette_box.bbox]


def test_filter_cabin_object_detections_rejects_overlap_and_blacklist() -> None:
    overlapping_box = ObjectDetectionResult(
        label="bottle",
        confidence=0.8,
        bbox=BoundingBox(x_min=12, y_min=12, x_max=32, y_max=32),
    )
    clean_box = ObjectDetectionResult(
        label="book",
        confidence=0.7,
        bbox=BoundingBox(x_min=60, y_min=60, x_max=100, y_max=110),
    )
    blacklisted_box = ObjectDetectionResult(
        label="phone",
        confidence=0.9,
        bbox=BoundingBox(x_min=140, y_min=60, x_max=170, y_max=100),
    )
    filtered, stats = filter_cabin_object_detections(
        [overlapping_box, clean_box, blacklisted_box],
        [BoundingBox(x_min=10, y_min=10, x_max=30, y_max=30)],
        exclusion_iou_threshold=0.15,
    )
    assert [box.label for box in filtered] == ["cabin:book"]
    assert stats.rejected_overlap == 1
    assert stats.rejected_blacklist == 1
    assert stats.post_filter_overlap_violations == 0


def test_filter_cabin_object_detections_rejects_geometry_and_disabled_labels() -> None:
    vehicle_bbox = BoundingBox(x_min=0, y_min=0, x_max=200, y_max=200)
    huge_laptop = ObjectDetectionResult(
        label="laptop",
        confidence=0.8,
        bbox=BoundingBox(x_min=10, y_min=20, x_max=170, y_max=180),
    )
    child_seat = ObjectDetectionResult(
        label="child seat",
        confidence=0.7,
        bbox=BoundingBox(x_min=50, y_min=60, x_max=100, y_max=120),
    )
    toy = ObjectDetectionResult(
        label="toy",
        confidence=0.65,
        bbox=BoundingBox(x_min=70, y_min=70, x_max=95, y_max=95),
    )
    filtered, stats = filter_cabin_object_detections(
        [huge_laptop, child_seat, toy],
        [],
        exclusion_iou_threshold=0.15,
        vehicle_bbox=vehicle_bbox,
        disabled_labels={"cabin:child_seat"},
        max_box_area_ratio=0.20,
        max_box_width_ratio=0.55,
        max_box_height_ratio=0.55,
    )
    assert [box.label for box in filtered] == ["cabin:toy"]
    assert stats.rejected_disabled == 1
    assert stats.rejected_geometry == 1


def test_filter_cabin_object_detections_deduplicates_synonym_boxes() -> None:
    teddy_bear = ObjectDetectionResult(
        label="teddy bear",
        confidence=0.72,
        bbox=BoundingBox(x_min=50, y_min=50, x_max=100, y_max=100),
    )
    plush_toy = ObjectDetectionResult(
        label="plush toy",
        confidence=0.61,
        bbox=BoundingBox(x_min=51, y_min=51, x_max=101, y_max=101),
    )

    filtered, stats = filter_cabin_object_detections(
        [plush_toy, teddy_bear],
        [],
        exclusion_iou_threshold=0.15,
    )

    assert len(filtered) == 1
    assert filtered[0].label == "cabin:toy"
    assert filtered[0].confidence == 0.72
    assert stats.rejected_duplicate == 1
