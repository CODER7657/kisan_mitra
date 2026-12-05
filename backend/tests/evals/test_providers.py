"""Tests for OpenAI-compatible provider config, URL security rules, and target/judge resolution."""

import pytest

from kisan.evals import providers


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://api.groq.com/openai/v1/", "https://api.groq.com/openai/v1"),
        ("https://api.openai.com/v1", "https://api.openai.com/v1"),
        ("http://localhost:11434/v1/", "http://localhost:11434/v1"),
        ("http://127.0.0.1:8000/v1", "http://127.0.0.1:8000/v1"),
        ("http://[::1]:8080/v1", "http://[::1]:8080/v1"),
    ],
)
def test_valid_base_urls_are_accepted(url, expected):
    assert providers.validate_base_url(url) == expected


@pytest.mark.parametrize(
    "bad_url, reason",
    [
        ("", "empty"),
        ("   ", "empty"),
        ("http://api.groq.com/openai/v1", "loopback"),
        ("http://10.0.0.5:8000/v1", "loopback"),
        ("http://0.0.0.0:8000/v1", "loopback"),
        ("ftp://api.example.com/v1", "https"),
        ("https://user:pass@api.example.com/v1", "credentials"),
        ("https://token@localhost:8000/v1", "credentials"),
        ("https://api.example.com/v1?api_key=abc", "query"),
        ("https://api.example.com/v1#frag", "fragment"),
        ("https:///v1", "https"),
    ],
)
def test_unsafe_or_malformed_urls_are_rejected(bad_url, reason):
    with pytest.raises(providers.ProviderError, match=reason):
        providers.validate_base_url(bad_url)


def test_error_never_leaks_credentials_in_url():
    secret = "super-secret-password-999"
    with pytest.raises(providers.ProviderError) as exc:
        providers.validate_base_url(f"https://user:{secret}@api.example.com/v1", "EVAL_X_BASE_URL")
    assert secret not in str(exc.value)


def test_target_and_judge_resolve_separately_from_env():
    env = {
        "EVAL_TARGET_A_BASE_URL": "https://api.groq.com/openai/v1",
        "EVAL_TARGET_A_API_KEY": "target-secret-key",
        "EVAL_TARGET_A_MODEL": "qwen/qwen3.8-27b",
        "EVAL_JUDGE_BASE_URL": "http://127.0.0.1:11434/v1",
        "EVAL_JUDGE_MODEL": "llama3.1:8b",
    }
    target = providers.resolve_target("target_a", env=env)
    judge = providers.resolve_target("judge", env=env)
    assert target.provider.name == "target_a"
    assert target.model == "qwen/qwen3.8-27b"
    assert judge.provider.name == "judge"
    assert judge.model == "llama3.1:8b"
    assert judge.provider.is_loopback
    assert judge.provider.api_key == "local"
    # API key must never leak in repr
    assert "target-secret-key" not in repr(target.provider)


def test_colon_inside_model_name_is_preserved():
    env = {
        "EVAL_OLLAMA_BASE_URL": "http://localhost:11434/v1",
    }
    target = providers.resolve_target("ollama:qwen2.5:14b-instruct", env=env)
    assert target.provider.name == "ollama"
    assert target.model == "qwen2.5:14b-instruct"


def test_non_loopback_provider_requires_api_key():
    env = {
        "EVAL_REMOTE_BASE_URL": "https://api.example.com/v1",
        "EVAL_REMOTE_MODEL": "m1",
    }
    with pytest.raises(providers.ProviderError, match="EVAL_REMOTE_API_KEY"):
        providers.load_provider("remote", env=env)


def test_require_model_fails_when_missing():
    env = {
        "EVAL_REMOTE_BASE_URL": "https://api.example.com/v1",
        "EVAL_REMOTE_API_KEY": "k",
    }
    with pytest.raises(providers.ProviderError, match="EVAL_REMOTE_MODEL"):
        providers.resolve_target("remote", env=env)


@pytest.mark.parametrize("bad", ["", "bad name", "groq:", ":model"])
def test_invalid_target_specs_are_rejected(bad):
    with pytest.raises(providers.ProviderError):
        providers.parse_target_spec(bad)


def test_discover_providers_reports_valid_and_invalid():
    env = {
        "EVAL_GOOD_BASE_URL": "https://api.example.com/v1",
        "EVAL_GOOD_API_KEY": "k",
        "EVAL_GOOD_MODEL": "m1",
        "EVAL_BAD_BASE_URL": "http://remote.example.com/v1",
    }
    found = providers.discover_providers(env=env)
    assert isinstance(found["good"], providers.ProviderConfig)
    assert isinstance(found["bad"], str)


def test_openai_chat_client_uses_zero_sdk_retries_and_extracts_usage(monkeypatch):
    captured = {}

    class FakeSDK:
        def __init__(self, **kwargs):
            captured["init"] = kwargs

            def create(**ckw):
                captured["create"] = ckw
                return type(
                    "R",
                    (),
                    {
                        "choices": [
                            type("C", (), {"message": type("M", (), {"content": "hi"})()})()
                        ],
                        "usage": type(
                            "U",
                            (),
                            {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                        )(),
                    },
                )()

            self.chat = type(
                "Ch", (), {"completions": type("Co", (), {"create": staticmethod(create)})()}
            )()

    monkeypatch.setattr("openai.OpenAI", FakeSDK)
    cfg = providers.ProviderConfig(
        name="custom", base_url="https://api.example.com/v1", api_key="k"
    )
    client = providers.default_client_factory(cfg, 12.0)
    resp = client.complete(
        model="m1",
        messages=[{"role": "user", "content": "q"}],
        temperature=0.0,
        timeout=12.0,
        response_format={"type": "json_object"},
        extra_body={"x": 1},
    )
    assert captured["init"]["max_retries"] == 0
    assert captured["init"]["timeout"] == 12.0
    assert resp.content == "hi"
    assert (resp.prompt_tokens, resp.completion_tokens, resp.total_tokens) == (11, 7, 18)


def test_load_provider_rejects_bad_provider_name():
    with pytest.raises(providers.ProviderError, match="Invalid provider name"):
        providers.load_provider("bad name!", env={})


def test_discover_provider_summaries_omits_keys_and_validates():
    env = {
        "EVAL_SAFE_BASE_URL": "https://api.example.com/v1",
        "EVAL_SAFE_API_KEY": "sk-LEAKCHECK-secret",
        "EVAL_SAFE_MODEL": "m1",
        "EVAL_NOKEY_BASE_URL": "https://api.example.com/v1",
    }
    summaries = providers.discover_provider_summaries(env=env)
    safe = summaries["safe"]
    assert isinstance(safe, providers.ProviderSummary)
    assert safe.base_url == "https://api.example.com/v1"
    assert not hasattr(safe, "api_key")
    assert "sk-LEAKCHECK-secret" not in repr(safe)
    assert isinstance(summaries["nokey"], str)
