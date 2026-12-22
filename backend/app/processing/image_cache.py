"""Persistent local cache for deterministic SEC image analysis results."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .contracts import digest, canonical

CACHE_VERSION = "image-analysis-cache-v1"


def cache_key(
    sha256: str,
    *,
    use_ocr: bool,
    model: str | None,
    vision_mode: str,
    occurrences: list[dict[str, Any]],
    dependencies: dict[str, Any] | None = None,
) -> str:
    """Include image bytes, model/options and nearby document context in the key."""
    return digest({
        "cache_version": CACHE_VERSION,
        "sha256": sha256,
        "use_ocr": use_ocr,
        "model": model,
        "vision_mode": vision_mode,
        "occurrences": occurrences,
        "dependencies": dependencies or {},
    })


def _path(cache_dir: str | Path, key: str) -> Path:
    return Path(cache_dir) / key[:2] / f"{key}.json"


def load(cache_dir: str | Path | None, key: str) -> dict[str, Any] | None:
    if not cache_dir:
        return None
    path = _path(cache_dir, key)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("cache_version") != CACHE_VERSION
        or payload.get("cache_key") != key
        or not isinstance(payload.get("result"), dict)
        or not {"image_type", "relevant", "ocr_status", "vision_status"}.issubset(payload["result"])
    ):
        return None
    return payload["result"]


def store(cache_dir: str | Path | None, key: str, result: dict[str, Any]) -> bool:
    if not cache_dir:
        return False
    path = _path(cache_dir, key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = canonical({
            "cache_version": CACHE_VERSION,
            "cache_key": key,
            "result": result,
        })
        fd, temp_name = tempfile.mkstemp(prefix=f".{key}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        return True
    except (OSError, TypeError, ValueError):
        # A cache failure must never fail the financial-document processing run.
        return False
