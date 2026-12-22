from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_INTERNAL_SECRET_CHARS = 32
MODEL_PROVIDERS = ("groq", "google")
MODEL_SETTINGS = (
    "GENIE_MODEL",
    "GENIE_FALLBACK_MODEL",
    "GENIE_INTENT_MODEL",
    "GENIE_INTENT_FALLBACK_MODEL",
)
FALLBACK_SETTINGS = ("GENIE_FALLBACK_MODEL", "GENIE_INTENT_FALLBACK_MODEL")
# The models a turn cannot run without: production needs keys for each one's provider.
PRIMARY_MODEL_SETTINGS = ("GENIE_MODEL", "GENIE_INTENT_MODEL")
PROVIDER_KEY_SETTINGS = {"groq": "GROQ_API_KEYS", "google": "GEMINI_API_KEYS"}
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def model_spec_is_valid(spec: str) -> bool:
    """Whether `spec` reads `provider:model`, provider groq or google, model not blank."""
    provider, sep, name = spec.partition(":")
    return bool(sep) and provider in MODEL_PROVIDERS and bool(name.strip())


def model_spec_list(raw: str | None) -> list[str]:
    """A fallback setting's specs, in order: `a:x, b:y` -> ["a:x", "b:y"]. Blank: []."""
    return [spec.strip() for spec in (raw or "").split(",") if spec.strip()]


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must never print a value (secrets, the
    # database password); it names the setting instead.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    ENV: Literal["dev", "test", "production"] = "dev"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    DATABASE_URL: str = "postgresql+asyncpg://localhost/twiggy_dev"
    TEST_DATABASE_URL: str = "postgresql+asyncpg://localhost/twiggy_test"
    # The public base URL: the OAuth issuer, the MCP resource and group links. Production
    # requires https on a public host.
    APP_URL: str = "http://127.0.0.1:8000"
    # The port this server listens on (hosts such as Render set PORT).
    PORT: int = 8000
    # Where Genie reaches this server's own /mcp: a loopback address, never the public URL.
    # Blank: http://127.0.0.1:{PORT}.
    INTERNAL_MCP_URL: str | None = None
    INTERNAL_TOKEN_SECRET: str | None = None
    TRUSTED_PROXY_HOPS: int = 0
    ORDER_SIM_SECONDS_PER_MINUTE: float = 3
    COOKIE_SECURE: bool = False
    # The built web app (`npm run build` in web/). Unset: the repo's web/dist. A missing
    # directory is fine: the API and /mcp run without the web app.
    WEB_DIST_DIR: str | None = None
    # Suggestions look up the current weather at Open-Meteo (no key). false: no lookup,
    # suggestions go by the time of day alone.
    WEATHER_ENABLED: bool = True
    MCP_RATE_PER_MINUTE: int = Field(
        default=600, ge=1
    )  # requests per user (all tokens), per process
    # `provider:model`, provider `groq` or `google` (see twiggy.genie.models). Each model has
    # optional fallbacks, a comma-separated list of specs tried in order when the one before
    # fails with a provider error (rate limits on every key, 5xx, 401/403/404, 408, 413,
    # timeouts, connection errors). Blank: no fallback.
    # Groq's free tier allows 8,000 tokens per minute per model, under one Genie request
    # (about 9.3k), so Genie falls back to another Gemini model first and keeps Groq last.
    GENIE_MODEL: str = "google:gemini-3-flash-preview"
    GENIE_FALLBACK_MODEL: str | None = "google:gemini-3.1-flash-lite,groq:openai/gpt-oss-120b"
    GENIE_INTENT_MODEL: str = "google:gemini-3.1-flash-lite"
    GENIE_INTENT_FALLBACK_MODEL: str | None = "groq:openai/gpt-oss-20b"
    ALLOW_MOCK_MODELS: bool = False
    # Gemini, not Groq: a judge prompt carries a whole transcript, above Groq's 8,000 TPM.
    EVAL_JUDGE_MODEL: str = "google:gemini-3-flash-preview"
    # Comma-separated key pools, one key per request in turn. SecretStr keeps them out of
    # reprs, logs and validation errors.
    GROQ_API_KEYS: SecretStr | None = None
    GEMINI_API_KEYS: SecretStr | None = None

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator(
        "GENIE_FALLBACK_MODEL", "GENIE_INTENT_FALLBACK_MODEL", "INTERNAL_MCP_URL", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _default_internal_mcp_url(self) -> Self:
        if self.INTERNAL_MCP_URL is None:
            self.INTERNAL_MCP_URL = f"http://127.0.0.1:{self.PORT}"
        return self

    def has_keys(self, provider: str) -> bool:
        """Whether the key pool setting for `provider` holds at least one key."""
        secret = getattr(self, PROVIDER_KEY_SETTINGS[provider])
        raw = secret.get_secret_value() if secret is not None else ""
        return any(key.strip() for key in raw.split(","))

    @model_validator(mode="after")
    def _refuse_unsafe_production(self) -> Self:
        """In production, refuse to start without the settings that keep it safe."""
        if self.ENV != "production":
            return self
        problems: list[str] = []
        if len(self.INTERNAL_TOKEN_SECRET or "") < MIN_INTERNAL_SECRET_CHARS:
            problems.append(
                f"INTERNAL_TOKEN_SECRET must be set, at least {MIN_INTERNAL_SECRET_CHARS} "
                "characters (Genie's internal tokens are signed with it)"
            )
        if not self.COOKIE_SECURE:
            problems.append("COOKIE_SECURE must be true (session cookies only over HTTPS)")
        if self.TRUSTED_PROXY_HOPS < 1:
            problems.append(
                "TRUSTED_PROXY_HOPS must be at least 1 (behind the host's proxy, otherwise "
                "every client shares the proxy's rate-limit bucket)"
            )
        if self.ALLOW_MOCK_MODELS:
            problems.append("ALLOW_MOCK_MODELS must be false (mock models are for tests)")
        for name in MODEL_SETTINGS:
            raw = getattr(self, name)
            if name in FALLBACK_SETTINGS:
                specs = model_spec_list(raw)
                shape = "a comma-separated list of provider:model"
            else:
                specs = [raw]
                shape = "provider:model"
            if any("," in spec or not model_spec_is_valid(spec) for spec in specs):
                problems.append(f"{name} must be {shape} with provider groq or google")
        if not self.EVAL_JUDGE_MODEL or not model_spec_is_valid(self.EVAL_JUDGE_MODEL):
            problems.append("EVAL_JUDGE_MODEL must be provider:model with provider groq or google")
        for name in PRIMARY_MODEL_SETTINGS:
            spec = getattr(self, name)
            if "," in spec or not model_spec_is_valid(spec):
                continue  # already named above
            provider = spec.partition(":")[0]
            if not self.has_keys(provider):
                problems.append(
                    f"{PROVIDER_KEY_SETTINGS[provider]} must hold at least one API key "
                    f"(the provider of {name})"
                )
        url = urlsplit(self.APP_URL)
        if url.scheme != "https" or not url.hostname or url.hostname in LOOPBACK_HOSTS:
            problems.append(
                "APP_URL must be the public https URL (the OAuth issuer and group links), "
                "not localhost"
            )
        if problems:
            raise ValueError("ENV=production refuses to start: " + "; ".join(problems) + ".")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
