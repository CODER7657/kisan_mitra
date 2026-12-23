"""Run manifest generation: prompt/guard versions, dataset digest, git SHA, timestamps."""

from __future__ import annotations

import hashlib
import inspect
import json

# Fixed git rev-parse read-only lookup with shell=False.
import subprocess  # nosec B404
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kisan import answer, guard


def prompt_version() -> str:
    """Deterministic digest of Kisan Mitra's answer system prompt and headings."""
    payload = json.dumps(
        {
            "system": answer.SYSTEM,
            "headings": answer.HEADINGS,
            "photo_classifier": answer.PHOTO_RULE_CLASSIFIER,
            "photo_vision": answer.PHOTO_RULE_VISION,
            "language_names": answer.LANGUAGE_NAMES,
            "native_names": answer.NATIVE_NAMES,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:12]}"


def guard_version() -> str:
    """Deterministic digest of the deterministic output guard implementation."""
    guard_file = Path(inspect.getfile(guard))
    data = guard_file.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    return f"sha256:{hashlib.sha256(data).hexdigest()[:12]}"


def git_sha(repo_root: Path | None = None) -> str:
    """Return current git HEAD SHA or 'unknown' when outside a git checkout."""
    cwd = repo_root or Path(__file__).resolve().parents[3]
    try:
        # Fixed argument list, no user input.
        proc = subprocess.run(  # nosec B603 B607
            ["git", "rev-parse", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    sha = proc.stdout.strip()
    return sha if proc.returncode == 0 and sha else "unknown"


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with second precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_manifest(
    *,
    suite: str,
    models: list[str],
    providers: dict[str, str],
    judge_model: str,
    judge_provider: str,
    judge_prompt_version: str,
    dataset_digest: str,
    n_inputs: int,
    started_at: str,
    finished_at: str,
    duration_s: float,
    prompt_ver: str | None = None,
    guard_ver: str | None = None,
    sha: str | None = None,
    budget: dict[str, Any] | None = None,
    cache: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build a secret-free run manifest dictionary included on every eval report."""
    return {
        "suite": suite,
        "models": list(models),
        "providers": dict(providers),
        "judge_model": judge_model,
        "judge_provider": judge_provider,
        "judge_prompt_version": judge_prompt_version,
        "prompt_version": prompt_ver or prompt_version(),
        "guard_version": guard_ver or guard_version(),
        "dataset_digest": dataset_digest,
        "n_inputs": n_inputs,
        "git_sha": sha if sha is not None else git_sha(),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_s": round(duration_s, 3),
        **({"budget": budget} if budget is not None else {}),
        **({"cache": cache} if cache is not None else {}),
    }
