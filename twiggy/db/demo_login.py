"""Create the shared login published in the README, or put it back as it was.

uv run python -m twiggy.db.demo_login EMAIL PASSWORD
"""

import asyncio
import sys
from datetime import UTC, datetime

from twiggy.core.accounts import save_demo_login
from twiggy.db.session import get_engine, get_sessionmaker


async def main(email: str, password: str) -> None:
    try:
        async with get_sessionmaker()() as session:
            await save_demo_login(session, email=email, password=password, now=datetime.now(UTC))
            await session.commit()
    finally:
        await get_engine().dispose()
    print("demo login ready")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m twiggy.db.demo_login EMAIL PASSWORD")
    asyncio.run(main(sys.argv[1], sys.argv[2]))
