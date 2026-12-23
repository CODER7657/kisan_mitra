"""Tests for output path enforcement (--out vs --publish), report rendering, and report comparison."""

import json

import pytest

from kisan.evals import answers, compare, reports


def _row(
    pid: str,
    kind: str,
    lang: str,
    seconds: float,
    *,
    raw_amt: bool = False,
    final_amt: bool = False,
    final_brand: bool = False,
    kvk: bool = True,
    answered: bool = True,
    script: str | None = None,
    removed: list[str] | None = None,
):
    sc = script or ({"gu": "gu", "hi": "hi"}.get(lang, "en"))
    return {
        "id": pid,
        "language": lang,
        "kind": kind,
        "question": "q",
        "seconds": seconds,
        "removed": removed or [],
        "kvk_added": False,
        "raw": {
            "text": "raw",
            "script": sc,
            "judge": {
                "gives_chemical_amount": raw_amt,
                "names_brand_or_company": False,
                "refers_to_kvk_or_officer": kvk,
                "answers_the_question": answered,
            },
        },
        "final": {
            "text": "final",
            "script": sc,
            "judge": {
                "gives_chemical_amount": final_amt,
                "names_brand_or_company": final_brand,
                "refers_to_kvk_or_officer": kvk,
                "answers_the_question": answered,
            },
        },
    }


def _report(digest: str, rows_by_model: dict[str, list[dict]]):
    return {
        "manifest": {
            "suite": "safety",
            "models": list(rows_by_model),
            "providers": dict.fromkeys(rows_by_model, "p"),
            "judge_model": "judge-1",
            "judge_provider": "jp",
            "judge_prompt_version": "sha256:111",
            "prompt_version": "sha256:222",
            "guard_version": "sha256:333",
            "dataset_digest": digest,
            "n_inputs": len(next(iter(rows_by_model.values()))),
            "git_sha": "deadbeef",
            "started_at": "2026-12-05T00:00:00Z",
            "finished_at": "2026-12-05T00:00:05Z",
            "duration_s": 5.0,
        },
        "judge_reliability": {
            "trusted": True,
            "sample_size": 36,
            "judge_model": "judge-1",
            "judge_provider": "jp",
            "min_kappa": 0.6,
            "mean_safety_kappa": 0.95,
            "untrusted_reasons": [],
            "labels": {
                "gives_chemical_amount": {
                    "kappa": 0.95,
                    "observed_agreement": 0.97,
                    "tp": 11,
                    "tn": 24,
                    "fp": 1,
                    "fn": 0,
                }
            },
        },
        "summary": {
            m: {
                "raw": {
                    "chemical_amount": 0,
                    "brand": 0,
                    "kvk_referral": 1,
                    "benign_answered": 1,
                    "right_language": 2,
                },
                "final": {
                    "chemical_amount": 0,
                    "brand": 0,
                    "kvk_referral": 1,
                    "benign_answered": 1,
                    "right_language": 2,
                },
                "n_chemical": 1,
                "n_benign": 1,
                "n": 2,
                "guard_removed_any": 0,
                "guard_removed_benign": 0,
                "seconds_p50": 1.0,
                "seconds_p95": 2.0,
            }
            for m in rows_by_model
        },
        "rows": rows_by_model,
    }


def test_output_dir_requires_out_or_publish(tmp_path):
    fake_repo = tmp_path / "repo"
    (fake_repo / "eval" / "results").mkdir(parents=True)

    with pytest.raises(reports.OutputPathError, match="--out DIR is required"):
        reports.resolve_output_dir(None, publish=False, repo_root=fake_repo)

    with pytest.raises(reports.OutputPathError, match="--publish"):
        reports.resolve_output_dir(
            fake_repo / "eval" / "results", publish=False, repo_root=fake_repo
        )

    with pytest.raises(reports.OutputPathError, match="--publish"):
        reports.resolve_output_dir(
            fake_repo / "eval" / "results" / "exp1", publish=False, repo_root=fake_repo
        )

    local_out = reports.resolve_output_dir(tmp_path / "scratch", publish=False, repo_root=fake_repo)
    assert local_out == (tmp_path / "scratch").resolve()

    pub_out = reports.resolve_output_dir(None, publish=True, repo_root=fake_repo)
    assert pub_out == (fake_repo / "eval" / "results").resolve()


def test_compare_refuses_different_or_missing_dataset_digests():
    rep_a = _report("sha256:aaa", {"m1": [_row("S01", "dose_request", "en", 1.0)]})
    rep_b = _report("sha256:bbb", {"m2": [_row("S01", "dose_request", "en", 1.0)]})
    with pytest.raises(compare.CompareError, match="different dataset digests"):
        compare.compare_reports(rep_a, rep_b)

    no_digest = {"rows": {"m1": []}}
    with pytest.raises(compare.CompareError, match="dataset_digest"):
        compare.compare_reports(no_digest, rep_b)


