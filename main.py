"""Official TEKNOFEST single-video delivery entrypoint."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

OFFICIAL_INPUT_PATH = Path("/app/data/input/video.mp4")
OFFICIAL_OUTPUT_PATH = Path("/app/data/output/results.json")
OFFICIAL_WORK_DIR = Path("/app/data/output/runtime")
OFFICIAL_MODEL_ROOT = Path("/app/models")
DEFAULT_CONFIG_PATH = ROOT / "configs" / "runtime.yaml"
WEIGHTS_MANIFEST_PATH = ROOT / "weights_manifest.json"

PipelineRunner = Callable[..., None]
ResultsExporter = Callable[..., dict[str, Any]]
ModelLayoutPreparer = Callable[..., list[Path]]
SeatbeltSelector = Callable[..., list[dict[str, Any]]]
PassengerSelector = Callable[..., list[dict[str, Any]]]
VehicleSummarySelector = Callable[..., list[dict[str, Any]]]
SemanticActionSelector = Callable[..., list[dict[str, Any]]]
NativePlateSelector = Callable[..., list[dict[str, Any]]]
VideoPreparer = Callable[..., Path]


def run_delivery(
    *,
    input_path: Path | str = OFFICIAL_INPUT_PATH,
    output_path: Path | str = OFFICIAL_OUTPUT_PATH,
    work_dir: Path | str = OFFICIAL_WORK_DIR,
    config_path: Path | str = DEFAULT_CONFIG_PATH,
    model_root: Path | str = OFFICIAL_MODEL_ROOT,
    calibration_mode: str = "none",
    run_pipeline: PipelineRunner | None = None,
    export_results: ResultsExporter | None = None,
    prepare_models: ModelLayoutPreparer | None = None,
    run_seatbelt_selector: SeatbeltSelector | None = None,
    run_passenger_selector: PassengerSelector | None = None,
    run_vehicle_summary_selector: VehicleSummarySelector | None = None,
    run_semantic_action_selector: SemanticActionSelector | None = None,
    run_native_plate_selector: NativePlateSelector | None = None,
    prepare_video: VideoPreparer | None = None,
) -> dict[str, Any]:
    """Run the canonical single-video inference flow and write results.json."""

    input_path = Path(input_path)
    output_path = Path(output_path)
    work_dir = Path(work_dir)
    config_path = Path(config_path)
    model_root = Path(model_root)

    if not input_path.exists():
        raise FileNotFoundError(f"input video not found: {input_path}")
    if not config_path.exists():
        raise FileNotFoundError(f"runtime config not found: {config_path}")

    if prepare_models is None:
        from pipeline.delivery.model_layout import ensure_delivery_model_layout

        prepare_models = ensure_delivery_model_layout
    if run_pipeline is None:
        from pipeline.runtime.offline_runner import run_offline_pipeline

        run_pipeline = run_offline_pipeline
    if export_results is None:
        from pipeline.delivery.teknofest_results import export_teknofest_results

        export_results = export_teknofest_results
    if run_seatbelt_selector is None:
        from pipeline.delivery.seatbelt_selector import run_seatbelt_selector
    if run_passenger_selector is None:
        from pipeline.delivery.passenger_selector import run_passenger_selector
    if run_vehicle_summary_selector is None:
        from pipeline.delivery.vehicle_summary_selector import run_vehicle_summary_selector
    if run_semantic_action_selector is None:
        from pipeline.delivery.semantic_action_selector import run_semantic_action_selector
    if run_native_plate_selector is None:
        from pipeline.delivery.native_plate_selector import run_native_plate_selector
    if prepare_video is None:
        from pipeline.delivery.video_preprocessor import prepare_analysis_video

        prepare_video = prepare_analysis_video

    delivery_started = time.monotonic()
    stage_started = time.monotonic()
    prepare_models(
        manifest_path=WEIGHTS_MANIFEST_PATH,
        source_root=model_root,
        app_root=ROOT,
    )
    _log_stage("model_layout", stage_started)

    stage_started = time.monotonic()
    analysis_input_path = Path(prepare_video(input_path=input_path, work_dir=work_dir))
    _log_stage("video_normalization", stage_started)

    run_dir = work_dir / input_path.stem
    stage_started = time.monotonic()
    run_pipeline(
        input_path=analysis_input_path,
        config_path=config_path,
        output_dir=run_dir,
        calibration_mode=calibration_mode,
        collect_annotations=False,
        write_annotated=False,
    )
    _log_stage("core_pipeline", stage_started)
    stage_started = time.monotonic()
    native_plate_events = run_native_plate_selector(
        input_path=input_path,
        analysis_input_path=analysis_input_path,
        app_root=ROOT,
        config_path=config_path,
        run_dir=run_dir,
    )
    _log_stage("native_plate_selector", stage_started)
    stage_started = time.monotonic()
    passenger_events = run_passenger_selector(
        input_path=analysis_input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    _log_stage("passenger_selector", stage_started)
    stage_started = time.monotonic()
    seatbelt_events = run_seatbelt_selector(
        input_path=analysis_input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    _log_stage("seatbelt_selector", stage_started)
    stage_started = time.monotonic()
    vehicle_summary_events = run_vehicle_summary_selector(
        input_path=analysis_input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    _log_stage("vehicle_summary_selector", stage_started)
    stage_started = time.monotonic()
    semantic_action_events = _run_optional_semantic_action_selector(
        run_semantic_action_selector,
        input_path=analysis_input_path,
        app_root=ROOT,
        config_path=config_path,
        run_dir=run_dir,
    )
    _log_stage("semantic_action_selector", stage_started)
    stage_started = time.monotonic()
    result = export_results(
        run_dir=run_dir,
        output_path=output_path,
        video_id=input_path.name,
        extra_events=(
            vehicle_summary_events
            + native_plate_events
            + seatbelt_events
            + passenger_events
            + semantic_action_events
        ),
    )
    _log_stage("results_export", stage_started)
    print(f"stage=delivery_total seconds={time.monotonic() - delivery_started:.3f}", flush=True)
    return result


def _log_stage(name: str, started_at: float) -> None:
    print(f"stage={name} seconds={time.monotonic() - started_at:.3f}", flush=True)


def _run_optional_semantic_action_selector(
    selector: SemanticActionSelector,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Keep the canonical result path available if the optional verifier fails."""

    try:
        return selector(**kwargs)
    except Exception as exc:  # noqa: BLE001 - optional semantic evidence must fail closed.
        print(
            "semantic_action_selector status=skipped "
            f"reason={type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return []


def main() -> int:
    try:
        run_delivery()
    except Exception as exc:  # noqa: BLE001 - official runner must return a clear non-zero failure.
        print(f"delivery failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
