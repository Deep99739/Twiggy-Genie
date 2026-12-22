import ssl
from functools import lru_cache
from typing import Any

from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from twiggy.config import get_settings


def make_engine(url: str, **kwargs: Any) -> AsyncEngine:
    """An engine for `url`. Bound parameters are user text, so errors never show them.

    `ssl=verify-full` checks the server against this machine's trusted certificates; asyncpg
    alone would look for a certificate file in the home directory.
    """
    kwargs.setdefault("pool_pre_ping", True)
    target = make_url(url)
    if target.query.get("ssl") == "verify-full":
        target = target.difference_update_query(["ssl"])
        kwargs["connect_args"] = {
            **kwargs.get("connect_args", {}),
            "ssl": ssl.create_default_context(),
        }
    return create_async_engine(target, hide_parameters=True, **kwargs)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@lru_cache
def get_engine() -> AsyncEngine:
    return make_engine(get_settings().DATABASE_URL)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return make_sessionmaker(get_engine())
