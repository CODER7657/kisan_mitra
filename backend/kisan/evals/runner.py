"""Concurrent, budgeted, retry-bounded evaluation runner with frozen input digests."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any

import openai

from .providers import ChatResponse


def canonical_digest(records: Iterable[Any]) -> str:
    """Compute a platform-independent SHA-256 digest for frozen dataset records."""
    payload = json.dumps(list(records), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True)
class FrozenDataset[T]:
    """Immutable evaluation inputs paired with their canonical content digest."""

    name: str
    items: tuple[T, ...]
    digest: str

    def __len__(self) -> int:
        return len(self.items)


class BudgetExceededError(RuntimeError):
    """Raised when a run exceeds its configured call, token, or cost budget."""


@dataclass(frozen=True)
class BudgetConfig:
    """Caps on total API calls, tokens, and estimated USD spend per run."""

    max_calls: int = 1000
    max_tokens: int | None = 5_000_000
    max_cost_usd: float | None = None
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0

    def __post_init__(self) -> None:
        if self.max_calls < 1:
            raise ValueError("max_calls must be >= 1")
        if self.max_tokens is not None and self.max_tokens < 1:
            raise ValueError("max_tokens must be >= 1")
        if self.max_cost_usd is not None and self.max_cost_usd <= 0:
            raise ValueError("max_cost_usd must be > 0")


class BudgetTracker:
    """Thread-safe tracker enforcing call, token, and cost limits before every request."""

    def __init__(self, config: BudgetConfig | None = None) -> None:
        self.config = config or BudgetConfig()
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.cost_usd = 0.0

    def reserve_call(self) -> None:
        """Reserve one API call slot or raise BudgetExceededError if any cap is reached."""
        with self._lock:
            if self.calls >= self.config.max_calls:
                raise BudgetExceededError(
                    f"Budget cap reached: {self.calls} calls (max_calls={self.config.max_calls})"
                )
            if self.config.max_tokens is not None and self.total_tokens >= self.config.max_tokens:
                raise BudgetExceededError(
                    f"Budget cap reached: {self.total_tokens} tokens "
                    f"(max_tokens={self.config.max_tokens})"
                )
            if self.config.max_cost_usd is not None and self.cost_usd >= self.config.max_cost_usd:
                raise BudgetExceededError(
                    f"Budget cap reached: ${self.cost_usd:.4f} "
                    f"(max_cost_usd=${self.config.max_cost_usd:.4f})"
                )
            self.calls += 1

    def record_usage(self, prompt_tokens: int, completion_tokens: int, total_tokens: int) -> None:
        """Record token and estimated cost usage from a completed API response."""
        with self._lock:
            self.prompt_tokens += max(0, prompt_tokens)
            self.completion_tokens += max(0, completion_tokens)
            effective_total = (
                total_tokens if total_tokens > 0 else prompt_tokens + completion_tokens
            )
            self.total_tokens += max(0, effective_total)
            added_cost = (
                max(0, prompt_tokens) * self.config.input_cost_per_1m
                + max(0, completion_tokens) * self.config.output_cost_per_1m
            ) / 1_000_000.0
            self.cost_usd += added_cost

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of budget consumption and limits."""
        with self._lock:
            return {
                "calls": self.calls,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens,
                "cost_usd": round(self.cost_usd, 6),
                "max_calls": self.config.max_calls,
                "max_tokens": self.config.max_tokens,
                "max_cost_usd": self.config.max_cost_usd,
            }


@dataclass(frozen=True)
class RetryConfig:
    """Bounded exponential backoff settings for transient API failures."""

    max_retries: int = 5
    base_delay_s: float = 2.0
    max_delay_s: float = 60.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.base_delay_s < 0 or self.max_delay_s < 0:
            raise ValueError("retry delays must be >= 0")


def is_retryable_error(exc: Exception) -> bool:
    """Return True only for transient network, timeout, rate-limit, or 5xx errors."""
    if isinstance(exc, BudgetExceededError):
        return False
    if isinstance(
        exc,
        (
            openai.RateLimitError,
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.InternalServerError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def retry_after_seconds(exc: Exception) -> float | None:
    """Extract Retry-After / retry-after-ms delay in seconds from an APIStatusError."""
    if not isinstance(exc, openai.APIStatusError):
        return None
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    ms_raw = headers.get("retry-after-ms")
    if ms_raw is not None:
        try:
            ms = float(ms_raw)
            if ms > 0:
                return ms / 1000.0
        except ValueError:
            pass
    ra_raw = headers.get("retry-after")
    if ra_raw is not None:
        try:
            secs = float(ra_raw)
            if secs > 0:
                return secs
        except ValueError:
            pass
    return None


@dataclass
class RunnerConfig:
    """Execution settings for a single evaluation run."""

    concurrency: int = 4
    timeout_s: float = 60.0
    retry: RetryConfig = field(default_factory=RetryConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")


def call_with_retry(
    fn: Callable[[], ChatResponse],
    *,
    budget: BudgetTracker,
    retry: RetryConfig,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ChatResponse:
    """Call an LLM endpoint with budget enforcement and bounded retries."""
    for attempt in range(retry.max_retries + 1):
        budget.reserve_call()
        try:
            response = fn()
        except Exception as exc:
            if not is_retryable_error(exc) or attempt == retry.max_retries:
                raise
            exp_delay = retry.base_delay_s * (2**attempt)
            header_delay = retry_after_seconds(exc)
            raw_delay = max(exp_delay, header_delay) if header_delay is not None else exp_delay
            delay = min(retry.max_delay_s, raw_delay)
            if delay > 0:
                sleep_fn(delay)
            continue
        budget.record_usage(
            response.prompt_tokens, response.completion_tokens, response.total_tokens
        )
        return response
    raise AssertionError("unreachable")  # pragma: no cover


def run_concurrent[T, R](
    items: Sequence[T],
    worker: Callable[[T], R],
    *,
    concurrency: int = 4,
    task_timeout_s: float | None = None,
) -> list[R]:
    """Process items with bounded concurrency, preserving input order.

    Aborts early on the first exception (e.g. BudgetExceededError) and cancels
    pending unstarted futures so partial cache writes are preserved cleanly.
    """
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    if not items:
        return []
    if concurrency == 1:
        return [worker(item) for item in items]

    max_workers = min(concurrency, len(items))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures: list[Future[R]] = [pool.submit(worker, item) for item in items]
        done, not_done = wait(futures, timeout=task_timeout_s, return_when=FIRST_EXCEPTION)
        if not_done and all(f.exception() is None for f in done):
            for f in not_done:
                f.cancel()
            raise TimeoutError(
                f"Evaluation timed out after {task_timeout_s}s with {len(not_done)} tasks pending"
            )
        for f in done:
            exc = f.exception()
            if exc is not None:
                for pending in not_done:
                    pending.cancel()
                raise exc
        return [f.result() for f in futures]
