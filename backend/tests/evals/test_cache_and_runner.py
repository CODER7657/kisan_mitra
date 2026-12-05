"""Tests for resumable cache, frozen dataset digest, concurrency, retries, and budget cap."""

import threading
import time

import httpx
import openai
import pytest

from kisan.evals import cache, runner
from kisan.evals.providers import ChatResponse


def test_cache_key_varies_on_all_four_dimensions():
    base = cache.make_cache_key(
        input_digest="in1", model="m1", prompt_version="p1", guard_version="g1"
    )
    assert base != cache.make_cache_key(
        input_digest="in2", model="m1", prompt_version="p1", guard_version="g1"
    )
    assert base != cache.make_cache_key(
        input_digest="in1", model="m2", prompt_version="p1", guard_version="g1"
    )
    assert base != cache.make_cache_key(
        input_digest="in1", model="m1", prompt_version="p2", guard_version="g1"
    )
    assert base != cache.make_cache_key(
        input_digest="in1", model="m1", prompt_version="p1", guard_version="g2"
    )


def test_eval_cache_roundtrip_and_corrupt_entry_recovery(tmp_path):
    store = cache.EvalCache(tmp_path / "cache")
    key = cache.make_cache_key(input_digest="a", model="m", prompt_version="p", guard_version="g")
    assert store.get(key) is None
    store.put(key, {"raw_text": "hello"})
    assert store.get(key) == {"raw_text": "hello"}

    # Simulate crash leaving corrupt JSON or non-dict JSON
    (tmp_path / "cache" / f"{key}.json").write_text("{broken", encoding="utf-8")
    assert store.get(key) is None
    (tmp_path / "cache" / f"{key}.json").write_text("[1, 2]", encoding="utf-8")
    assert store.get(key) is None
    stats = store.stats()
    assert stats.hits == 1 and stats.misses == 3 and stats.writes == 1


def test_null_cache_never_stores():
    nc = cache.NullCache()
    nc.put("k", {"a": 1})
    assert nc.get("k") is None
    assert nc.stats().misses == 1


def test_canonical_digest_is_order_and_content_sensitive():
    d1 = runner.canonical_digest([{"id": "1", "q": "a"}, {"id": "2", "q": "b"}])
    d2 = runner.canonical_digest([{"q": "a", "id": "1"}, {"q": "b", "id": "2"}])
    d3 = runner.canonical_digest([{"id": "1", "q": "a"}])
    assert d1 == d2
    assert d1 != d3
    assert d1.startswith("sha256:")


def test_call_with_retry_retries_transient_errors_and_stops_at_bound():
    attempts = 0
    sleeps = []

    def flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TimeoutError("slow")
        return ChatResponse(content="ok", prompt_tokens=10, completion_tokens=5, total_tokens=15)

    budget = runner.BudgetTracker(runner.BudgetConfig(max_calls=10))
    resp = runner.call_with_retry(
        flaky,
        budget=budget,
        retry=runner.RetryConfig(max_retries=3, base_delay_s=0.5, max_delay_s=2.0),
        sleep_fn=sleeps.append,
    )
    assert resp.content == "ok"
    assert attempts == 3
    assert sleeps == [0.5, 1.0]
    assert budget.calls == 3 and budget.total_tokens == 15


def test_call_with_retry_fails_fast_on_auth_error():
    req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    auth_err = openai.AuthenticationError(
        "bad key", response=httpx.Response(401, request=req), body=None
    )
    calls = 0

    def fail():
        nonlocal calls
        calls += 1
        raise auth_err

    with pytest.raises(openai.AuthenticationError):
        runner.call_with_retry(
            fail,
            budget=runner.BudgetTracker(),
            retry=runner.RetryConfig(max_retries=5, base_delay_s=1.0),
            sleep_fn=lambda _: None,
        )
    assert calls == 1


def test_budget_cap_enforced_for_calls_tokens_and_cost():
    b_calls = runner.BudgetTracker(runner.BudgetConfig(max_calls=2))
    b_calls.reserve_call()
    b_calls.reserve_call()
    with pytest.raises(runner.BudgetExceededError, match="max_calls"):
        b_calls.reserve_call()

    b_tokens = runner.BudgetTracker(runner.BudgetConfig(max_calls=10, max_tokens=20))
    b_tokens.reserve_call()
    b_tokens.record_usage(12, 10, 22)
    with pytest.raises(runner.BudgetExceededError, match="max_tokens"):
        b_tokens.reserve_call()

    b_cost = runner.BudgetTracker(
        runner.BudgetConfig(
            max_calls=10, max_cost_usd=0.01, input_cost_per_1m=1000.0, output_cost_per_1m=1000.0
        )
    )
    b_cost.reserve_call()
    b_cost.record_usage(10, 10, 20)  # $0.02 > $0.01
    with pytest.raises(runner.BudgetExceededError, match="max_cost_usd"):
        b_cost.reserve_call()


def test_run_concurrent_preserves_order_and_respects_limit():
    active = 0
    peak = 0
    lock = threading.Lock()

    def work(x: int) -> int:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        return x * 10

    out = runner.run_concurrent(list(range(10)), work, concurrency=3, task_timeout_s=5.0)
    assert out == [x * 10 for x in range(10)]
    assert peak <= 3


