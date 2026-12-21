"""Settings: the production profile refuses to start without its safety settings."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError

from twiggy.api.app import create_app
from twiggy.config import MIN_INTERNAL_SECRET_CHARS, Settings, get_settings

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
