from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
MAIN_PATH = ROOT / "main.py"


def _load_main_module():
    spec = importlib.util.spec_from_file_location("delivery_main", MAIN_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_official_paths_match_delivery_contract() -> None:
    delivery_main = _load_main_module()

    assert delivery_main.OFFICIAL_INPUT_PATH == Path("/app/data/input/video.mp4")
    assert delivery_main.OFFICIAL_OUTPUT_PATH == Path("/app/data/output/results.json")
    assert delivery_main.OFFICIAL_MODEL_ROOT == Path("/app/models")


def test_run_delivery_processes_single_official_video(tmp_path: Path) -> None:
    delivery_main = _load_main_module()
    input_path = tmp_path / "video_001.mp4"
    output_path = tmp_path / "output" / "results.json"
    work_dir = tmp_path / "runtime"
    config_path = tmp_path / "runtime.yaml"
    model_root = tmp_path / "models"
    input_path.write_bytes(b"fake video")
    config_path.write_text("runtime: test\n", encoding="utf-8")
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_prepare_models(**kwargs: object) -> list[Path]:
        calls.append(("prepare", kwargs))
        return []

    def fake_run_pipeline(**kwargs: object) -> None:
        calls.append(("run", kwargs))
        run_dir = Path(kwargs["output_dir"])
        run_dir.mkdir(parents=True, exist_ok=True)
        event = {
            "video_or_stream_id": "internal-name.mp4",
            "track_id": 1,
            "ts_ms": 1200,
            "analysis_scope": "detailed",
            "vehicle_type": "suv",
            "vehicle_type_conf": 0.82,
            "vehicle_color": "mavi",
            "vehicle_color_conf": 0.76,
            "plate_text": "34ABC123",
            "ocr_conf": 0.91,
            "behavior_label": "phone_call",
            "behavior_conf": 0.88,
            "derived_labels": ["phone_call"],
        }
        (run_dir / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")

    def fake_run_seatbelt_selector(**kwargs: object) -> list[dict[str, object]]:
        calls.append(("seatbelt", kwargs))
        return []

    def fake_run_passenger_selector(**kwargs: object) -> list[dict[str, object]]:
        calls.append(("passenger", kwargs))
        return []

    def fake_run_vehicle_summary_selector(**kwargs: object) -> list[dict[str, object]]:
        calls.append(("vehicle-summary", kwargs))
        return []

    def fake_run_semantic_action_selector(**kwargs: object) -> list[dict[str, object]]:
        calls.append(("semantic-action", kwargs))
        return []

    def fake_run_native_plate_selector(**kwargs: object) -> list[dict[str, object]]:
        calls.append(("native-plate", kwargs))
        return []

    result = delivery_main.run_delivery(
        input_path=input_path,
        output_path=output_path,
        work_dir=work_dir,
        config_path=config_path,
        model_root=model_root,
        run_pipeline=fake_run_pipeline,
        prepare_models=fake_prepare_models,
        run_seatbelt_selector=fake_run_seatbelt_selector,
        run_passenger_selector=fake_run_passenger_selector,
        run_vehicle_summary_selector=fake_run_vehicle_summary_selector,
        run_semantic_action_selector=fake_run_semantic_action_selector,
        run_native_plate_selector=fake_run_native_plate_selector,
        prepare_video=lambda **kwargs: Path(kwargs["input_path"]),
    )

    assert calls == [
        (
            "prepare",
            {
                "manifest_path": delivery_main.WEIGHTS_MANIFEST_PATH,
                "source_root": model_root,
                "app_root": delivery_main.ROOT,
            },
        ),
        (
            "run",
            {
                "input_path": input_path,
                "config_path": config_path,
                "output_dir": work_dir / "video_001",
                "calibration_mode": "none",
                "collect_annotations": False,
                "write_annotated": False,
            },
        ),
        (
            "native-plate",
            {
                "input_path": input_path,
                "analysis_input_path": input_path,
                "app_root": delivery_main.ROOT,
                "config_path": config_path,
                "run_dir": work_dir / "video_001",
            },
        ),
        (
            "passenger",
            {
                "input_path": input_path,
                "app_root": delivery_main.ROOT,
                "run_dir": work_dir / "video_001",
            },
        ),
        (
            "seatbelt",
            {
                "input_path": input_path,
                "app_root": delivery_main.ROOT,
                "run_dir": work_dir / "video_001",
            },
        ),
        (
            "vehicle-summary",
            {
                "input_path": input_path,
                "app_root": delivery_main.ROOT,
                "run_dir": work_dir / "video_001",
            },
        ),
        (
            "semantic-action",
            {
                "input_path": input_path,
                "app_root": delivery_main.ROOT,
                "config_path": config_path,
                "run_dir": work_dir / "video_001",
            },
        ),
    ]
    assert result["video_id"] == "video_001.mp4"
    assert result["arac_bilgisi"]["tip"] == "suv"
    assert result["arac_bilgisi"]["renk"] == "mavi"
    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.2,
            "kategori": "sofor_eylemi",
            "etiket": "telefonla_konusma",
            "confidence_score": 0.88,
        }
    ]
    assert json.loads(output_path.read_text(encoding="utf-8")) == result


