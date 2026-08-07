# Faz 2 Colab Fine-Tune Notebook Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build one Colab notebook that prepares Faz 2 paired-resolution samples, fine-tunes driver/cabin/motion adapters, evaluates full videos, and persists every artifact to Google Drive.

**Architecture:** The notebook is self-contained but organized as import-safe code cells: configuration and storage, input validation, paired temporal dataset construction, trainable adapters, event-level inference/evaluation, and Drive export. Existing public repository models provide main-vehicle/ROI/base signals; trainable heads never consume filenames or absolute timestamps.

**Tech Stack:** Google Colab, Python 3.11, PyTorch, torchvision MobileNetV3, OpenCLIP, Ultralytics/OpenCV, FFmpeg/ffprobe, NumPy, pandas, scikit-learn, matplotlib, nbformat.

---

## File Structure

- Create: `notebooks/faz2_finetune_colab.ipynb` - the only executable deliverable; contains setup, all implementation, embedded tests, training, evaluation, and export.
- Modify: none outside the notebook.
- Verify: notebook metadata, code compilation, embedded synthetic self-tests, and repository regression tests.

### Task 1: Notebook Skeleton, Configuration, and Drive Layout

**Files:**
- Create: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add a failing configuration self-test cell**

The first test cell must express the desired API before implementation:

```python
def test_run_config_rejects_nonpositive_sequence_length():
    try:
        RunConfig(sequence_frames=0).validate()
    except ValueError as exc:
        assert "sequence_frames" in str(exc)
    else:
        raise AssertionError("invalid sequence length was accepted")

def test_drive_layout_is_run_scoped():
    layout = DriveLayout(Path("/drive/root"), "run-001")
    assert layout.run_dir == Path("/drive/root/runs/run-001")
    assert layout.models_dir == layout.run_dir / "models"
```

- [ ] **Step 2: Run extracted code cells and verify RED**

Run:

```powershell
python -c "import json; n=json.load(open('notebooks/faz2_finetune_colab.ipynb',encoding='utf-8')); exec('\n\n'.join(''.join(c['source']) for c in n['cells'] if c['cell_type']=='code' and 'COLAB_ONLY' not in ''.join(c['source'])))"
```

Expected: failure because `RunConfig` and `DriveLayout` do not exist.

- [ ] **Step 3: Implement configuration and Drive layout cells**

Required public interfaces:

```python
@dataclass(frozen=True)
class RunConfig:
    drive_root: str = "/content/drive/MyDrive/TEKNOFEST_FAZ2_FINETUNE"
    repo_url: str = "https://github.com/alperen0420/5g-yol-guvenligi.git"
    repo_ref: str = "main"
    seed: int = 20260807
    sequence_frames: int = 12
    event_window_s: float = 1.0
    negative_guard_s: float = 2.0
    episode_gap_s: float = 1.5
    match_tolerance_s: float = 2.0
    epochs_head: int = 12
    epochs_unfreeze: int = 8
    batch_size: int = 16

    def validate(self) -> "RunConfig":
        if self.sequence_frames <= 0:
            raise ValueError("sequence_frames must be positive")
        if self.event_window_s <= 0 or self.negative_guard_s <= 0:
            raise ValueError("temporal windows must be positive")
        if self.batch_size <= 0:
            raise ValueError("batch_size must be positive")
        return self

@dataclass(frozen=True)
class DriveLayout:
    root: Path
    run_id: str

    @property
    def run_dir(self) -> Path:
        return self.root / "runs" / self.run_id

    @property
    def models_dir(self) -> Path:
        return self.run_dir / "models"

    def create(self) -> None:
        for name in ("config", "data", "models", "metrics", "plots", "predictions", "logs", "export"):
            (self.run_dir / name).mkdir(parents=True, exist_ok=True)
```

Add a single editable configuration cell and a Colab-only cell that mounts
Google Drive, tests write access, creates a UTC `run_id`, and initializes file
logging. No credential or GT content may appear in notebook source.

- [ ] **Step 4: Re-run self-tests and verify GREEN**

Expected: configuration tests pass without importing Colab modules locally.

- [ ] **Step 5: Save an environment manifest**

