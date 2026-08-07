from pipeline.runtime.cigarette_roi import bbox_center_ratios
from pipeline.runtime.cigarette_roi import expand_bbox_within_region
from pipeline.runtime.cigarette_roi import is_edge_pinned
from pipeline.runtime.cigarette_roi import make_mouth_roi
from pipeline.schemas import BoundingBox


def test_expand_bbox_within_region_expands_evenly() -> None:
    bbox = BoundingBox(x_min=40, y_min=40, x_max=60, y_max=80)
    region = BoundingBox(x_min=0, y_min=0, x_max=100, y_max=100)
    expanded = expand_bbox_within_region(
        bbox,
        expand_ratio=0.10,
        region_bbox=region,
        frame_shape=(100, 100, 3),
    )
    assert expanded == BoundingBox(x_min=38, y_min=36, x_max=62, y_max=84)


def test_make_mouth_roi_clips_to_region() -> None:
    face = BoundingBox(x_min=80, y_min=20, x_max=100, y_max=50)
    region = BoundingBox(x_min=60, y_min=0, x_max=110, y_max=90)
    mouth = make_mouth_roi(face, region_bbox=region, frame_shape=(90, 120, 3))
    assert mouth.x_min >= region.x_min
    assert mouth.x_max <= region.x_max
    assert mouth.y_min >= region.y_min
    assert mouth.y_max <= region.y_max


def test_make_mouth_roi_expands_toward_face_direction() -> None:
    face = BoundingBox(x_min=40, y_min=20, x_max=60, y_max=50)
    region = BoundingBox(x_min=0, y_min=0, x_max=120, y_max=90)
    neutral = make_mouth_roi(face, face_direction=None, region_bbox=region, frame_shape=(90, 120, 3))
    right = make_mouth_roi(face, face_direction="sag", region_bbox=region, frame_shape=(90, 120, 3))
    left = make_mouth_roi(face, face_direction="sol", region_bbox=region, frame_shape=(90, 120, 3))
    assert right.x_max > neutral.x_max
    assert left.x_min < neutral.x_min


def test_bbox_center_ratios_returns_normalized_center() -> None:
    bbox = BoundingBox(x_min=20, y_min=30, x_max=40, y_max=50)
    roi = BoundingBox(x_min=0, y_min=0, x_max=100, y_max=100)
    center_x_ratio, center_y_ratio = bbox_center_ratios(bbox, roi)
    assert center_x_ratio == 0.30
    assert center_y_ratio == 0.40


def test_is_edge_pinned_detects_outer_band() -> None:
    roi = BoundingBox(x_min=0, y_min=0, x_max=100, y_max=100)
    left_pinned = BoundingBox(x_min=2, y_min=40, x_max=8, y_max=60)
    centered = BoundingBox(x_min=40, y_min=40, x_max=60, y_max=60)
    assert is_edge_pinned(left_pinned, roi)
    assert not is_edge_pinned(centered, roi)