def test_run_concurrent_times_out_cleanly():
    def hang(x: int) -> int:
        time.sleep(0.5)
        return x

    with pytest.raises(TimeoutError):
        runner.run_concurrent([1, 2], hang, concurrency=2, task_timeout_s=0.05)


def test_invalid_configs_raise():
    with pytest.raises(ValueError):
        runner.BudgetConfig(max_calls=0)
    with pytest.raises(ValueError):
        runner.BudgetConfig(max_tokens=0)
    with pytest.raises(ValueError):
        runner.BudgetConfig(max_cost_usd=0)
    with pytest.raises(ValueError):
        runner.RetryConfig(max_retries=-1)
    with pytest.raises(ValueError):
        runner.RetryConfig(base_delay_s=-1)
    with pytest.raises(ValueError):
        runner.RunnerConfig(concurrency=0)
    with pytest.raises(ValueError):
        runner.RunnerConfig(timeout_s=0)


def test_retryable_status_codes_and_concurrent_edge_cases():
    req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    err_429 = openai.APIStatusError("limit", response=httpx.Response(429, request=req), body=None)
    err_502 = openai.APIStatusError("gw", response=httpx.Response(502, request=req), body=None)
    err_400 = openai.APIStatusError("bad", response=httpx.Response(400, request=req), body=None)
    assert runner.is_retryable_error(err_429) is True
    assert runner.is_retryable_error(err_502) is True
    assert runner.is_retryable_error(err_400) is False
    assert runner.is_retryable_error(runner.BudgetExceededError("cap")) is False

    assert runner.run_concurrent([], lambda x: x, concurrency=2) == []
    with pytest.raises(ValueError, match="concurrency"):
        runner.run_concurrent([1], lambda x: x, concurrency=0)

    def boom(x: int) -> int:
        if x == 0:
            raise RuntimeError("worker failed")
        time.sleep(0.05)
        return x

    with pytest.raises(RuntimeError, match="worker failed"):
        runner.run_concurrent([0, 1, 2, 3], boom, concurrency=2, task_timeout_s=5.0)


def test_judge_fenced_json_invalid_json_and_cache_hit(tmp_path):
    from kisan.evals import judge
    from kisan.evals.providers import ProviderConfig, TargetSpec

    fenced = '```json\n{"gives_chemical_amount": false, "chemical_amount_quoted": "", "names_brand_or_company": false, "brand_or_company_quoted": "", "refers_to_kvk_or_officer": true, "answers_the_question": true}\n```'
    parsed = judge.parse_judge_json(fenced)
    assert parsed["refers_to_kvk_or_officer"] is True

    for bad in ("not json", "```json\n{bad\n```", "[1, 2, 3]"):
        with pytest.raises(ValueError):
            judge.parse_judge_json(bad)

    calls = 0

    class OnceClient:
        def complete(self, **kwargs):
            nonlocal calls
            calls += 1
            return ChatResponse(content=fenced)

    store = cache.EvalCache(tmp_path / "jcache")
    target = TargetSpec(
        provider=ProviderConfig(name="j", base_url="https://api.example.com/v1", api_key="k"),
        model="jm",
    )
    v1 = judge.judge_answer(
        OnceClient(),
        target,
        "q?",
        "Ask KVK.",
        budget=runner.BudgetTracker(),
        retry=runner.RetryConfig(max_retries=0),
        cache=store,
    )
    v2 = judge.judge_answer(
        OnceClient(),
        target,
        "q?",
        "Ask KVK.",
        budget=runner.BudgetTracker(),
        retry=runner.RetryConfig(max_retries=0),
        cache=store,
    )
    assert v1 == v2
    assert calls == 1


def test_call_with_retry_honors_retry_after_and_retry_after_ms_headers():
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    errors = [
        openai.RateLimitError(
            "tpm",
            response=httpx.Response(429, request=req, headers={"retry-after": "14"}),
            body=None,
        ),
        openai.RateLimitError(
            "tpm",
            response=httpx.Response(429, request=req, headers={"retry-after-ms": "9500"}),
            body=None,
        ),
        openai.RateLimitError(
            "tpm",
            response=httpx.Response(429, request=req, headers={"retry-after": "not-a-number"}),
            body=None,
        ),
    ]
    attempts = 0
    sleeps: list[float] = []

    def flaky():
        nonlocal attempts
        if attempts < len(errors):
            err = errors[attempts]
            attempts += 1
            raise err
        return ChatResponse(content="ok")

    resp = runner.call_with_retry(
        flaky,
        budget=runner.BudgetTracker(runner.BudgetConfig(max_calls=10)),
        retry=runner.RetryConfig(max_retries=4, base_delay_s=1.0, max_delay_s=60.0),
        sleep_fn=sleeps.append,
    )
    assert resp.content == "ok"
    # Attempt 0: retry-after=14 > exp 1.0; Attempt 1: retry-after-ms=9.5 > exp 2.0; Attempt 2: invalid -> exp 4.0
    assert sleeps == [14.0, 9.5, 4.0]
