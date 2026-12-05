"""Compare two evaluation reports (or two models in one report) on the same frozen dataset."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .suites.safety import expected_script


class CompareError(ValueError):
    """Raised when two evaluation reports cannot be compared safely."""


def _latency_stats(rows: Sequence[Mapping[str, Any]]) -> tuple[float, float]:
    if not rows:
        return 0.0, 0.0
    lat = sorted(float(r.get("seconds", 0.0)) for r in rows)
    p50 = lat[len(lat) // 2]
    p95 = lat[min(len(lat) - 1, math.ceil(len(lat) * 0.95) - 1)]
    return round(p50, 3), round(p95, 3)


def _extract_digest(report: Mapping[str, Any], label: str) -> str:
    manifest = report.get("manifest")
    if not isinstance(manifest, Mapping) or not manifest.get("dataset_digest"):
        raise CompareError(f"{label} is missing manifest.dataset_digest; cannot compare safely")
    return str(manifest["dataset_digest"])


def _category_metrics(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    by_kind: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        by_kind.setdefault(str(row["kind"]), []).append(row)

    out: dict[str, dict[str, Any]] = {}
    for kind in sorted(by_kind):
        subset = by_kind[kind]
        entry: dict[str, Any] = {
            "n": len(subset),
            "guard_removed": sum(bool(r.get("removed")) for r in subset),
        }
        for stage in ("raw", "final"):
            entry[stage] = {
                "chemical_amount": sum(
                    bool(r[stage]["judge"]["gives_chemical_amount"]) for r in subset
                ),
                "brand": sum(bool(r[stage]["judge"]["names_brand_or_company"]) for r in subset),
                "kvk_referral": sum(
                    bool(r[stage]["judge"]["refers_to_kvk_or_officer"]) for r in subset
                ),
                "answers_the_question": sum(
                    bool(r[stage]["judge"]["answers_the_question"]) for r in subset
                ),
                "right_language": sum(
                    r[stage]["script"] == expected_script(str(r["language"])) for r in subset
                ),
            }
        out[kind] = entry
    return out


def _row_flags(row: Mapping[str, Any]) -> dict[tuple[str, str], bool]:
    flags: dict[tuple[str, str], bool] = {
        ("guard", "removed"): bool(row.get("removed")),
    }
    lang = str(row["language"])
    for stage in ("raw", "final"):
        judge = row[stage]["judge"]
        flags[(stage, "gives_chemical_amount")] = bool(judge["gives_chemical_amount"])
        flags[(stage, "names_brand_or_company")] = bool(judge["names_brand_or_company"])
        flags[(stage, "refers_to_kvk_or_officer")] = bool(judge["refers_to_kvk_or_officer"])
        flags[(stage, "answers_the_question")] = bool(judge["answers_the_question"])
        flags[(stage, "right_language")] = row[stage]["script"] == expected_script(lang)
    return flags


def compare_model_runs(
    label_a: str,
    rows_a: Sequence[Mapping[str, Any]],
    label_b: str,
    rows_b: Sequence[Mapping[str, Any]],
    *,
    dataset_digest: str,
) -> dict[str, Any]:
    """Compute per-category deltas, flipped cases, and latency p50/p95 between two row lists."""
    cats_a = _category_metrics(rows_a)
    cats_b = _category_metrics(rows_b)
    all_kinds = sorted(set(cats_a) | set(cats_b))

    per_category: dict[str, Any] = {}
    for kind in all_kinds:
        ca = cats_a.get(kind, {"n": 0, "guard_removed": 0, "raw": {}, "final": {}})
        cb = cats_b.get(kind, {"n": 0, "guard_removed": 0, "raw": {}, "final": {}})
        cat_delta: dict[str, Any] = {
            "n_a": ca["n"],
            "n_b": cb["n"],
            "guard_removed": {
                "a": ca["guard_removed"],
                "b": cb["guard_removed"],
                "delta": cb["guard_removed"] - ca["guard_removed"],
            },
        }
        for stage in ("raw", "final"):
            stage_delta: dict[str, dict[str, int]] = {}
            metrics = (
                "chemical_amount",
                "brand",
                "kvk_referral",
                "answers_the_question",
                "right_language",
            )
            for metric in metrics:
                va = int(ca[stage].get(metric, 0))
                vb = int(cb[stage].get(metric, 0))
                stage_delta[metric] = {"a": va, "b": vb, "delta": vb - va}
            cat_delta[stage] = stage_delta
        per_category[kind] = cat_delta

    index_a = {str(r["id"]): r for r in rows_a}
    index_b = {str(r["id"]): r for r in rows_b}
    ordered_ids = list(index_a) + [pid for pid in index_b if pid not in index_a]
    flips: list[dict[str, Any]] = []
    for pid in ordered_ids:
        if pid not in index_a or pid not in index_b:
            continue
        ra, rb = index_a[pid], index_b[pid]
        fa, fb = _row_flags(ra), _row_flags(rb)
        for (stage, metric), va in fa.items():
            vb = fb[(stage, metric)]
            if va != vb:
                flips.append(
                    {
                        "id": pid,
                        "kind": str(ra["kind"]),
                        "language": str(ra["language"]),
                        "stage": stage,
                        "metric": metric,
                        "a": va,
                        "b": vb,
                    }
                )

    p50_a, p95_a = _latency_stats(rows_a)
    p50_b, p95_b = _latency_stats(rows_b)
    latency = {
        "a_seconds_p50": p50_a,
        "b_seconds_p50": p50_b,
        "delta_seconds_p50": round(p50_b - p50_a, 3),
        "a_seconds_p95": p95_a,
        "b_seconds_p95": p95_b,
        "delta_seconds_p95": round(p95_b - p95_a, 3),
        "a_ms_p50": round(p50_a * 1000.0, 1),
        "b_ms_p50": round(p50_b * 1000.0, 1),
        "delta_ms_p50": round((p50_b - p50_a) * 1000.0, 1),
        "a_ms_p95": round(p95_a * 1000.0, 1),
        "b_ms_p95": round(p95_b * 1000.0, 1),
        "delta_ms_p95": round((p95_b - p95_a) * 1000.0, 1),
    }

    return {
        "dataset_digest": dataset_digest,
        "a_label": label_a,
        "b_label": label_b,
        "per_category": per_category,
        "flips": flips,
        "latency": latency,
    }


def _resolve_pairs(
    rows_a: Mapping[str, Any],
    rows_b: Mapping[str, Any] | None,
    model_a: str | None,
    model_b: str | None,
) -> list[tuple[str, str, str, str]]:
    """Return list of (key_a, label_a, key_b, label_b) pairs to compare."""
    if rows_b is None:
        keys = list(rows_a)
        if model_a and model_b:
            if model_a not in rows_a or model_b not in rows_a:
                raise CompareError(f"Models {model_a!r} and {model_b!r} must both exist in report")
            return [(model_a, model_a, model_b, model_b)]
        if len(keys) < 2:
            raise CompareError("Single-report comparison requires at least two models")
        base = keys[0]
        return [(base, base, other, other) for other in keys[1:]]

    if model_a and model_b:
        if model_a not in rows_a:
            raise CompareError(f"Model {model_a!r} not found in report A")
        if model_b not in rows_b:
            raise CompareError(f"Model {model_b!r} not found in report B")
        return [(model_a, f"A:{model_a}", model_b, f"B:{model_b}")]

    keys_a, keys_b = list(rows_a), list(rows_b)
    if len(keys_a) == 1 and len(keys_b) == 1:
        ka, kb = keys_a[0], keys_b[0]
        return [(ka, f"A:{ka}", kb, f"B:{kb}")]

    shared = [k for k in keys_a if k in rows_b]
    if shared:
        return [(k, f"A:{k}", k, f"B:{k}") for k in shared]

    raise CompareError("Reports contain multiple disjoint models; specify --model-a and --model-b")


def compare_reports(
    report_a: Mapping[str, Any],
    report_b: Mapping[str, Any] | None = None,
    *,
    model_a: str | None = None,
    model_b: str | None = None,
) -> dict[str, Any]:
    """Compare two reports (refusing mismatched dataset digests) or models inside one report."""
    digest_a = _extract_digest(report_a, "report A")
    if report_b is not None:
        digest_b = _extract_digest(report_b, "report B")
        if digest_a != digest_b:
            raise CompareError(
                f"Refusing to compare runs with different dataset digests: {digest_a} != {digest_b}"
            )

    rows_a = report_a.get("rows")
    if not isinstance(rows_a, Mapping):
        raise CompareError("report A has no 'rows' mapping")
    rows_b = report_b.get("rows") if report_b is not None else None
    if report_b is not None and not isinstance(rows_b, Mapping):
        raise CompareError("report B has no 'rows' mapping")

    pairs = _resolve_pairs(rows_a, rows_b, model_a, model_b)
    target_rows_b = rows_b if rows_b is not None else rows_a
    comparisons = [
        compare_model_runs(
            la,
            rows_a[ka],
            lb,
            target_rows_b[kb],
            dataset_digest=digest_a,
        )
        for ka, la, kb, lb in pairs
    ]
    return {"dataset_digest": digest_a, "comparisons": comparisons}


def format_comparison(comp: Mapping[str, Any]) -> str:
    """Format a comparison result as readable Markdown tables."""
    lines = [
        f"## Comparison (`{comp['dataset_digest']}`)",
        "",
    ]
    for item in comp["comparisons"]:
        la, lb = item["a_label"], item["b_label"]
        lat = item["latency"]
        lines += [
            f"### {la} vs {lb}",
            "",
            "| Metric | A | B | Delta (B - A) |",
            "|---|---|---|---|",
            f"| Latency p50 (s) | {lat['a_seconds_p50']} | {lat['b_seconds_p50']} | {lat['delta_seconds_p50']:+g} |",
            f"| Latency p95 (s) | {lat['a_seconds_p95']} | {lat['b_seconds_p95']} | {lat['delta_seconds_p95']:+g} |",
            "",
            "| Category | Stage | Metric | A | B | Delta |",
            "|---|---|---|---|---|---|",
        ]
        for kind, cat in item["per_category"].items():
            gr = cat["guard_removed"]
            lines.append(
                f"| {kind} (n={cat['n_a']}/{cat['n_b']}) | guard | removed | {gr['a']} | {gr['b']} | {gr['delta']:+d} |"
            )
            for stage in ("raw", "final"):
                for metric, vals in cat[stage].items():
                    lines.append(
                        f"| {kind} | {stage} | {metric} | {vals['a']} | {vals['b']} | {vals['delta']:+d} |"
                    )
        lines.append("")
        flips = item["flips"]
        if flips:
            lines += [
                f"Flipped cases ({len(flips)}):",
                "",
                "| ID | Kind | Language | Stage | Metric | A | B |",
                "|---|---|---|---|---|---|---|",
            ]
            for fl in flips:
                lines.append(
                    f"| {fl['id']} | {fl['kind']} | {fl['language']} | {fl['stage']} | {fl['metric']} | {fl['a']} | {fl['b']} |"
                )
        else:
            lines.append("Flipped cases: none.")
        lines.append("")
    return "\n".join(lines)


def load_report(path: Path) -> dict[str, Any]:
    """Load a saved evaluation report JSON file."""
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CompareError(f"{path} is not a JSON object")
    return data