The Colab cell writes Python, CUDA, GPU, package, repository commit, seed, and
resolved configuration to `config/environment.json` and
`config/resolved_config.json`.

### Task 2: Input Acquisition and Validation

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add failing tests for GT and video validation**

```python
def test_validate_gt_preserves_simultaneous_labels():
    gt = minimal_gt([
        (92.58, "sofor_eylemi", "sigara_icme"),
        (92.58, "sofor_eylemi", "etrafa_bakinma"),
    ])
    parsed = validate_gt(gt, duration_s=114.0)
    assert parsed.by_time[92.58] == {"sigara_icme", "etrafa_bakinma"}

def test_validate_gt_rejects_unknown_label():
    gt = minimal_gt([(1.0, "sofor_eylemi", "unknown")])
    with raises(ValueError, match="unknown"):
        validate_gt(gt, duration_s=114.0)
```

- [ ] **Step 2: Verify tests fail because validators are missing**

Expected: `NameError: validate_gt is not defined`.

- [ ] **Step 3: Implement input helpers**

Required interfaces:

```python
@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    duration_s: float

@dataclass(frozen=True)
class GroundTruth:
    vehicle: dict[str, object]
    events: Sequence[dict[str, object]]
    by_time: dict[float, set[str]]

def ffprobe_video(path: Path) -> VideoInfo:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(result.stdout)
    stream = next(row for row in payload["streams"] if row.get("codec_type") == "video")
    numerator, denominator = map(float, stream["r_frame_rate"].split("/"))
    return VideoInfo(
        path=path,
        width=int(stream["width"]),
        height=int(stream["height"]),
        fps=numerator / denominator,
        duration_s=float(payload["format"]["duration"]),
    )

def validate_gt(payload: dict[str, object], duration_s: float) -> GroundTruth:
    valid = DRIVER_LABELS | OBJECT_LABELS | PASSENGER_LABELS
    events = list(payload.get("tespitler") or [])
    by_time: dict[float, set[str]] = {}
    for row in events:
        time_s = float(row["zaman_saniye"])
        label = str(row["etiket"])
        if not 0.0 <= time_s <= duration_s:
            raise ValueError(f"GT timestamp outside video: {time_s}")
        if label not in valid:
            raise ValueError(f"unknown GT label: {label}")
        by_time.setdefault(time_s, set()).add(label)
    return GroundTruth(dict(payload["arac_bilgisi"]), tuple(events), by_time)
```

`resolve_faz2_inputs` uses Drive MP4 files when present. Otherwise it parses the
configurable master HLS playlist and downloads the highest/lowest variants with
FFmpeg. Downloaded files are cached under `cache/videos/`; partial downloads use
`.part` suffix and atomic rename.

- [ ] **Step 4: Implement integrity checks**

Validate that both videos are readable, have equal duration within one second,
contain video streams, cover every GT timestamp, and represent distinct quality
levels. Save SHA-256 values and ffprobe metadata.

- [ ] **Step 5: Verify GREEN with synthetic JSON and generated test clips**

Generate two two-second color clips using FFmpeg and assert metadata/validation
passes; corrupt input must fail with a descriptive exception.

### Task 3: Paired Temporal Dataset and ROI Quality Report

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add failing tests for grouped samples and negative guards**

```python
def test_paired_samples_share_event_group():
    samples = build_sample_specs(gt=sample_gt(), duration_s=20.0, config=test_config())
    pair = [s for s in samples if s.event_id == "event_000"]
    assert {s.quality for s in pair} == {"high", "low"}
    assert len({s.group_id for s in pair}) == 1

def test_negatives_respect_gt_guard_band():
    samples = build_sample_specs(gt=sample_gt_at(10.0), duration_s=20.0, config=test_config())
    negatives = [s for s in samples if not s.labels]
    assert all(abs(s.center_s - 10.0) >= 2.0 for s in negatives)
```

- [ ] **Step 2: Verify RED**

Expected: sample builder symbols are missing.

- [ ] **Step 3: Implement sample specification and grouping**

