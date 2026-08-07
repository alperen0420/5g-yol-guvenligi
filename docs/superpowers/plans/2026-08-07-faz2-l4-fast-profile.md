# Faz 2 L4 Fast Profile Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the Faz 2 fine-tuning notebook at high throughput on a 22.5 GB NVIDIA L4 without changing the training data, temporal sampling, image resolution, or epoch schedule.

**Architecture:** Add an explicit L4 execution profile to the notebook. Keep durable checkpoints and final artifacts in Google Drive, place high-frequency cache files on Colab local SSD, and configure PyTorch/DataLoader for asynchronous GPU feeding. Use conservative L4 batch sizes with CUDA OOM backoff so the notebook remains runnable if memory availability is lower than expected.

**Tech Stack:** Google Colab, NVIDIA L4, PyTorch AMP/TF32, Ultralytics YOLO, OpenCV, Google Drive.

---

### Task 1: Define and validate the L4 profile

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`
- Create: `tests/test_faz2_notebook_l4_profile.py`

- [x] Add `l4_fast` configuration defaults for batch sizes, DataLoader workers, pinned memory, prefetching, FP16 detector inference, local scratch storage, and OOM retry.
- [x] Validate all new values and preserve the existing model-quality parameters.
- [x] Add a static notebook contract test that checks the profile and notebook syntax.

### Task 2: Optimize the runtime and input pipeline

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`

- [x] Enable TF32, cuDNN benchmark, high matmul precision, deterministic seeding, and CUDA memory telemetry.
- [x] Keep run outputs and checkpoints in Drive while routing cache-heavy extraction files to `/content` local SSD.
- [x] Build DataLoaders with pinned memory, persistent workers, and prefetching.
- [x] Use non-blocking host-to-device copies, inference mode for validation, and fused AdamW when supported.
- [x] Retry a training stage with half the batch size after a CUDA OOM and record the effective batch size.

### Task 3: Verify and publish

**Files:**
- Modify: `notebooks/faz2_finetune_colab.ipynb`
- Modify: `tests/test_faz2_notebook_l4_profile.py`

- [x] Parse and compile every notebook code cell.
- [x] Run the notebook contract test and full repository regression suite.
- [x] Inspect the diff for accidental changes to epochs, frame count, image size, or inference stride.
- [x] Commit the verified change and integrate it into `main`.
