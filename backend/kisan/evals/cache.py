"""Resumable disk cache keyed on (input, model, prompt_version, guard_version)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


def make_cache_key(
    *,
    input_digest: str,
    model: str,
    prompt_version: str,
    guard_version: str,
    namespace: str = "eval",
    extra: dict[str, str] | None = None,
) -> str:
    """Compute a stable SHA-256 hex cache key."""
    payload: dict[str, Any] = {
        "namespace": namespace,
        "input": input_digest,
        "model": model,
        "prompt_version": prompt_version,
        "guard_version": guard_version,
    }
    if extra:
        payload["extra"] = extra
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    writes: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"hits": self.hits, "misses": self.misses, "writes": self.writes}


class CacheStore(Protocol):
    """Interface for evaluation result caches."""

    def get(self, key: str) -> dict[str, Any] | None: ...

    def put(self, key: str, value: dict[str, Any]) -> None: ...

    def stats(self) -> CacheStats: ...


class EvalCache:
    """Thread-safe, crash-safe per-entry JSON cache under a directory."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._stats = CacheStats()

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            with self._lock:
                self._stats.misses += 1
            return None
        if not isinstance(data, dict):
            with self._lock:
                self._stats.misses += 1
            return None
        with self._lock:
            self._stats.hits += 1
        return data

    def put(self, key: str, value: dict[str, Any]) -> None:
        path = self._path(key)
        tmp = self.directory / f".{key}.{uuid.uuid4().hex}.tmp"
        serialized = json.dumps(value, ensure_ascii=False, indent=1)
        try:
            tmp.write_text(serialized, encoding="utf-8")
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        with self._lock:
            self._stats.writes += 1

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._stats.hits,
                misses=self._stats.misses,
                writes=self._stats.writes,
            )


class NullCache:
    """No-op cache used when caching is disabled (--no-cache)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats = CacheStats()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            self._stats.misses += 1
        return None

    def put(self, key: str, value: dict[str, Any]) -> None:
        return None

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._stats.hits,
                misses=self._stats.misses,
                writes=self._stats.writes,
            )