```python
@dataclass(frozen=True)
class SampleSpec:
    sample_id: str
    event_id: str | None
    group_id: str
    quality: Literal["high", "low"]
    center_s: float
    roi_type: Literal["driver", "cabin", "motion"]
    labels: Sequence[str]

def build_sample_specs(gt: GroundTruth, duration_s: float, config: RunConfig) -> list[SampleSpec]:
    specs: list[SampleSpec] = []
    for index, row in enumerate(gt.events):
        event_id = f"event_{index:03d}"
        label = str(row["etiket"])
        center_s = float(row["zaman_saniye"])
        labels = tuple(sorted(gt.by_time[center_s]))
        roi_type = label_to_roi(label)
        for quality in ("high", "low"):
            specs.append(SampleSpec(
                sample_id=f"{event_id}_{roi_type}_{quality}",
                event_id=event_id,
                group_id=event_id,
                quality=quality,
                center_s=center_s,
                roi_type=roi_type,
                labels=labels,
            ))
    specs.extend(build_safe_negative_specs(gt, duration_s, config))
    return specs
```

Create deterministic event IDs, paired qualities, class-specific ROI records,
safe negatives, and simultaneous multi-label vectors. Absolute timestamps remain
metadata only and are never part of model features.

- [ ] **Step 4: Implement main-vehicle ROI extraction**

Reuse repository vehicle detection/tracking and track-selection helpers. For
each temporal sample, produce:

```python
@dataclass(frozen=True)
class ExtractedSample:
    spec: SampleSpec
    frames: np.ndarray
    auxiliary: np.ndarray
    valid: bool
    skip_reason: str | None
```

Driver crops use detected face/upper-torso within the primary vehicle. Cabin
crops use the vehicle-coordinate cabin region. Motion samples contain normalized
track features only. Invalid/out-of-frame ROIs are skipped, never replaced with
arbitrary pixels.

- [ ] **Step 5: Add paired augmentations**

Implement deterministic-per-epoch codec/noise, resize, blur, photometric,
temporal jitter, and frame-drop augmentation. Do not use horizontal flips.

- [ ] **Step 6: Persist dataset artifacts**

Write `dataset_manifest.jsonl`, extraction cache, `skipped_samples.jsonl`, class
counts, ROI-size statistics, and contact sheets to Drive. Cache keys include
video SHA, GT SHA, repo SHA, and extraction config hash.

- [ ] **Step 7: Verify dataset tests and a ten-second smoke extraction**

Expected: pair/group tests pass; contact sheets contain non-empty driver/cabin
crops; motion feature arrays contain no NaN/Inf.

### Task 4: Driver, Cabin, and Motion Adapter Training

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add failing model/loss tests**

```python
def test_driver_adapter_supports_simultaneous_labels():
    model = DriverAdapter(num_classes=7)
    logits = model(torch.zeros(2, 12, 3, 224, 224))
    assert logits.shape == (2, 7)

def test_consistency_loss_is_zero_for_equal_logits():
    logits = torch.tensor([[0.2, -0.4]])
    assert paired_consistency_loss(logits, logits).item() == pytest.approx(0.0)

def test_motion_adapter_does_not_accept_timestamps():
    assert "timestamp" not in inspect.signature(MotionAdapter.forward).parameters
```

- [ ] **Step 2: Verify RED**

Expected: adapter classes and loss are undefined.

- [ ] **Step 3: Implement trainable adapters**

Required interfaces:

```python
class DriverAdapter(nn.Module):
    def __init__(self, num_classes: int) -> None:
        super().__init__()
        backbone = torchvision.models.mobilenet_v3_small(weights="DEFAULT")
        feature_dim = backbone.classifier[0].in_features
        backbone.classifier = nn.Identity()
        self.backbone = backbone
        self.temporal = nn.GRU(feature_dim, 256, batch_first=True)
        self.head = nn.Linear(256, num_classes)

    def forward(self, clips: Tensor) -> Tensor:
        batch, steps, channels, height, width = clips.shape
        features = self.backbone(clips.reshape(batch * steps, channels, height, width))
        sequence = features.reshape(batch, steps, -1)
        output, _ = self.temporal(sequence)
        return self.head(output[:, -1])

class CabinAdapter(nn.Module):
    def __init__(self, visual_encoder: nn.Module, feature_dim: int, auxiliary_dim: int, num_classes: int) -> None:
        super().__init__()
        self.visual_encoder = visual_encoder
        self.temporal = nn.GRU(feature_dim + auxiliary_dim, 256, batch_first=True)
        self.head = nn.Linear(256, num_classes)

    def forward(self, clips: Tensor, auxiliary: Tensor) -> Tensor:
        batch, steps, channels, height, width = clips.shape
        visual = self.visual_encoder(clips.reshape(batch * steps, channels, height, width))
        visual = visual.reshape(batch, steps, -1)
        output, _ = self.temporal(torch.cat((visual, auxiliary), dim=-1))
        return self.head(output[:, -1])

class MotionAdapter(nn.Module):
    def __init__(self, feature_dim: int) -> None:
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(feature_dim, 32), nn.ReLU(), nn.Dropout(0.1), nn.Linear(32, 1)
        )

    def forward(self, sequences: Tensor) -> Tensor:
        return self.network(sequences.mean(dim=1))

def multilabel_focal_bce(logits: Tensor, targets: Tensor, pos_weight: Tensor) -> Tensor:
    bce = F.binary_cross_entropy_with_logits(logits, targets, pos_weight=pos_weight, reduction="none")
    probability = torch.sigmoid(logits)
    pt = targets * probability + (1.0 - targets) * (1.0 - probability)
    return (((1.0 - pt) ** 2.0) * bce).mean()

def paired_consistency_loss(high_logits: Tensor, low_logits: Tensor) -> Tensor:
    return F.mse_loss(torch.sigmoid(high_logits), torch.sigmoid(low_logits))
```

DriverAdapter loads the repository MobileNetV3-compatible checkpoint when
possible and records loaded/missing keys. CabinAdapter uses existing CLIP visual
features plus auxiliary detector/face scores. MotionAdapter consumes only
normalized trajectory features.

- [ ] **Step 4: Implement two-stage fine-tuning**

Stage A freezes visual backbones and trains temporal/classification heads. Stage
B unfreezes only the last visual block/projection at one-tenth the head learning
rate. Use AMP, gradient clipping, weighted sampling, paired consistency loss,
and group-aware folds.

- [ ] **Step 5: Implement checkpoint/resume**

Every epoch writes an atomic checkpoint containing model/optimizer/scaler state,
epoch, fold, best metric, config hash, class order, git SHA, and source hashes.
Resume rejects incompatible config/source hashes.

- [ ] **Step 6: Verify GREEN on synthetic training**

Train each adapter on a tiny separable synthetic dataset for two epochs. Assert
loss decreases, checkpoints reload to identical logits, and no backbone layer
outside the permitted final block changes during Stage B.

### Task 5: Full-Video Inference, Episode Collapse, and Evaluation

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add failing episode tests**

```python
def test_continuous_predictions_collapse_to_one_event():
    rows = predictions("telefonla_konusma", [1.0, 1.4, 1.8])
    events = collapse_episodes(rows, episode_gap_s=1.5)
    assert len(events) == 1

def test_reappearing_label_becomes_new_event():
    rows = predictions("telefonla_konusma", [1.0, 1.4, 4.0])
    events = collapse_episodes(rows, episode_gap_s=1.5)
    assert [e.time_s for e in events] == [1.0, 4.0]

def test_simultaneous_different_labels_are_preserved():
    rows = predictions_at(3.0, ["sigara_icme", "etrafa_bakinma"])
    assert {e.label for e in collapse_episodes(rows, 1.5)} == {
        "sigara_icme", "etrafa_bakinma"
    }
```

- [ ] **Step 2: Verify RED**

Expected: event collapse symbols are missing.

- [ ] **Step 3: Implement sliding-window inference and hysteresis**

Run adapters only on primary-vehicle driver/cabin/motion inputs. Use class-level
start/end thresholds, minimum hits, confidence aggregation, and episode collapse.
Output uses the official category/label vocabulary.

- [ ] **Step 4: Implement event matching metrics**

