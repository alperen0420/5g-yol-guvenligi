"""Hash yardimcilari."""

from __future__ import annotations

import hashlib

import numpy as np


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_frame(frame: np.ndarray) -> str:
    return sha256_bytes(frame.tobytes())