def test_optional_semantic_selector_failure_is_fail_closed(capsys: pytest.CaptureFixture[str]) -> None:
    delivery_main = _load_main_module()

    def broken_selector(**_: object) -> list[dict[str, object]]:
        raise RuntimeError("semantic model unavailable")

    events = delivery_main._run_optional_semantic_action_selector(
        broken_selector,
        input_path=Path("video.mp4"),
        app_root=Path("."),
        config_path=Path("runtime.yaml"),
        run_dir=Path("runtime"),
    )

    assert events == []
    assert "semantic_action_selector status=skipped" in capsys.readouterr().err


def test_run_delivery_maps_seatbelt_selector_event_to_official_violation(tmp_path: Path) -> None:
    delivery_main = _load_main_module()
    input_path = tmp_path / "video_001.mp4"
    output_path = tmp_path / "output" / "results.json"
    work_dir = tmp_path / "runtime"
    config_path = tmp_path / "runtime.yaml"
    model_root = tmp_path / "models"
    input_path.write_bytes(b"fake video")
    config_path.write_text("runtime: test\n", encoding="utf-8")

    def fake_run_pipeline(**kwargs: object) -> None:
        run_dir = Path(kwargs["output_dir"])
        run_dir.mkdir(parents=True, exist_ok=True)
        event = {
            "video_or_stream_id": "internal-name.mp4",
            "track_id": 1,
            "ts_ms": 1200,
            "analysis_scope": "detailed",
            "vehicle_type": "suv",
            "vehicle_type_conf": 0.82,
            "vehicle_color": "mavi",
            "vehicle_color_conf": 0.76,
            "plate_text": "34ABC123",
            "ocr_conf": 0.91,
            "behavior_label": "normal",
            "behavior_conf": 0.0,
            "derived_labels": ["normal"],
        }
        (run_dir / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")

    def fake_run_seatbelt_selector(**_: object) -> list[dict[str, object]]:
        return [
            {
                "video_or_stream_id": "video_001.mp4",
                "track_id": "seatbelt",
                "ts_ms": 2500,
                "behavior_label": "normal",
                "behavior_conf": 0.0,
                "derived_labels": ["seatbelt:absent"],
                "derived_confidences": {"seatbelt:absent": 0.83},
            }
        ]

    result = delivery_main.run_delivery(
        input_path=input_path,
        output_path=output_path,
        work_dir=work_dir,
        config_path=config_path,
        model_root=model_root,
        run_pipeline=fake_run_pipeline,
        prepare_models=lambda **_: [],
        run_seatbelt_selector=fake_run_seatbelt_selector,
        run_passenger_selector=lambda **_: [],
        run_vehicle_summary_selector=lambda **_: [],
        run_semantic_action_selector=lambda **_: [],
        run_native_plate_selector=lambda **_: [],
        prepare_video=lambda **kwargs: Path(kwargs["input_path"]),
    )

    assert result["tespitler"] == [
        {
            "zaman_saniye": 2.5,
            "kategori": "sofor_eylemi",
            "etiket": "emniyet_kemeri_ihlali",
            "confidence_score": 0.83,
        }
    ]
    assert json.loads(output_path.read_text(encoding="utf-8")) == result


def test_run_delivery_maps_passenger_selector_events_to_official_yolcular(tmp_path: Path) -> None:
    delivery_main = _load_main_module()
    input_path = tmp_path / "video_001.mp4"
    output_path = tmp_path / "output" / "results.json"
    work_dir = tmp_path / "runtime"
    config_path = tmp_path / "runtime.yaml"
    model_root = tmp_path / "models"
    input_path.write_bytes(b"fake video")
    config_path.write_text("runtime: test\n", encoding="utf-8")

    def fake_run_pipeline(**kwargs: object) -> None:
        run_dir = Path(kwargs["output_dir"])
        run_dir.mkdir(parents=True, exist_ok=True)
        event = {
            "video_or_stream_id": "internal-name.mp4",
            "track_id": 1,
            "ts_ms": 1200,
            "analysis_scope": "detailed",
            "vehicle_type": "suv",
            "vehicle_type_conf": 0.82,
            "vehicle_color": "mavi",
            "vehicle_color_conf": 0.76,
            "plate_text": "34ABC123",
            "ocr_conf": 0.91,
            "behavior_label": "normal",
            "behavior_conf": 0.0,
            "derived_labels": ["normal"],
        }
        (run_dir / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")

    def fake_run_passenger_selector(**_: object) -> list[dict[str, object]]:
        return [
            {
                "video_or_stream_id": "video_001.mp4",
                "track_id": "passenger",
                "ts_ms": 3000,
                "behavior_label": "normal",
                "behavior_conf": 0.0,
                "derived_labels": ["passenger:rear_left", "passenger:rear_right"],
                "derived_confidences": {
                    "passenger:rear_left": 0.86,
                    "passenger:rear_right": 0.82,
                },
            }
        ]

    result = delivery_main.run_delivery(
        input_path=input_path,
        output_path=output_path,
        work_dir=work_dir,
        config_path=config_path,
        model_root=model_root,
        run_pipeline=fake_run_pipeline,
        prepare_models=lambda **_: [],
        run_seatbelt_selector=lambda **_: [],
        run_passenger_selector=fake_run_passenger_selector,
        run_vehicle_summary_selector=lambda **_: [],
        run_semantic_action_selector=lambda **_: [],
        run_native_plate_selector=lambda **_: [],
        prepare_video=lambda **kwargs: Path(kwargs["input_path"]),
    )

    assert result["tespitler"] == [
        {
            "zaman_saniye": 3.0,
            "kategori": "yolcular",
            "etiket": "arka_koltuk_1",
            "confidence_score": 0.86,
        },
        {
            "zaman_saniye": 3.0,
            "kategori": "yolcular",
            "etiket": "arka_koltuk_2",
            "confidence_score": 0.82,
        },
    ]
    assert json.loads(output_path.read_text(encoding="utf-8")) == result


def test_run_delivery_fails_fast_when_input_video_is_missing(tmp_path: Path) -> None:
    delivery_main = _load_main_module()

    with pytest.raises(FileNotFoundError, match="input video not found"):
        delivery_main.run_delivery(
            input_path=tmp_path / "missing.mp4",
            output_path=tmp_path / "results.json",
            work_dir=tmp_path / "runtime",
            config_path=tmp_path / "runtime.yaml",
            run_pipeline=lambda **_: None,
            prepare_models=lambda **_: [],
            run_seatbelt_selector=lambda **_: [],
            run_passenger_selector=lambda **_: [],
            run_vehicle_summary_selector=lambda **_: [],
            run_semantic_action_selector=lambda **_: [],
            run_native_plate_selector=lambda **_: [],
        )
