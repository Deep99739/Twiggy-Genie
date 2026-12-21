"""Settings: the production profile refuses to start without its safety settings."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from twiggy.api.app import create_app
from twiggy.config import MIN_INTERNAL_SECRET_CHARS, Settings, get_settings, model_spec_list
from twiggy.genie.models import parse_spec

SECRET = "s" * MIN_INTERNAL_SECRET_CHARS
PRODUCTION: dict[str, Any] = {
    "ENV": "production",
    "INTERNAL_TOKEN_SECRET": SECRET,
    "COOKIE_SECURE": True,
    "TRUSTED_PROXY_HOPS": 1,
    "ALLOW_MOCK_MODELS": False,
}


def _settings(**values: Any) -> Settings:
    # No .env: only what the test passes (init values win over the environment).
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def test_dev_is_the_default_and_needs_nothing():
    settings = _settings(INTERNAL_TOKEN_SECRET=None, COOKIE_SECURE=False, TRUSTED_PROXY_HOPS=0)
    assert settings.ENV in ("dev", "test", "production")
    assert _settings(ENV="dev", INTERNAL_TOKEN_SECRET=None).ENV == "dev"
    assert _settings(ENV="test", ALLOW_MOCK_MODELS=True).ENV == "test"


def test_production_with_every_setting_starts():
    assert _settings(**PRODUCTION).ENV == "production"


@pytest.mark.parametrize(
    ("override", "setting"),
    [
        ({"INTERNAL_TOKEN_SECRET": None}, "INTERNAL_TOKEN_SECRET"),
        ({"INTERNAL_TOKEN_SECRET": ""}, "INTERNAL_TOKEN_SECRET"),
        ({"INTERNAL_TOKEN_SECRET": "x" * (MIN_INTERNAL_SECRET_CHARS - 1)}, "INTERNAL_TOKEN_SECRET"),
        ({"COOKIE_SECURE": False}, "COOKIE_SECURE"),
        ({"TRUSTED_PROXY_HOPS": 0}, "TRUSTED_PROXY_HOPS"),
        ({"ALLOW_MOCK_MODELS": True}, "ALLOW_MOCK_MODELS"),
    ],
)
def test_production_refuses_each_unsafe_setting(override: dict[str, Any], setting: str):
    with pytest.raises(ValidationError) as e:
        _settings(**{**PRODUCTION, **override})
    text = str(e.value)
    assert setting in text and "production" in text
    # The message names the setting, never a value.
    for value in override.values():
        if isinstance(value, str) and value:
            assert value not in text
    assert SECRET not in text


def test_every_problem_is_named_at_once():
    with pytest.raises(ValidationError) as e:
        _settings(ENV="production", INTERNAL_TOKEN_SECRET="short-secret-value")
    text = str(e.value)
    for setting in ("INTERNAL_TOKEN_SECRET", "COOKIE_SECURE", "TRUSTED_PROXY_HOPS"):
        assert setting in text
    assert "short-secret-value" not in text


MODEL_SETTINGS = (
    "GENIE_MODEL",
    "GENIE_FALLBACK_MODEL",
    "GENIE_INTENT_MODEL",
    "GENIE_INTENT_FALLBACK_MODEL",
)


@pytest.mark.parametrize("setting", MODEL_SETTINGS)
@pytest.mark.parametrize(
    "spec", ["anthropic:claude", "openai:gpt-5", "gemini-3-flash-preview", "groq:", "GOOGLE:x"]
)
def test_production_refuses_a_model_spec_that_does_not_parse(setting: str, spec: str):
    with pytest.raises(ValidationError) as e:
        _settings(**{**PRODUCTION, setting: spec})
    text = str(e.value)
    assert setting in text and "production" in text and "groq or google" in text


def test_production_starts_with_the_default_models_and_with_no_fallbacks():
    settings = _settings(**PRODUCTION)
    assert parse_spec(settings.GENIE_MODEL)[0] == "google"
    assert settings.GENIE_FALLBACK_MODEL is not None
    bare = _settings(**PRODUCTION, GENIE_FALLBACK_MODEL=None, GENIE_INTENT_FALLBACK_MODEL=None)
    assert bare.GENIE_FALLBACK_MODEL is None and bare.GENIE_INTENT_FALLBACK_MODEL is None


@pytest.mark.parametrize("setting", ["GENIE_FALLBACK_MODEL", "GENIE_INTENT_FALLBACK_MODEL"])
@pytest.mark.parametrize(
    "specs",
    [
        "google:gemini-3.1-flash-lite,anthropic:claude",
        "groq:openai/gpt-oss-120b, groq:",
        "google:gemini-3.1-flash-lite,gemini-3-flash-preview",
    ],
)
def test_production_refuses_a_fallback_list_with_a_bad_entry(setting: str, specs: str):
    with pytest.raises(ValidationError) as e:
        _settings(**{**PRODUCTION, setting: specs})
    text = str(e.value)
    assert setting in text and "comma-separated" in text and "groq or google" in text


def test_production_refuses_a_list_as_a_primary_model():
    with pytest.raises(ValidationError) as e:
        _settings(
            **PRODUCTION, GENIE_MODEL="google:gemini-3-flash-preview,groq:openai/gpt-oss-120b"
        )
    assert "GENIE_MODEL" in str(e.value)


def test_a_fallback_setting_reads_as_a_list_in_order():
    settings = _settings(
        **PRODUCTION,
        GENIE_FALLBACK_MODEL=" google:gemini-3.1-flash-lite , groq:openai/gpt-oss-120b,",
        GENIE_INTENT_FALLBACK_MODEL="groq:openai/gpt-oss-20b",
    )
    assert model_spec_list(settings.GENIE_FALLBACK_MODEL) == [
        "google:gemini-3.1-flash-lite",
        "groq:openai/gpt-oss-120b",
    ]
    assert model_spec_list(settings.GENIE_INTENT_FALLBACK_MODEL) == ["groq:openai/gpt-oss-20b"]
    assert model_spec_list(None) == [] and model_spec_list(" , ") == []


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_fallback_means_no_fallback(blank: str):
    settings = _settings(GENIE_FALLBACK_MODEL=blank, GENIE_INTENT_FALLBACK_MODEL=blank)
    assert settings.GENIE_FALLBACK_MODEL is None
    assert settings.GENIE_INTENT_FALLBACK_MODEL is None


def test_unknown_env_is_refused():
    with pytest.raises(ValidationError):
        _settings(ENV="staging")


@pytest.fixture
def production_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_create_app_fails_fast_when_misconfigured(production_env: None):
    with pytest.raises(ValidationError) as e:
        create_app()
    assert "INTERNAL_TOKEN_SECRET" in str(e.value)


ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


def test_env_example_documents_every_setting():
    text = ENV_EXAMPLE.read_text()
    assigned = set(re.findall(r"^(?:# )?([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))
    assert set(Settings.model_fields) <= assigned


def test_env_example_has_no_anthropic_settings_and_parses_as_groq_or_google():
    text = ENV_EXAMPLE.read_text()
    assert "anthropic" not in text.lower()
    values = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", text, flags=re.MULTILINE))
    for name in (*MODEL_SETTINGS, "EVAL_JUDGE_MODEL"):
        for spec in model_spec_list(values[name]):
            assert parse_spec(spec)[0] in ("groq", "google")
    assert values["EVAL_JUDGE_MODEL"] == Settings.model_fields["EVAL_JUDGE_MODEL"].default
    # The example shows the defaults: Gemini first, Groq behind it.
    for name in MODEL_SETTINGS:
        assert values[name] == Settings.model_fields[name].default, name
    # The placeholder secret must not pass production's length check if copied as is.
    assert len(values["INTERNAL_TOKEN_SECRET"]) < MIN_INTERNAL_SECRET_CHARS
