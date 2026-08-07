from __future__ import annotations

import ast
import dataclasses
import functools
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace


NOTEBOOK_PATH = Path(__file__).parents[1] / "notebooks" / "faz2_finetune_colab.ipynb"


def _notebook_source() -> str:
    notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    assert notebook["nbformat"] == 4
    code = "\n\n".join(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    )
    ast.parse(code)
    return code


def _run_config_defaults(source: str) -> dict[str, object]:
    module = ast.parse(source)
    run_config = next(
        node
        for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == "RunConfig"
    )
    defaults: dict[str, object] = {}
    for node in run_config.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        if node.value is not None:
            try:
                defaults[node.target.id] = ast.literal_eval(node.value)
            except ValueError:
                continue
    return defaults


@functools.lru_cache(maxsize=1)
def _notebook_runtime_namespace() -> dict[str, object]:
    notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    namespace: dict[str, object] = {}
    for index in (1, 3, 5, 7, 9, 11, 13, 15):
        exec("".join(notebook["cells"][index]["source"]), namespace)
    return namespace


def _result(boxes: list[list[float]], scores: list[float], classes: list[int]) -> object:
    import torch

    return SimpleNamespace(
        boxes=SimpleNamespace(
            xyxy=torch.tensor(boxes, dtype=torch.float32).reshape((-1, 4)),
            conf=torch.tensor(scores, dtype=torch.float32),
            cls=torch.tensor(classes, dtype=torch.float32),
        )
    )


class _FakeModel:
    def __init__(self, results: list[object]) -> None:
        self.results = results
        self.calls: list[dict[str, object]] = []

    def predict(self, **kwargs: object) -> list[object]:
        self.calls.append(kwargs)
        return self.results


def test_l4_profile_uses_available_memory_without_changing_training_semantics() -> None:
    defaults = _run_config_defaults(_notebook_source())

    assert defaults["hardware_profile"] == "l4_fast"
    assert defaults["batch_size_driver"] == 24
    assert defaults["batch_size_cabin"] == 6
    assert defaults["batch_size_motion"] == 128
    assert defaults["dataloader_workers"] == 4
    assert defaults["prefetch_factor"] == 4
    assert defaults["pin_memory"] is True
    assert defaults["persistent_workers"] is True
    assert defaults["detector_half"] is True
    assert defaults["oom_batch_backoff"] is True
    assert defaults["use_local_scratch"] is True
    assert defaults["local_scratch_root"] == "/content/faz2_finetune_cache"

    assert defaults["sequence_frames"] == 12
    assert defaults["image_size"] == 224
    assert defaults["epochs_head"] == 12
    assert defaults["epochs_unfreeze"] == 8
    assert defaults["final_refit_epochs"] == 3
    assert defaults["inference_stride_s"] == 0.5


def test_l4_fast_profile_does_not_block_training_on_canonical_baselines() -> None:
    defaults = _run_config_defaults(_notebook_source())

    assert defaults["run_baseline"] is False
    assert defaults["create_stream_variant"] is False


def test_extraction_cache_is_not_invalidated_by_unrelated_git_commits() -> None:
    namespace = _notebook_runtime_namespace()
    config = namespace["RunConfig"]().validate()  # type: ignore[operator]
    video = SimpleNamespace(sha256="video-sha")
    ground_truth = SimpleNamespace(sha256="gt-sha")

    key = namespace["extraction_cache_key"](video, video, ground_truth, config)  # type: ignore[operator]

    assert isinstance(key, str)
    assert len(key) == 20
    assert "EXTRACTION_CACHE_VERSION" in _notebook_source()


def test_l4_profile_enables_asynchronous_cuda_input_pipeline() -> None:
    source = _notebook_source()

    required_fragments = (
        "torch.backends.cuda.matmul.allow_tf32 = config.allow_tf32",
        "torch.backends.cudnn.allow_tf32 = config.allow_tf32",
        "torch.backends.cudnn.benchmark = config.cudnn_benchmark",
        'torch.set_float32_matmul_precision("high")',
        "pin_memory=config.pin_memory",
        "persistent_workers=config.persistent_workers",
        "prefetch_factor=config.prefetch_factor",
        "non_blocking=config.pin_memory",
        "torch.cuda.OutOfMemoryError",
        "effective_batch_sizes",
    )
    for fragment in required_fragments:
        assert fragment in source


def test_l4_profile_works_on_local_ssd_and_publishes_durable_outputs_to_drive() -> None:
    source = _notebook_source()

    assert "scratch_root: Path" in source
    assert 'return self.scratch_root / "cache"' in source
    assert 'return self.scratch_root / "run"' in source
    assert 'return self.root / "runs" / self.run_id' in source
    assert "def sync_run_to_drive(" in source
    assert '"scratch_root": str(layout.scratch_root)' in source