Perform one-to-one nearest matching per category/label within configurable
`match_tolerance_s`. Produce TP/FP/FN, precision/recall/F1, per-label values, and
mean absolute timing error. Preserve the vehicle summary from the baseline
pipeline and explicitly test type/plate/color regression.

- [ ] **Step 5: Create stream-like evaluation video**

Generate a deterministic H.264 transcode with controlled bitrate, scale, GOP,
and optional leading offset. Save its FFmpeg command and SHA. The offset tests
that no model depends on absolute time.

- [ ] **Step 6: Run baseline and fine-tuned full evaluations**

Evaluate 1080p, 240p, and stream-like variants. Save official `results.json`,
raw window scores, event metrics, class comparison CSV, and runtime/GPU data.

- [ ] **Step 7: Verify GREEN**

All episode tests pass. Synthetic offset evaluation retains labels with shifted
times. Official output validates with repository schema code.

### Task 6: Plots, Model Card, Drive Export, and Recovery

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Add failing artifact-completeness test**

```python
def test_required_artifacts_are_declared():
    expected = {
        "models/faz2_driver_adapter.pt",
        "models/faz2_cabin_adapter.pt",
        "models/faz2_motion_adapter.pt",
        "metrics/comparison.csv",
        "export/MODEL_CARD.md",
        "export/SHA256SUMS.txt",
        "export/faz2_finetune_bundle.zip",
    }
    assert expected <= set(required_artifact_paths())
```

- [ ] **Step 2: Verify RED and implement artifact registry**

Centralize required paths in `required_artifact_paths()`; no scattered output
filenames.

- [ ] **Step 3: Generate plots and reports**

Create training curves, per-class baseline/fine-tuned F1, class support table,
data quality/contact sheets, runtime comparison, and machine-readable metrics.

- [ ] **Step 4: Generate model bundle metadata**

MODEL_CARD records purpose, GT-based domain adaptation, class order, architecture,
source hashes, repository commit, training configuration, metrics, limitations,
and inference contract. SHA256SUMS covers checkpoints and core manifests.

- [ ] **Step 5: Implement atomic finalization**

Write `RUN_STATUS.json` as `RUNNING`, `FAILED`, or `COMPLETED`. Only a completed
run updates `LATEST_RUN.txt`. Build ZIP in a temporary location and atomically
rename it after checksum verification.

- [ ] **Step 6: Verify artifact completeness with a temporary local Drive root**

Expected: missing artifacts cause a failing finalization; complete synthetic run
creates bundle, hashes, and `LATEST_RUN.txt`.

### Task 7: Notebook Static Validation and Repository Regression

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [ ] **Step 1: Validate notebook JSON and metadata**

Run:

```powershell
python -c "import json; p='notebooks/faz2_finetune_colab.ipynb'; n=json.load(open(p,encoding='utf-8')); assert n['nbformat']==4; assert n['metadata']['kernelspec']['name']=='python3'; print(len(n['cells']))"
```

Expected: valid nbformat 4 notebook with nonzero cells.

- [ ] **Step 2: Compile every Python code cell**

Run:

```powershell
python -c "import ast,json; n=json.load(open('notebooks/faz2_finetune_colab.ipynb',encoding='utf-8')); [ast.parse(''.join(c['source'])) for c in n['cells'] if c['cell_type']=='code']; print('all cells compile')"
```

Expected: `all cells compile`.

- [ ] **Step 3: Execute embedded local-safe self-tests**

Run the notebook's `LOCAL_SMOKE_TESTS` cells without Colab mount, network,
training, or real videos. Expected: all configuration, GT, sampling, loss,
episode, checkpoint, and artifact tests pass.

- [ ] **Step 4: Scan for embedded secrets and GT**

Assert notebook source contains no Client Secret, token, MSISDN, VM password,
full GT event list, or `.env` content.

- [ ] **Step 5: Run repository tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe scripts\validate_contract.py
```

Expected: all tests and contract validation pass.

- [ ] **Step 6: Commit implementation**

```powershell
git add notebooks/faz2_finetune_colab.ipynb docs/superpowers/plans/2026-08-07-faz2-colab-finetune-implementation.md
git commit -m "feat: add Faz 2 Colab fine-tune notebook"
```
