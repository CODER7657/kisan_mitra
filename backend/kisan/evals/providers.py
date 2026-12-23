"""OpenAI-compatible provider configuration, URL validation, and chat client abstraction.

Each provider is configured independently via environment variables:

    EVAL_<NAME>_BASE_URL
    EVAL_<NAME>_API_KEY
    EVAL_<NAME>_MODEL

The model under test and the judge are resolved separately so any model on any
OpenAI-compatible endpoint can be evaluated by any judge on any other endpoint.
"""

from __future__ import annotations

import ipaddress
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from openai import OpenAI

_PROVIDER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ENV_BASE_URL_RE = re.compile(r"^EVAL_([A-Z0-9_]+)_BASE_URL$")


class ProviderError(ValueError):
    """Raised when an eval provider configuration is missing or unsafe."""


def is_loopback_host(host: str) -> bool:
    """Return True when host is localhost or a loopback IP address."""
    cleaned = host.strip().rstrip(".").lower()
    if cleaned == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def validate_base_url(url: str, env_name: str = "base_url") -> str:
    """Validate an OpenAI-compatible base URL.

    Requires HTTPS unless the host is loopback (localhost, 127.0.0.0/8, ::1),
    and rejects embedded credentials, query strings, or fragments.
    """
    raw = url.strip()
    if not raw:
        raise ProviderError(f"{env_name}: base URL must not be empty")
    parts = urlsplit(raw)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ProviderError(f"{env_name}: credentials are not allowed in base URL")
    scheme = parts.scheme.lower()
    host = parts.hostname
    if scheme not in ("https", "http") or not host:
        raise ProviderError(f"{env_name}: base URL must be an https (or loopback http) URL")
    if parts.query or parts.fragment:
        raise ProviderError(f"{env_name}: base URL must not contain query parameters or fragments")
    if scheme == "http" and not is_loopback_host(host):
        raise ProviderError(f"{env_name}: plain http is only allowed for loopback hosts; use https")
    return raw.rstrip("/")


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for one OpenAI-compatible model endpoint."""

    name: str
    base_url: str
    api_key: str = field(repr=False)
    default_model: str | None = None

    @property
    def is_loopback(self) -> bool:
        host = urlsplit(self.base_url).hostname or ""
        return is_loopback_host(host)


@dataclass(frozen=True)
class TargetSpec:
    """A concrete (provider, model) pair to call during evaluation."""

    provider: ProviderConfig
    model: str

    @property
    def id(self) -> str:
        return f"{self.provider.name}:{self.model}"


def parse_target_spec(spec: str) -> tuple[str, str | None]:
    """Parse '<provider>' or '<provider>:<model>' (allowing colons inside model names)."""
    raw = spec.strip()
    if not raw:
        raise ProviderError("Target specification must not be empty")
    provider_part, sep, model_part = raw.partition(":")
    provider_name = provider_part.strip().lower()
    if not _PROVIDER_NAME_RE.match(provider_name):
        raise ProviderError(f"Invalid provider name {provider_part!r}")
    if sep:
        model = model_part.strip()
        if not model:
            raise ProviderError(f"Target {spec!r} has an empty model name after ':'")
        return provider_name, model
    return provider_name, None


def _env_prefix(name: str) -> str:
    clean = name.strip().lower()
    if not _PROVIDER_NAME_RE.match(clean):
        raise ProviderError(f"Invalid provider name {name!r}")
    return f"EVAL_{clean.upper().replace('-', '_')}"


def load_provider(
    name: str,
    env: Mapping[str, str] | None = None,
    *,
    require_model: bool = False,
) -> ProviderConfig:
    """Load and validate EVAL_<NAME>_{BASE_URL,API_KEY,MODEL} from env."""
    source = os.environ if env is None else env
    clean = name.strip().lower()
    prefix = _env_prefix(clean)

    base_url_var = f"{prefix}_BASE_URL"
    api_key_var = f"{prefix}_API_KEY"
    model_var = f"{prefix}_MODEL"

    base_url = validate_base_url(source.get(base_url_var, ""), base_url_var)
    host = urlsplit(base_url).hostname or ""
    api_key = source.get(api_key_var, "").strip()
    if not api_key:
        if is_loopback_host(host):
            # Local OpenAI-compatible servers (Ollama, vLLM) often do not require a secret.
            api_key = "local"
        else:
            raise ProviderError(f"{api_key_var} is required for non-loopback provider {clean!r}")

    default_model = source.get(model_var, "").strip() or None
    if require_model and default_model is None:
        raise ProviderError(f"{model_var} is required when no model is specified on the target")

    return ProviderConfig(
        name=clean,
        base_url=base_url,
        api_key=api_key,
        default_model=default_model,
    )


def resolve_target(spec: str, env: Mapping[str, str] | None = None) -> TargetSpec:
    """Resolve a target spec ('provider' or 'provider:model') against environment variables."""
    provider_name, explicit_model = parse_target_spec(spec)
    provider = load_provider(provider_name, env=env, require_model=(explicit_model is None))
    model = explicit_model if explicit_model is not None else provider.default_model
    if model is None:  # pragma: no cover - guarded by require_model=True above
        raise ProviderError(f"No model configured for provider {provider_name!r}")
    return TargetSpec(provider=provider, model=model)


@dataclass(frozen=True)
class ProviderSummary:
    """Non-secret provider metadata for listing/display (never holds an API key)."""

    name: str
    base_url: str
    default_model: str | None
    loopback: bool


def discover_providers(
    env: Mapping[str, str] | None = None,
) -> dict[str, ProviderConfig | str]:
    """Discover all EVAL_<NAME>_BASE_URL entries and return configs or error strings."""
    source = os.environ if env is None else env
    found: dict[str, ProviderConfig | str] = {}
    for key in sorted(source):
        match = _ENV_BASE_URL_RE.match(key)
        if not match:
            continue
        name = match.group(1).lower()
        try:
            found[name] = load_provider(name, env=source, require_model=False)
        except ProviderError as exc:
            found[name] = str(exc)
    return found


def discover_provider_summaries(
    env: Mapping[str, str] | None = None,
) -> dict[str, ProviderSummary | str]:
    """Discover configured EVAL_<NAME>_* providers without propagating API key values."""
    source = os.environ if env is None else env
    found: dict[str, ProviderSummary | str] = {}
    for var_name in sorted(source):
        match = _ENV_BASE_URL_RE.match(var_name)
        if not match:
            continue
        provider_id = match.group(1).lower()
        prefix = f"EVAL_{provider_id.upper()}"
        url_env = f"{prefix}_BASE_URL"
        required_env = f"{prefix}_API_KEY"
        model_env = f"{prefix}_MODEL"
        try:
            base_url = validate_base_url(source.get(url_env, ""), url_env)
            host = urlsplit(base_url).hostname or ""
            loopback = is_loopback_host(host)
            configured = bool(source.get(required_env, "").strip())
            if not loopback and not configured:
                raise ProviderError(
                    f"{required_env} is required for non-loopback provider {provider_id!r}"
                )
            default_model = source.get(model_env, "").strip() or None
            found[provider_id] = ProviderSummary(
                name=provider_id,
                base_url=base_url,
                default_model=default_model,
                loopback=loopback,
            )
        except ProviderError as exc:
            found[provider_id] = str(exc)
    return found


@dataclass(frozen=True)
class ChatResponse:
    """Normalized response from a chat completion call."""

    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0


class ChatClient(Protocol):
    """Minimal chat-completion client interface used by the eval runner and judge."""

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        timeout: float,
        response_format: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """Send one chat completion request without SDK-level retries."""


class OpenAIChatClient:
    """OpenAI-SDK-backed client with max_retries=0 so the eval runner owns retry/budget."""

    def __init__(self, provider: ProviderConfig, timeout: float = 60.0) -> None:
        from openai import OpenAI

        self._provider = provider
        self._timeout = timeout
        self._client: OpenAI = OpenAI(
            api_key=provider.api_key,
            base_url=provider.base_url,
            timeout=timeout,
            max_retries=0,
        )

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        timeout: float,
        response_format: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ChatResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "timeout": timeout,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if extra_body is not None:
            kwargs["extra_body"] = extra_body

        started = time.perf_counter()
        reply = self._client.chat.completions.create(**kwargs)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        content = (reply.choices[0].message.content or "") if reply.choices else ""
        usage = getattr(reply, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens))
        return ChatResponse(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
        )


ClientFactory = Callable[[ProviderConfig, float], ChatClient]


def default_client_factory(provider: ProviderConfig, timeout: float) -> ChatClient:
    """Create an OpenAIChatClient for the given provider and timeout."""
    return OpenAIChatClient(provider, timeout=timeout)