def test_drive_publish_retries_transient_io_errors(monkeypatch, tmp_path: Path) -> None:
    namespace = _notebook_runtime_namespace()
    source = tmp_path / "source.bin"
    destination = tmp_path / "drive" / "destination.bin"
    source.write_bytes(b"faz2")
    real_copy2 = shutil.copy2
    calls = 0

    def flaky_copy2(source_path: Path, destination_path: Path) -> Path:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError(5, "simulated Drive I/O failure")
        return real_copy2(source_path, destination_path)

    monkeypatch.setattr(shutil, "copy2", flaky_copy2)
    namespace["publish_file_with_retry"](  # type: ignore[operator]
        source,
        destination,
        attempts=3,
        retry_delay_s=0.0,
    )

    assert calls == 3
    assert destination.read_bytes() == b"faz2"


def test_optional_drive_publish_does_not_abort_on_persistent_io_error(
    monkeypatch, tmp_path: Path
) -> None:
    namespace = _notebook_runtime_namespace()
    source = tmp_path / "contact-sheet.jpg"
    source.write_bytes(b"optional")

    def failed_copy2(_source_path: Path, _destination_path: Path) -> Path:
        raise OSError(5, "simulated persistent Drive I/O failure")

    monkeypatch.setattr(shutil, "copy2", failed_copy2)
    published = namespace["publish_optional_file"](  # type: ignore[operator]
        source,
        tmp_path / "drive" / "contact-sheet.jpg",
        attempts=2,
        retry_delay_s=0.0,
    )

    assert published is False


def test_run_tree_is_synced_from_local_scratch_to_durable_directory(tmp_path: Path) -> None:
    namespace = _notebook_runtime_namespace()
    layout = namespace["DriveLayout"](  # type: ignore[operator]
        tmp_path / "drive",
        "run-001",
        tmp_path / "scratch",
    )
    layout.create()
    artifact = layout.run_dir / "models" / "faz2_driver_adapter.pt"
    artifact.write_bytes(b"checkpoint")

    deferred = namespace["sync_run_to_drive"](layout, required=True)  # type: ignore[operator]

    assert deferred == []
    assert (layout.durable_run_dir / "models" / artifact.name).read_bytes() == b"checkpoint"


def test_colab_dependency_install_runs_from_repo_root_with_visible_errors() -> None:
    module = ast.parse(_notebook_source())
    bootstrap = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "bootstrap_colab"
    )
    pip_call = next(
        node
        for node in ast.walk(bootstrap)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_command"
        and node.args
        and isinstance(node.args[0], ast.List)
        and any(
            isinstance(item, ast.Constant) and item.value == "install"
            for item in node.args[0].elts
        )
    )
    command_values = {
        item.value
        for item in pip_call.args[0].elts
        if isinstance(item, ast.Constant)
    }
    cwd_keyword = next((item for item in pip_call.keywords if item.arg == "cwd"), None)

    assert cwd_keyword is not None
    assert isinstance(cwd_keyword.value, ast.Name)
    assert cwd_keyword.value.id == "repo_dir"
    assert "-q" not in command_values


def test_colab_dependency_upgrade_requires_one_clean_kernel_restart() -> None:
    source = _notebook_source()

    assert "def dependency_install_marker(repo_dir: Path) -> Path:" in source
    assert "if not dependency_marker.is_file():" in source
    assert 'atomic_write_text(dependency_marker, "ready\\n")' in source
    assert "os.kill(os.getpid(), signal.SIGKILL)" in source
    assert "dependency_marker.is_file()" in source


def test_colab_repairs_tensorflow_protobuf_and_preflights_critical_imports() -> None:
    source = _notebook_source()

    assert 'COLAB_PROTOBUF_REQUIREMENT = "protobuf>=5.28.0,<7"' in source
    assert "digest.update(COLAB_PROTOBUF_REQUIREMENT.encode())" in source
    assert "def verify_colab_runtime_imports(repo_dir: Path) -> None:" in source
    assert '"from google.protobuf import runtime_version"' in source
    assert '"import tensorflow"' in source
    assert '"import mediapipe"' in source
    assert "verify_colab_runtime_imports(repo_dir)" in source


def test_colab_uses_gpu_onnxruntime_and_requires_cuda_provider() -> None:
    source = _notebook_source()

    assert 'COLAB_ONNXRUNTIME_REQUIREMENT = "onnxruntime-gpu==1.19.2"' in source
    assert "digest.update(COLAB_ONNXRUNTIME_REQUIREMENT.encode())" in source
    assert '"uninstall", "-y", "onnxruntime"' in source
    assert '"--no-deps"' in source
    assert "COLAB_ONNXRUNTIME_REQUIREMENT" in source
    assert "CUDAExecutionProvider" in source
    assert "ort.get_available_providers()" in source


