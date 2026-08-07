"""Persistent idempotency records for mobile video uploads."""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class UploadReceipt:
    key: str
    fingerprint: str
    run_id: str
    upload_id: str

    def response(self) -> dict[str, Any]:
        return {
            "accepted": True,
            "uploadId": self.upload_id,
            "jobId": self.run_id,
            "status": "PROCESSING",
        }


class UploadIdempotencyStore:
    def __init__(self, data_root: Path) -> None:
        self.path = data_root.resolve() / "upload-idempotency.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._records = self._load()

    def get(self, key: str, fingerprint: str) -> UploadReceipt | None:
        with self._lock:
            receipt = self._records.get(key)
        if receipt is None:
            return None
        if receipt.fingerprint != fingerprint:
            raise ValueError("Idempotency-Key was already used with different upload metadata")
        return receipt

    def put(self, receipt: UploadReceipt) -> None:
        with self._lock:
            current = self._records.get(receipt.key)
            if current is not None and current != receipt:
                raise ValueError("Idempotency-Key collision")
            self._records[receipt.key] = receipt
            self._persist()

    def _load(self) -> dict[str, UploadReceipt]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, list):
                return {}
            records: dict[str, UploadReceipt] = {}
            for item in payload:
                if not isinstance(item, dict):
                    continue
                receipt = UploadReceipt(
                    key=str(item["key"]),
                    fingerprint=str(item["fingerprint"]),
                    run_id=str(item["run_id"]),
                    upload_id=str(item["upload_id"]),
                )
                records[receipt.key] = receipt
            return records
        except (KeyError, OSError, ValueError, json.JSONDecodeError):
            return {}

    def _persist(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        payload = [asdict(value) for value in self._records.values()]
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)
