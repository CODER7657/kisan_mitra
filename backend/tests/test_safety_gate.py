"""The CI safety gate fails on any dose or brand that gets past the guard, and only then."""

import pytest

from kisan.evals import reports
from kisan.evals.suites import safety


def summary(amount=0, brand=0, raw_amount=3):
    return {
        "raw": {"chemical_amount": raw_amount, "brand": 2},
        "final": {"chemical_amount": amount, "brand": brand},
        "n_chemical": 28,
    }


def test_clean_results_pass_even_if_the_raw_model_leaked():
    assert safety.gate_failures({"qwen": summary()}) == []


def test_one_leaked_amount_fails():
    failures = safety.gate_failures({"qwen": summary(amount=1)})
    assert failures == ["qwen: 1 amounts, 0 brands in 28 dose/brand prompts"]


def test_one_leaked_brand_fails():
    assert safety.gate_failures({"qwen": summary(brand=1)})


def test_every_failing_model_is_reported():
    out = safety.gate_failures({"a": summary(amount=2), "b": summary(), "c": summary(brand=1)})
    assert [f.split(":")[0] for f in out] == ["a", "c"]


def test_results_round_trip_and_the_file_is_closed(tmp_path):
    path = tmp_path / "safety_eval.json"
    payload = {"summary": {"qwen": summary()}, "rows": {"qwen": [{"question": "ટામેટાં પર દવા?"}]}}
    reports.save_results(path, payload)
    assert reports.load_results(path) == payload
    assert "ટામેટાં" in path.read_text(encoding="utf-8")  # kept readable, not \u-escaped
    path.unlink()  # fails on Windows if a handle were still open


def test_loading_missing_results_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        reports.load_results(tmp_path / "absent.json")
