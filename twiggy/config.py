from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+asyncpg://localhost/twiggy_dev"
    TEST_DATABASE_URL: str = "postgresql+asyncpg://localhost/twiggy_test"
    APP_URL: str = "http://127.0.0.1:8000"
    INTERNAL_TOKEN_SECRET: str | None = None
    TRUSTED_PROXY_HOPS: int = 0
    ORDER_SIM_SECONDS_PER_MINUTE: float = 3
    COOKIE_SECURE: bool = False
    GENIE_MODEL: str = "anthropic:claude-sonnet-5-5"
    GENIE_INTENT_MODEL: str = "anthropic:claude-haiku-5-5"
    ALLOW_MOCK_MODELS: bool = False
    EVAL_JUDGE_MODEL: str = "anthropic:claude-haiku-5-5"


@lru_cache
def get_settings() -> Settings:
    return Settings()