def test_baseline_emits_periodic_heartbeat_while_pipeline_runs() -> None:
    source = _notebook_source()

    assert "def stage_heartbeat(label: str, interval_s: float = 30.0):" in source
    assert 'with stage_heartbeat(f"baseline_{quality}"):' in source
    assert "status=running elapsed_seconds=" in source


def test_optional_baseline_validation_runs_after_adapter_training() -> None:
    module = ast.parse(_notebook_source())
    full_run = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_faz2_finetune"
    )
    baseline_assignment = next(
        node
        for node in ast.walk(full_run)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "run_baseline"
    )
    training_loop = next(
        node
        for node in ast.walk(full_run)
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and isinstance(node.iter.func, ast.Attribute)
        and isinstance(node.iter.func.value, ast.Name)
        and node.iter.func.value.id == "ROI_LABELS"
        and node.iter.func.attr == "items"
    )

    assert baseline_assignment.lineno > training_loop.lineno


def test_baseline_reuses_models_already_downloaded_and_verified_by_bootstrap() -> None:
    module = ast.parse(_notebook_source())
    run_baseline = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_baseline"
    )
    run_delivery_call = next(
        node
        for node in ast.walk(run_baseline)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_delivery"
    )
    prepare_models = next(
        (keyword.value for keyword in run_delivery_call.keywords if keyword.arg == "prepare_models"),
        None,
    )

    assert isinstance(prepare_models, ast.Name)
    assert prepare_models.id == "reuse_verified_repo_models"


def test_baseline_runs_canonical_pipeline_from_repository_root() -> None:
    module = ast.parse(_notebook_source())
    run_baseline = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_baseline"
    )
    working_directory_block = next(
        (
            node
            for node in ast.walk(run_baseline)
            if isinstance(node, ast.With)
            and any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Name)
                and item.context_expr.func.id == "working_directory"
                and len(item.context_expr.args) == 1
                and isinstance(item.context_expr.args[0], ast.Name)
                and item.context_expr.args[0].id == "repo_dir"
                for item in node.items
            )
        ),
        None,
    )

    assert working_directory_block is not None
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_delivery"
        for node in ast.walk(working_directory_block)
    )


def test_vehicle_detector_batches_clip_and_preserves_track_continuity() -> None:
    import numpy as np

    namespace = _notebook_runtime_namespace()
    config = namespace["RunConfig"]().validate()  # type: ignore[operator]
    extractor = namespace["RoiExtractor"](Path("."), config)  # type: ignore[operator]
    model = _FakeModel(
        [
            _result([[10, 10, 60, 60]], [0.9], [2]),
            _result([], [], []),
        ]
    )
    extractor.vehicle_model = model
    frames = [np.zeros((100, 100, 3), dtype=np.uint8) for _ in range(2)]

    selected = extractor.select_vehicles(frames)

    assert selected == [(10.0, 10.0, 60.0, 60.0)] * 2
    assert len(model.calls) == 1
    assert len(model.calls[0]["source"]) == 2  # type: ignore[arg-type]
    assert model.calls[0]["batch"] == 2
    assert model.calls[0]["half"] is True


def test_face_detector_batches_vehicle_crops_and_restores_frame_coordinates() -> None:
    import numpy as np

    namespace = _notebook_runtime_namespace()
    config = namespace["RunConfig"]().validate()  # type: ignore[operator]
    extractor = namespace["RoiExtractor"](Path("."), config)  # type: ignore[operator]
    model = _FakeModel([_result([[5, 6, 15, 16]], [0.8], [0])])
    extractor.face_model = model
    frames = [np.zeros((100, 100, 3), dtype=np.uint8) for _ in range(2)]

    selected = extractor.select_faces(frames, [(10, 10, 80, 80), None])

    assert selected == [(15.0, 16.0, 25.0, 26.0), None]
    assert len(model.calls) == 1
    assert len(model.calls[0]["source"]) == 1  # type: ignore[arg-type]
    assert model.calls[0]["batch"] == 1


def test_full_video_roi_passes_share_window_decode_and_detection(monkeypatch) -> None:
    import numpy as np

    namespace = _notebook_runtime_namespace()
    config = namespace["RunConfig"]().validate()  # type: ignore[operator]
    extractor = namespace["RoiExtractor"](Path("."), config)  # type: ignore[operator]
    calls = {"capture": 0, "vehicle": 0, "face": 0}

    class FakeCapture:
        def __init__(self, _path: str) -> None:
            calls["capture"] += 1

        def isOpened(self) -> bool:
            return True

        def release(self) -> None:
            return None

    monkeypatch.setitem(sys.modules, "cv2", SimpleNamespace(VideoCapture=FakeCapture))
    extractor._read_frame = lambda _capture, _time_s: np.zeros((32, 32, 3), dtype=np.uint8)

    def select_vehicles(frames):
        calls["vehicle"] += 1
        return [(0.0, 0.0, 32.0, 32.0)] * len(frames)

    def select_faces(frames, _vehicles):
        calls["face"] += 1
        return [(8.0, 4.0, 16.0, 12.0)] * len(frames)

    extractor.select_vehicles = select_vehicles
    extractor.select_faces = select_faces

    first = extractor._load_window_inputs(Path("video.mp4"), 10.0, "source", include_faces=True)
    second = extractor._load_window_inputs(Path("video.mp4"), 10.0, "source", include_faces=False)

    assert first[0] is second[0]
    assert calls == {"capture": 1, "vehicle": 1, "face": 1}


