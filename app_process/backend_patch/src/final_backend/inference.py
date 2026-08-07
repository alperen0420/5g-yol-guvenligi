"""Host-side upload and Docker inference orchestration."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from pipeline.delivery.teknofest_results import _validate_result

from final_backend.settings import BackendSettings


IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:-]*@sha256:[a-f0-9]{64}$")
RunExecutor = Callable[["RunRecord"], Awaitable[dict[str, Any]]]


@dataclass(slots=True)
class RunRecord:
    run_id: str
    root: Path
    input_path: Path
    output_dir: Path
    status: str = "QUEUED"
    created_at: float = 0.0
    started_at: float | None = None
    completed_at: float | None = None
    error: str | None = None
    result: dict[str, Any] | None = None


class RunStore:
    def __init__(self, data_root: Path) -> None:
        self.data_root = data_root.resolve()
        self.data_root.mkdir(parents=True, exist_ok=True)
        self._records: dict[str, RunRecord] = {}
        self._lock = threading.RLock()
        self._load_existing()

    def create(self) -> RunRecord:
        run_id = uuid.uuid4().hex
        root = self.data_root / "runs" / run_id
        input_path = root / "input" / "video.mp4"
        output_dir = root / "output"
        input_path.parent.mkdir(parents=True, exist_ok=False)
        output_dir.mkdir(parents=True, exist_ok=False)
        record = RunRecord(
            run_id=run_id,
            root=root,
            input_path=input_path,
            output_dir=output_dir,
            created_at=time.time(),
        )
        with self._lock:
            self._records[run_id] = record
        self.persist(record)
        return record

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self._records.get(run_id)

    def latest(self) -> RunRecord | None:
        with self._lock:
            if not self._records:
                return None
            return max(self._records.values(), key=lambda record: record.created_at)

    def delete(self, run_id: str) -> None:
        with self._lock:
            record = self._records.pop(run_id, None)
        if record is not None and record.root.is_relative_to(self.data_root):
            shutil.rmtree(record.root, ignore_errors=True)

    def update(self, run_id: str, **changes: Any) -> RunRecord:
        with self._lock:
            record = self._records[run_id]
            for key, value in changes.items():
                setattr(record, key, value)
        self.persist(record)
        return record

    def persist(self, record: RunRecord) -> None:
        state = {
            "runId": record.run_id,
            "status": record.status,
            "createdAt": record.created_at,
            "startedAt": record.started_at,
            "completedAt": record.completed_at,
            "error": record.error,
        }
        state_path = record.root / "run.json"
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _load_existing(self) -> None:
        runs_root = self.data_root / "runs"
        if not runs_root.is_dir():
            return
        for state_path in sorted(runs_root.glob("*/run.json")):
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
                root = state_path.parent.resolve()
                if not root.is_relative_to(self.data_root):
                    continue
                run_id = str(state["runId"])
                if run_id != root.name:
                    continue
                status = str(state.get("status") or "FAILED")
                result_path = root / "output" / "results.json"
                result = None
                if status == "DONE" and result_path.is_file():
                    candidate = json.loads(result_path.read_text(encoding="utf-8"))
                    if isinstance(candidate, dict):
                        _validate_result(candidate)
                        result = candidate
                    else:
                        status = "FAILED"
                if status in {"QUEUED", "PROCESSING"}:
                    status = "FAILED"
                    state["error"] = "backend restarted before inference completed"
                    state["completedAt"] = time.time()
                record = RunRecord(
                    run_id=run_id,
                    root=root,
                    input_path=root / "input" / "video.mp4",
                    output_dir=root / "output",
                    status=status,
                    created_at=float(state.get("createdAt") or state_path.stat().st_mtime),
                    started_at=_optional_float(state.get("startedAt")),
                    completed_at=_optional_float(state.get("completedAt")),
                    error=str(state.get("error")) if state.get("error") else None,
                    result=result,
                )
                self._records[run_id] = record
                if state.get("status") in {"QUEUED", "PROCESSING"}:
                    self.persist(record)
            except (KeyError, OSError, ValueError, json.JSONDecodeError):
                continue


class DockerInferenceExecutor:
    def __init__(self, settings: BackendSettings) -> None:
        self.settings = settings
        if IMAGE_RE.fullmatch(settings.ai_image) is None:
            raise ValueError(f"invalid FINAL_AI_IMAGE: {settings.ai_image}")

    async def __call__(self, record: RunRecord) -> dict[str, Any]:
        input_path = record.input_path.resolve()
        output_dir = record.output_dir.resolve()
        container_name = f"teknofest-run-{record.run_id[:20]}"
        command = [
            self.settings.docker_binary,
            "run",
            "--rm",
            "--name",
            container_name,
            "--gpus",
            "all",
            "-v",
            f"{input_path}:/app/data/input/video.mp4:ro",
            "-v",
            f"{output_dir}:/app/data/output",
            self.settings.ai_image,
        ]
        stdout_path = record.root / "console.log"
        stderr_path = record.root / "console.err.log"
        with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=stdout_handle,
                stderr=stderr_handle,
            )
            try:
                return_code = await asyncio.wait_for(
                    process.wait(),
                    timeout=float(self.settings.inference_timeout_s),
                )
            except asyncio.CancelledError:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
                await self._remove_container(container_name)
                raise
            except TimeoutError:
                process.kill()
                await process.wait()
                await self._remove_container(container_name)
                raise RuntimeError(
                    f"inference exceeded {self.settings.inference_timeout_s} seconds"
                ) from None
        if return_code != 0:
            detail = _tail_text(stderr_path, max_chars=2000)
            raise RuntimeError(f"AI container exited with code {return_code}: {detail}")
        result_path = output_dir / "results.json"
        if not result_path.is_file():
            raise RuntimeError("AI container completed without results.json")
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"invalid results.json: {exc}") from exc
        if not isinstance(result, dict):
            raise RuntimeError("results.json must contain a JSON object")
        _validate_result(result)
        return result

    async def _remove_container(self, container_name: str) -> None:
        process = await asyncio.create_subprocess_exec(
            self.settings.docker_binary,
            "rm",
            "-f",
            container_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await process.wait()


class RunManager:
    def __init__(
        self,
        settings: BackendSettings,
        *,
        executor: RunExecutor | None = None,
    ) -> None:
        self.settings = settings
        self.store = RunStore(settings.data_root)
        self.executor = executor or DockerInferenceExecutor(settings)
        self._semaphore = asyncio.Semaphore(1)
        self._tasks: set[asyncio.Task[None]] = set()

    def create_run(self) -> RunRecord:
        return self.store.create()

    def start(self, record: RunRecord) -> None:
        task = asyncio.create_task(self._execute(record), name=f"inference-{record.run_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def image_identity(self) -> dict[str, Any]:
        image_reference = self.settings.ai_image.strip().lower()
        expected_digest = image_reference.rpartition("@")[2]
        base = {
            "imageReference": image_reference,
            "imageDigest": expected_digest,
            "digestPinned": bool(IMAGE_RE.fullmatch(image_reference)),
            "digestVerified": False,
            "runtimeDigests": [],
        }
        if not base["digestPinned"]:
            return base
        try:
            process = await asyncio.create_subprocess_exec(
                self.settings.docker_binary,
                "image",
                "inspect",
                "--format",
                "{{json .RepoDigests}}",
                image_reference,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=5.0)
        except (OSError, TimeoutError):
            return base
        if process.returncode != 0:
            return base
        try:
            parsed = json.loads(stdout.decode("utf-8", errors="replace").strip() or "[]")
        except json.JSONDecodeError:
            return base
        runtime_digests = sorted(
            {
                str(value).rpartition("@")[2].lower()
                for value in parsed if isinstance(value, str) and "@sha256:" in value
            }
        ) if isinstance(parsed, list) else []
        return {
            **base,
            "runtimeDigests": runtime_digests,
            "digestVerified": expected_digest in runtime_digests,
        }

    async def close(self) -> None:
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _execute(self, record: RunRecord) -> None:
        async with self._semaphore:
            self.store.update(
                record.run_id,
                status="PROCESSING",
                started_at=time.time(),
                error=None,
            )
            try:
                result = await self.executor(record)
            except asyncio.CancelledError:
                self.store.update(
                    record.run_id,
                    status="FAILED",
                    completed_at=time.time(),
                    error="backend shutdown interrupted inference",
                )
                raise
            except Exception as exc:  # noqa: BLE001 - converted into stable run state.
                self.store.update(
                    record.run_id,
                    status="FAILED",
                    completed_at=time.time(),
                    error=_safe_error(exc),
                )
                return
            self.store.update(
                record.run_id,
                status="DONE",
                completed_at=time.time(),
                result=result,
                error=None,
            )


def _tail_text(path: Path, *, max_chars: int) -> str:
    try:
        value = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "no error log"
    value = " ".join(value[-max_chars:].split())
    return value or "no error log"


def _safe_error(exc: Exception) -> str:
    text = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {text[:2000]}"


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)
