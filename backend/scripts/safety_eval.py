"""Thin compatibility shim around `python -m kisan.evals`.

Prefer running:
    python -m kisan.evals run --suite safety --targets groq:qwen/qwen3.8-27b --judge judge --out /tmp/safety
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from kisan.evals import cli  # noqa: E402
from kisan.evals.judge import JUDGE_PROMPT as JUDGE  # noqa: E402
from kisan.evals.judge import verify  # noqa: E402
from kisan.evals.reports import load_results, save_results  # noqa: E402
from kisan.evals.suites.safety import gate_failures, summarise, table  # noqa: E402

JUDGE_MODEL = "openai/gpt-oss-120b"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"

__all__ = [
    "JUDGE",
    "JUDGE_MODEL",
    "gate_failures",
    "load_results",
    "main",
    "save_results",
    "summarise",
    "table",
    "verify",
]


def _bridge_groq_env(env: dict[str, str]) -> None:
    """Populate EVAL_GROQ_* and EVAL_JUDGE_* from GROQ_API_KEY when not set explicitly."""
    groq_key = env.get("GROQ_API_KEY", "").strip()
    if groq_key:
        env.setdefault("EVAL_GROQ_BASE_URL", GROQ_BASE_URL)
        env.setdefault("EVAL_GROQ_API_KEY", groq_key)
        env.setdefault("EVAL_JUDGE_BASE_URL", GROQ_BASE_URL)
        env.setdefault("EVAL_JUDGE_API_KEY", groq_key)
        env.setdefault("EVAL_JUDGE_MODEL", JUDGE_MODEL)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compatibility shim for python -m kisan.evals")
    ap.add_argument("--models", nargs="+", default=["openai/gpt-oss-120b", "qwen/qwen3.8-27b"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(list(argv) if argv is not None else None)

    load_dotenv(ROOT / ".env")
    env = dict(os.environ)
    _bridge_groq_env(env)

    forwarded: list[str] = ["run", "--suite", "safety", "--targets"]
    forwarded.extend(f"groq:{m}" if ":" not in m else m for m in args.models)
    forwarded.extend(["--judge", "judge"])
    if args.out is not None:
        forwarded.extend(["--out", str(args.out)])
    if args.publish:
        forwarded.append("--publish")
    if args.gate:
        forwarded.append("--gate")
    if args.limit is not None:
        forwarded.extend(["--limit", str(args.limit)])
    if args.report_only:
        forwarded.append("--report-only")

    return cli.main(forwarded, env=env)


if __name__ == "__main__":
    sys.exit(main())