def test_full_video_prediction_groups_all_roi_types_by_time_window() -> None:
    module = ast.parse(_notebook_source())
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "predict_full_video"
    )
    center_loop = next(
        node
        for node in function.body
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and isinstance(node.iter.func, ast.Name)
        and node.iter.func.id == "enumerate"
    )

    assert any(
        isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and isinstance(node.iter.func, ast.Attribute)
        and isinstance(node.iter.func.value, ast.Name)
        and node.iter.func.value.id == "ROI_LABELS"
        and node.iter.func.attr == "items"
        for node in center_loop.body
    )


def test_full_video_prediction_initializes_motion_preprocessor(tmp_path: Path) -> None:
    import numpy as np
    import torch

    namespace = _notebook_runtime_namespace()
    config = dataclasses.replace(
        namespace["RunConfig"]().validate(),  # type: ignore[operator]
        event_window_s=1.0,
        inference_stride_s=0.5,
    )
    layout = namespace["DriveLayout"](  # type: ignore[operator]
        tmp_path / "drive",
        "run-001",
        tmp_path / "scratch",
    )
    layout.create()
    cache_paths: dict[str, Path] = {}
    for roi_type in namespace["ROI_LABELS"]:
        cache_path = tmp_path / f"{roi_type}.npz"
        np.savez_compressed(
            cache_path,
            frames=np.zeros((12, 8, 8, 3), dtype=np.uint8),
            auxiliary=np.zeros((12, 6), dtype=np.float32),
            motion=np.zeros((12, 8), dtype=np.float32),
        )
        cache_paths[roi_type] = cache_path

    class FakeExtractor:
        def extract(self, spec, _video_path, _cache_path, _source_hash):
            return namespace["ExtractedSample"](  # type: ignore[operator]
                spec=spec,
                cache_path=cache_paths[spec.roi_type],
                valid=True,
                skip_reason=None,
                vehicle_coverage=1.0,
                face_coverage=1.0,
            )

    class FakeAdapter(torch.nn.Module):
        def __init__(self, output_count: int) -> None:
            super().__init__()
            self.output_count = output_count

        def forward(self, first, *_rest):
            return torch.zeros(
                (first.shape[0], self.output_count),
                dtype=torch.float32,
                device=first.device,
            )

    labels = namespace["ROI_LABELS"]
    models = {name: FakeAdapter(len(class_names)) for name, class_names in labels.items()}
    thresholds = {name: torch.full((len(class_names),), 0.9) for name, class_names in labels.items()}
    video_info = namespace["VideoInfo"](  # type: ignore[operator]
        path=tmp_path / "video.mp4",
        width=1920,
        height=1080,
        fps=25.0,
        duration_s=2.1,
        sha256="video-sha",
    )

    episodes = namespace["predict_full_video"](  # type: ignore[operator]
        video_path=video_info.path,
        quality="high",
        video_info=video_info,
        models=models,
        thresholds=thresholds,
        extractor=FakeExtractor(),
        config=config,
        layout=layout,
        cache_key="cache-key",
        source_hash="source-sha",
        output_name="test",
    )

    assert episodes == []


def test_checkpoint_compatibility_ignores_inference_only_repository_commits() -> None:
    namespace = _notebook_runtime_namespace()
    class_names = ("slalom",)
    payload = {
        "format_version": 2,
        "class_names": list(class_names),
        "metadata": {
            "repo_sha": "training-commit",
            "source_hashes": {"high": "a", "low": "b", "gt": "c"},
            "config_hash": "config-sha",
        },
    }
    current = {
        "repo_sha": "inference-fix-commit",
        "source_hashes": {"high": "a", "low": "b", "gt": "c"},
        "config_hash": "config-sha",
    }

    assert namespace["checkpoint_compatible"](payload, class_names, current)  # type: ignore[operator]

    changed_source = {**current, "source_hashes": {"high": "changed", "low": "b", "gt": "c"}}
    assert not namespace["checkpoint_compatible"](  # type: ignore[operator]
        payload, class_names, changed_source
    )
