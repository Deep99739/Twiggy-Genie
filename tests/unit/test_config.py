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
GEMINI_KEY = "AIza_fake_production_key"
GROQ_KEY = "gsk_fake_production_key"
PRODUCTION: dict[str, Any] = {
    "ENV": "production",
    "INTERNAL_TOKEN_SECRET": SECRET,
    "COOKIE_SECURE": True,
    "TRUSTED_PROXY_HOPS": 1,
    "ALLOW_MOCK_MODELS": False,
    "APP_URL": "https://twiggy.example.com",
    "GEMINI_API_KEYS": GEMINI_KEY,
    "GROQ_API_KEYS": GROQ_KEY,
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
        ({"APP_URL": "http://twiggy.example.com"}, "APP_URL"),
        ({"APP_URL": "https://localhost:8000"}, "APP_URL"),
        ({"APP_URL": "https://127.0.0.1"}, "APP_URL"),
        ({"APP_URL": "twiggy.example.com"}, "APP_URL"),
        ({"GEMINI_API_KEYS": None}, "GEMINI_API_KEYS"),
        ({"GEMINI_API_KEYS": " , "}, "GEMINI_API_KEYS"),
        ({"EVAL_JUDGE_MODEL": "anthropic:claude"}, "EVAL_JUDGE_MODEL"),
        ({"EVAL_JUDGE_MODEL": "google:"}, "EVAL_JUDGE_MODEL"),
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
    assert GEMINI_KEY not in text and GROQ_KEY not in text


@pytest.mark.parametrize(
    ("models", "missing"),
    [
        # Each primary model needs its provider's keys; fallbacks may go without.
        ({"GENIE_MODEL": "groq:openai/gpt-oss-120b"}, "GROQ_API_KEYS"),
        ({"GENIE_INTENT_MODEL": "groq:openai/gpt-oss-20b"}, "GROQ_API_KEYS"),
        ({"GENIE_MODEL": "google:gemini-3-flash-preview"}, "GEMINI_API_KEYS"),
    ],
)
def test_production_needs_keys_for_each_primary_models_provider(
    models: dict[str, str], missing: str
):
    with pytest.raises(ValidationError) as e:
        _settings(**{**PRODUCTION, **models, missing: ""})
    text = str(e.value)
    assert missing in text and "production" in text
    for value in models.values():
        assert value not in text


def test_production_runs_on_gemini_alone_when_groq_is_only_a_fallback():
    settings = _settings(**{**PRODUCTION, "GROQ_API_KEYS": None})
    assert settings.GROQ_API_KEYS is None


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


def test_the_internal_mcp_url_defaults_to_this_servers_own_port():
    assert _settings().INTERNAL_MCP_URL == "http://127.0.0.1:8000"
    assert _settings(PORT=10000).INTERNAL_MCP_URL == "http://127.0.0.1:10000"
    assert _settings(PORT=10000, INTERNAL_MCP_URL="").INTERNAL_MCP_URL == "http://127.0.0.1:10000"
    explicit = _settings(PORT=10000, INTERNAL_MCP_URL="http://10.0.0.5:9000")
    assert explicit.INTERNAL_MCP_URL == "http://10.0.0.5:9000"
    # Production's public APP_URL is never the loopback target.
    production = _settings(**PRODUCTION, PORT=10000)
    assert production.INTERNAL_MCP_URL == "http://127.0.0.1:10000"
    assert production.APP_URL == "https://twiggy.example.com"


def test_genie_loops_back_to_the_internal_url_not_the_public_one(
    monkeypatch: pytest.MonkeyPatch,
):
    from twiggy.genie.mcp_client import mcp_url

    monkeypatch.setenv("APP_URL", "https://twiggy.example.com")
    monkeypatch.setenv("INTERNAL_MCP_URL", "http://127.0.0.1:9123/")
    get_settings.cache_clear()
    try:
        assert mcp_url() == "http://127.0.0.1:9123/mcp"
    finally:
        get_settings.cache_clear()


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


NEON = "ep-cool-1.ap-southeast-1.aws.neon.tech/neondb"


@pytest.mark.parametrize(
    ("given", "used"),
    [
        # As Neon shows it: libpq's scheme and settings, which asyncpg does not take.
        (
            f"postgresql://app:p%40ss@{NEON}?sslmode=require&channel_binding=require",
            f"postgresql+asyncpg://app:p%40ss@{NEON}?ssl=verify-full",
        ),
        (f"postgres://app:pw@{NEON}", f"postgresql+asyncpg://app:pw@{NEON}?ssl=verify-full"),
        # Neon's pooler shares prepared statements between clients; the app has its own pool.
        (
            "postgresql://app:pw@ep-cool-1-pooler.ap-southeast-1.aws.neon.tech/neondb",
            f"postgresql+asyncpg://app:pw@{NEON}?ssl=verify-full",
        ),
        # Channel binding rules out somebody in between; so does checking the certificate.
        (
            "postgresql://app:pw@db.example.com/x?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://app:pw@db.example.com/x?ssl=verify-full",
        ),
        (
            "postgresql://app:pw@db.example.com/x?sslmode=require",
            "postgresql+asyncpg://app:pw@db.example.com/x?ssl=require",
        ),
        ("postgresql+asyncpg://localhost/twiggy_dev", "postgresql+asyncpg://localhost/twiggy_dev"),
        (
            "postgresql+asyncpg://postgres:postgres@localhost:5432/twiggy_test",
            "postgresql+asyncpg://postgres:postgres@localhost:5432/twiggy_test",
        ),
    ],
)
def test_a_database_url_works_as_its_host_gives_it(given: str, used: str):
    settings = Settings(_env_file=None, DATABASE_URL=given, TEST_DATABASE_URL=given)  # pyright: ignore[reportCallIssue]
    assert (used, used) == (settings.DATABASE_URL, settings.TEST_DATABASE_URL)


def test_a_bad_database_url_is_refused_without_showing_it():
    for bad in (
        "not a url s3cret",
        "mysql://app:s3cret@db.example.com/x",
        "postgresql://app:s3cret",
        "postgresql://app:p@x:s3cret@db.example.com/x",
    ):
        with pytest.raises(ValidationError) as refused:
            Settings(_env_file=None, DATABASE_URL=bad)  # pyright: ignore[reportCallIssue]
        assert "DATABASE_URL" in str(refused.value) and "s3cret" not in str(refused.value)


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


def test_env_example_leaves_key_pools_blank():
    values = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", ENV_EXAMPLE.read_text(), re.MULTILINE))
    assert values["GROQ_API_KEYS"] == "" and values["GEMINI_API_KEYS"] == ""
    # The proxy setting the container's entrypoint reads is documented, and never "*".
    assert values["FORWARDED_ALLOW_IPS"] == "127.0.0.1"
