"""The test suite refuses to drop a database that is not clearly a local test database."""

import pytest

from tests.conftest import unsafe_test_database

LOCAL_TEST = "postgresql+asyncpg://localhost/twiggy_test"
LOCAL_DEV = "postgresql+asyncpg://localhost/twiggy_dev"
NEON = "postgresql+asyncpg://app:s3cret-pass@ep-cool-1.eu-central-1.aws.neon.tech/neondb"


@pytest.mark.parametrize(
    "test_url",
    [
        LOCAL_TEST,
        "postgresql+asyncpg://127.0.0.1:5432/twiggy_test",
        "postgresql+asyncpg://me:pw@[::1]/twiggy_test",
        "postgresql+asyncpg:///twiggy_test",  # unix socket
    ],
)
def test_a_local_test_database_may_be_dropped(test_url: str):
    assert unsafe_test_database(test_url, LOCAL_DEV) is None
    assert unsafe_test_database(test_url, NEON) is None


@pytest.mark.parametrize(
    "test_url",
    [
        LOCAL_DEV,
        "postgresql+asyncpg://127.0.0.1/twiggy_dev",  # same database, other spelling
        "postgresql+asyncpg://localhost:5432/twiggy_dev",
    ],
)
def test_the_app_database_is_never_dropped(test_url: str):
    reason = unsafe_test_database(test_url, LOCAL_DEV, allow_remote=True)
    assert reason is not None and "same database" in reason


def test_a_remote_database_needs_an_explicit_opt_in():
    reason = unsafe_test_database(NEON, LOCAL_DEV)
    assert reason is not None and "TWIGGY_ALLOW_REMOTE_TEST_DB=1" in reason
    assert "s3cret" not in reason and "neon.tech" not in reason
    assert unsafe_test_database(NEON, LOCAL_DEV, allow_remote=True) is None
    # Even with the opt-in, never the app's own database.
    assert unsafe_test_database(NEON, NEON, allow_remote=True) is not None
