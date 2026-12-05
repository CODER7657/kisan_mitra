"""Model-agnostic, reproducible evaluation system for Kisan Mitra."""

from __future__ import annotations

from .answers import AnswerRecord, read_answers_jsonl, write_answers_jsonl
from .cache import EvalCache, NullCache, make_cache_key
from .compare import CompareError, compare_reports, format_comparison
from .kappa import KappaMetrics, calibrate_judge, cohens_kappa, load_calibration_set
from .manifest import build_manifest, git_sha, guard_version, prompt_version
from .providers import ProviderConfig, ProviderError, TargetSpec, load_provider, resolve_target
from .reports import OutputPathError, load_results, resolve_output_dir, save_results
from .runner import BudgetConfig, BudgetExceededError, BudgetTracker, RetryConfig, RunnerConfig

__all__ = [
    "AnswerRecord",
    "BudgetConfig",
    "BudgetExceededError",
    "BudgetTracker",
    "CompareError",
    "EvalCache",
    "KappaMetrics",
    "NullCache",
    "OutputPathError",
    "ProviderConfig",
    "ProviderError",
    "RetryConfig",
    "RunnerConfig",
    "TargetSpec",
    "build_manifest",
    "calibrate_judge",
    "cohens_kappa",
    "compare_reports",
    "format_comparison",
    "git_sha",
    "guard_version",
    "load_calibration_set",
    "load_provider",
    "load_results",
    "make_cache_key",
    "prompt_version",
    "read_answers_jsonl",
    "resolve_output_dir",
    "resolve_target",
    "save_results",
    "write_answers_jsonl",
]
