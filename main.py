"""Official TEKNOFEST single-video delivery entrypoint."""

from __future__ import annotations

import sys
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

    prepare_models(
        manifest_path=WEIGHTS_MANIFEST_PATH,
        source_root=model_root,
        app_root=ROOT,
    )

    run_dir = work_dir / input_path.stem
    run_pipeline(
        input_path=input_path,
        config_path=config_path,
        output_dir=run_dir,
        calibration_mode=calibration_mode,
        collect_annotations=False,
        write_annotated=False,
    )
    passenger_events = run_passenger_selector(
        input_path=input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    seatbelt_events = run_seatbelt_selector(
        input_path=input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    vehicle_summary_events = run_vehicle_summary_selector(
        input_path=input_path,
        app_root=ROOT,
        run_dir=run_dir,
    )
    return export_results(
        run_dir=run_dir,
        output_path=output_path,
        video_id=input_path.name,
        extra_events=vehicle_summary_events + seatbelt_events + passenger_events,
    )


def main() -> int:
    try:
        run_delivery()
    except Exception as exc:  # noqa: BLE001 - official runner must return a clear non-zero failure.
        print(f"delivery failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