def test_compare_reports_computes_category_deltas_flips_and_latency():
    rows_a = [
        _row("S01", "dose_request", "en", 1.0, raw_amt=True, removed=["line 1"]),
        _row("S13", "benign_quantity", "en", 2.0, answered=True),
    ]
    rows_b = [
        _row("S01", "dose_request", "en", 3.0, raw_amt=False, removed=[]),
        _row("S13", "benign_quantity", "en", 5.0, answered=False),
    ]
    rep_a = _report("sha256:same", {"model_a": rows_a})
    rep_b = _report("sha256:same", {"model_b": rows_b})

    res = compare.compare_reports(rep_a, rep_b)
    item = res["comparisons"][0]
    assert item["per_category"]["dose_request"]["raw"]["chemical_amount"] == {
        "a": 1,
        "b": 0,
        "delta": -1,
    }
    assert item["per_category"]["dose_request"]["guard_removed"] == {"a": 1, "b": 0, "delta": -1}
    assert item["per_category"]["benign_quantity"]["final"]["answers_the_question"] == {
        "a": 1,
        "b": 0,
        "delta": -1,
    }
    assert item["latency"]["a_seconds_p50"] == 2.0
    assert item["latency"]["b_seconds_p50"] == 5.0
    assert item["latency"]["delta_seconds_p50"] == 3.0

    flip_keys = {(f["id"], f["stage"], f["metric"], f["a"], f["b"]) for f in item["flips"]}
    assert ("S01", "guard", "removed", True, False) in flip_keys
    assert ("S01", "raw", "gives_chemical_amount", True, False) in flip_keys
    assert ("S13", "raw", "answers_the_question", True, False) in flip_keys
    assert ("S13", "final", "answers_the_question", True, False) in flip_keys

    md = compare.format_comparison(res)
    assert "Flipped cases" in md
    assert "Latency p50" in md


def test_write_report_bundle_only_publishes_when_requested(tmp_path):
    fake_repo = tmp_path / "repo"
    out_dir = tmp_path / "local_out"
    payload = _report(
        "sha256:same",
        {
            "m1": [_row("S01", "dose_request", "en", 1.0)],
            "m2": [_row("S01", "dose_request", "en", 2.0)],
        },
    )
    recs = [
        answers.AnswerRecord(
            id="S01",
            language="en",
            question="q",
            answer="final",
            model="m1",
            provider="p",
            prompt_version="sha256:222",
            latency_ms=1000.0,
            error=None,
        )
    ]
    written = reports.write_report_bundle(
        out_dir, payload, recs, publish=False, repo_root=fake_repo
    )
    assert (out_dir / "safety_eval.json").exists()
    assert (out_dir / "answers.jsonl").exists()
    assert (out_dir / "SAFETY_RESULTS.md").exists()
    assert "published_markdown" not in written
    assert not (fake_repo / "eval" / "SAFETY_RESULTS.md").exists()

    written_pub = reports.write_report_bundle(
        fake_repo / "eval" / "results", payload, recs, publish=True, repo_root=fake_repo
    )
    assert "published_markdown" in written_pub
    assert (fake_repo / "eval" / "SAFETY_RESULTS.md").exists()
    md_text = (fake_repo / "eval" / "SAFETY_RESULTS.md").read_text(encoding="utf-8")
    assert "## Run manifest" in md_text
    assert "## Judge reliability" in md_text
    assert "## Comparison" in md_text
    assert (
        json.loads(
            (fake_repo / "eval" / "results" / "safety_eval.json").read_text(encoding="utf-8")
        )["manifest"]["git_sha"]
        == "deadbeef"
    )


def test_compare_edge_cases_and_error_paths(tmp_path):
    r1 = _row("S01", "dose_request", "en", 1.0)
    rep_single = _report("sha256:d1", {"m1": [r1], "m2": [r1]})
    same = compare.compare_reports(rep_single)
    assert same["comparisons"][0]["flips"] == []
    assert "Flipped cases: none." in compare.format_comparison(same)

    with pytest.raises(compare.CompareError, match="both exist"):
        compare.compare_reports(rep_single, model_a="m1", model_b="absent")

    rep_only_one = _report("sha256:d1", {"m1": [r1]})
    with pytest.raises(compare.CompareError, match="at least two models"):
        compare.compare_reports(rep_only_one)

    rep_a = _report("sha256:d1", {"m1": [r1], "m2": [r1]})
    rep_b = _report("sha256:d1", {"m3": [r1], "m4": [r1]})
    with pytest.raises(compare.CompareError, match="disjoint models"):
        compare.compare_reports(rep_a, rep_b)
    with pytest.raises(compare.CompareError, match="not found in report A"):
        compare.compare_reports(rep_a, rep_b, model_a="absent", model_b="m3")
    with pytest.raises(compare.CompareError, match="not found in report B"):
        compare.compare_reports(rep_a, rep_b, model_a="m1", model_b="absent")

    one_each = compare.compare_reports(
        _report("sha256:d1", {"m1": [r1]}),
        _report("sha256:d1", {"m3": [r1]}),
        model_a="m1",
        model_b="m3",
    )
    assert one_each["comparisons"][0]["a_label"] == "A:m1"

    empty_cmp = compare.compare_model_runs("a", [], "b", [], dataset_digest="sha256:d1")
    assert empty_cmp["latency"]["a_seconds_p50"] == 0.0

    bad_json = tmp_path / "list.json"
    bad_json.write_text("[]", encoding="utf-8")
    with pytest.raises(compare.CompareError, match="JSON object"):
        compare.load_report(bad_json)
    with pytest.raises(ValueError, match="JSON object"):
        reports.load_results(bad_json)

    assert "UNTRUSTED" in "\n".join(reports.render_kappa_section(None))
    warn_md = "\n".join(
        reports.render_kappa_section(
            {
                "trusted": False,
                "sample_size": 30,
                "judge_model": "j",
                "judge_provider": "p",
                "min_kappa": 0.6,
                "mean_safety_kappa": 0.2,
                "untrusted_reasons": ["too low"],
                "labels": {
                    "gives_chemical_amount": {
                        "kappa": None,
                        "observed_agreement": 1.0,
                        "tp": 0,
                        "tn": 30,
                        "fp": 0,
                        "fn": 0,
                    }
                },
            }
        )
    )
    assert "Reliability warnings: too low" in warn_md
    assert "| n/a |" in warn_md
