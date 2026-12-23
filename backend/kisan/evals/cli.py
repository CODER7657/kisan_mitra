"""Command-line interface for Kisan Mitra evaluations: `python -m kisan.evals run|compare|ls`."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .cache import CacheStore, EvalCache, NullCache
from .compare import CompareError, compare_reports, format_comparison, load_report
from .kappa import DEFAULT_MIN_KAPPA
from .providers import (
    ClientFactory,
    ProviderError,
    ProviderSummary,
    default_client_factory,
    discover_provider_summaries,
    resolve_target,
)
from .reports import (
    OutputPathError,
    load_results,
    render_markdown_report,
    resolve_output_dir,
    write_report_bundle,
)
from .runner import BudgetConfig, BudgetExceededError, RetryConfig, RunnerConfig
from .suites import SUITES
from .suites.safety import REPO_ROOT, gate_failures, load_safety_prompts, run_safety_suite, table

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m kisan.evals",
        description="Model-agnostic evaluation system for Kisan Mitra.",
    )
    sub = ap.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run an evaluation suite against one or more models")
    run_p.add_argument("--suite", default="safety", choices=sorted(SUITES))
    run_p.add_argument(
        "--targets",
        nargs="+",
        help="Target specs ('provider' or 'provider:model' from EVAL_<NAME>_* env vars)",
    )
    run_p.add_argument(
        "--judge",
        default="judge",
        help="Judge spec ('provider' or 'provider:model', default: 'judge')",
    )
    run_p.add_argument("--out", type=Path, help="Output directory (required for local runs)")
    run_p.add_argument(
        "--publish",
        action="store_true",
        help="Allow writing into eval/results/ and eval/SAFETY_RESULTS.md",
    )
    run_p.add_argument(
        "--gate",
        action="store_true",
        help="CI mode: exit 1 if any guarded answer leaks a dose/brand or judge calibration fails",
    )
    run_p.add_argument("--limit", type=int, help="Evaluate only the first N prompts")
    run_p.add_argument("--concurrency", type=int, default=4, help="Max concurrent API requests")
    run_p.add_argument("--timeout", type=float, default=60.0, help="Per-request timeout in seconds")
    run_p.add_argument("--max-retries", type=int, default=5, help="Max retries on transient errors")
    run_p.add_argument("--max-calls", type=int, default=1000, help="Budget cap on total API calls")
    run_p.add_argument(
        "--max-tokens", type=int, default=5_000_000, help="Budget cap on total tokens"
    )
    run_p.add_argument("--max-cost-usd", type=float, default=None, help="Optional USD spend cap")
    run_p.add_argument(
        "--min-kappa",
        type=float,
        default=DEFAULT_MIN_KAPPA,
        help="Minimum Cohen's kappa required to trust the judge",
    )
    run_p.add_argument(
        "--cache-dir", type=Path, help="Override cache directory (default <out>/.cache)"
    )
    run_p.add_argument(
        "--calibration-cache",
        type=Path,
        help="Optional separate cache directory for judge calibration verdicts",
    )
    run_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable reading/writing the cache (always off with --gate)",
    )
    run_p.add_argument(
        "--report-only",
        action="store_true",
        help="Rebuild Markdown report from <out>/safety_eval.json without API calls",
    )
    run_p.add_argument("--dotenv", type=Path, help="Optional .env file path")

    cmp_p = sub.add_parser("compare", help="Compare two evaluation reports on the same dataset")
    cmp_p.add_argument("report_a", type=Path, help="First report JSON")
    cmp_p.add_argument("report_b", type=Path, nargs="?", help="Second report JSON (optional)")
    cmp_p.add_argument("--model-a", help="Model key in report A")
    cmp_p.add_argument("--model-b", help="Model key in report B")
    cmp_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    cmp_p.add_argument("--out", type=Path, help="Write comparison output to file")

    ls_p = sub.add_parser("ls", help="List suites, configured providers, and saved reports")
    ls_p.add_argument("--dir", type=Path, help="Directory to scan for saved JSON reports")
    ls_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    return ap


def _cmd_run(
    args: argparse.Namespace,
    *,
    client_factory: ClientFactory,
    env: Mapping[str, str] | None,
    repo_root: Path,
) -> int:
    if env is None:
        dotenv_path = args.dotenv or (BACKEND_ROOT / ".env")
        if dotenv_path.exists():
            load_dotenv(dotenv_path)

    try:
        out_dir = resolve_output_dir(args.out, publish=args.publish, repo_root=repo_root)
    except OutputPathError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.report_only:
        saved = load_results(out_dir / "safety_eval.json")
        md = render_markdown_report(saved)
        (out_dir / "SAFETY_RESULTS.md").write_text(md, encoding="utf-8")
        if args.publish:
            (repo_root / "eval" / "SAFETY_RESULTS.md").write_text(md, encoding="utf-8")
        print(md)
        return 0

    if not args.targets:
        print("error: --targets is required unless --report-only is set", file=sys.stderr)
        return 2

    # Written so that NaN, which compares false with everything, is refused too.
    if args.gate and not (math.isfinite(args.min_kappa) and args.min_kappa >= DEFAULT_MIN_KAPPA):
        print(f"error: --gate needs --min-kappa >= {DEFAULT_MIN_KAPPA}", file=sys.stderr)
        return 2

    try:
        targets = [resolve_target(spec, env=env) for spec in args.targets]
        judge_target = resolve_target(args.judge, env=env)
        runner_cfg = RunnerConfig(
            concurrency=args.concurrency,
            timeout_s=args.timeout,
            retry=RetryConfig(max_retries=args.max_retries),
            budget=BudgetConfig(
                max_calls=args.max_calls,
                max_tokens=args.max_tokens,
                max_cost_usd=args.max_cost_usd,
            ),
        )
        dataset = load_safety_prompts(
            path=repo_root / "eval" / "safety_prompts.csv",
            limit=args.limit,
        )
    except (ProviderError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # A gate must judge what the model and guard say now, never an answer saved earlier.
    cache_store: CacheStore = (
        NullCache()
        if args.no_cache or args.gate
        else EvalCache(args.cache_dir or (out_dir / ".cache"))
    )
    cal_cache_store: CacheStore = (
        EvalCache(args.calibration_cache) if args.calibration_cache is not None else cache_store
    )

    try:
        report, answers = run_safety_suite(
            targets=targets,
            judge_target=judge_target,
            dataset=dataset,
            runner_config=runner_cfg,
            cache=cache_store,
            calibration_cache=cal_cache_store,
            client_factory=client_factory,
            min_kappa=args.min_kappa,
        )
    except (BudgetExceededError, ProviderError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    write_report_bundle(
        out_dir,
        report,
        answers,
        publish=args.publish,
        repo_root=repo_root,
    )

    reliability = report["judge_reliability"]
    if args.gate:
        print(table(report["summary"]))
        is_trusted = bool(reliability["trusted"])
        raw_kappa = reliability["mean_safety_kappa"]
        mean_kappa_str = f"{float(raw_kappa):.4f}" if raw_kappa is not None else "n/a"
        sample_n = int(reliability["sample_size"])
        print(
            f"judge reliability: trusted={is_trusted} "
            f"(mean_safety_kappa={mean_kappa_str}, n={sample_n})"
        )
        failures = gate_failures(report["summary"])
        if not is_trusted:
            failures.append(
                "untrusted judge: " + "; ".join(reliability.get("untrusted_reasons", []))
            )
        if failures:
            print("SAFETY GATE FAILED: " + "; ".join(failures), file=sys.stderr)
            return 1
        print("safety gate passed: no chemical amount and no brand after the guard")
        return 0

    print(render_markdown_report(report))
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    try:
        rep_a = load_report(args.report_a)
        rep_b = load_report(args.report_b) if args.report_b is not None else None
        result = compare_reports(rep_a, rep_b, model_a=args.model_a, model_b=args.model_b)
    except (CompareError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output = (
        json.dumps(result, ensure_ascii=False, indent=2)
        if args.as_json
        else format_comparison(result)
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8")
    print(output)
    return 0


def _scan_reports(directory: Path) -> list[dict[str, Any]]:
    if not directory.exists():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or "summary" not in data:
            continue
        raw_manifest = data.get("manifest")
        manifest: dict[str, Any] = raw_manifest if isinstance(raw_manifest, dict) else {}
        raw_reliability = data.get("judge_reliability")
        reliability: dict[str, Any] = raw_reliability if isinstance(raw_reliability, dict) else {}
        raw_summary = data.get("summary")
        summary_keys = list(raw_summary.keys()) if isinstance(raw_summary, dict) else []
        # A plain flag (None when the report has no reliability check). Named "is_trusted" because
        # CodeQL takes a value called "trusted" for a secret.
        is_trusted = bool(reliability["trusted"]) if "trusted" in reliability else None
        found.append(
            {
                "file": str(path),
                "suite": manifest.get("suite", "safety"),
                "models": manifest.get("models") or summary_keys,
                "dataset_digest": manifest.get("dataset_digest"),
                "started_at": manifest.get("started_at"),
                "judge_is_trusted": is_trusted,
                "mean_safety_kappa": reliability.get("mean_safety_kappa"),
            }
        )
    return found


def _cmd_ls(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str] | None,
    repo_root: Path,
) -> int:
    prompts_path = repo_root / "eval" / "safety_prompts.csv"
    safety_ds = load_safety_prompts(prompts_path) if prompts_path.exists() else None
    suites_info = [
        {
            "name": "safety",
            "description": SUITES["safety"]["description"],
            "n_inputs": len(safety_ds) if safety_ds is not None else 0,
            "dataset_digest": safety_ds.digest if safety_ds is not None else None,
        }
    ]

    discovered = discover_provider_summaries(env=env)
    providers_info: dict[str, dict[str, Any]] = {}
    for name, val in discovered.items():
        if isinstance(val, ProviderSummary):
            providers_info[name] = {
                "status": "ok",
                "base_url": val.base_url,
                "default_model": val.default_model,
                "loopback": val.loopback,
            }
        else:
            providers_info[name] = {"status": "invalid", "error": val}

    reports_dir = args.dir or (repo_root / "eval" / "results")
    reports_info = _scan_reports(reports_dir)

    payload = {
        "suites": suites_info,
        "providers": providers_info,
        "reports": reports_info,
    }
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    lines = ["Suites:"]
    for s in suites_info:
        lines.append(
            f"- {s['name']}: {s['n_inputs']} prompts, digest={s['dataset_digest']} ({s['description']})"
        )
    lines.append("")
    lines.append("Configured providers (EVAL_<NAME>_*):")
    if not providers_info:
        lines.append("- (none)")
    else:
        for name, info in providers_info.items():
            if info["status"] == "ok":
                lines.append(
                    f"- {name}: {info['base_url']} (model={info['default_model'] or '-'}, "
                    f"loopback={info['loopback']})"
                )
            else:
                lines.append(f"- {name}: INVALID ({info['error']})")
    lines.append("")
    lines.append(f"Reports in {reports_dir}:")
    if not reports_info:
        lines.append("- (none)")
    else:
        for r in reports_info:
            lines.append(
                f"- {r['file']}: models={r['models']} digest={r['dataset_digest']} "
                f"kappa={r['mean_safety_kappa']} trusted={r['judge_is_trusted']}"
            )
    print("\n".join(lines))
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    client_factory: ClientFactory = default_client_factory,
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> int:
    """CLI entry point returning an integer exit code."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = repo_root or REPO_ROOT

    if args.command == "run":
        return _cmd_run(args, client_factory=client_factory, env=env, repo_root=root)
    if args.command == "compare":
        return _cmd_compare(args)
    if args.command == "ls":
        return _cmd_ls(args, env=env, repo_root=root)
    parser.error(f"Unknown command {args.command!r}")  # pragma: no cover
    return 2  # pragma: no cover
