import os
import subprocess
import sys

import pytest

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://balagan:testpassword@127.0.0.1:15432/balagan",
)


@pytest.fixture(scope="session", autouse=True)
def _migrate_test_db() -> None:
    """Запустить alembic upgrade head перед тестами и downgrade base после."""
    env = {**os.environ, "DATABASE_URL": TEST_DATABASE_URL}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.fail(f"alembic upgrade failed:\n{result.stderr}")
    yield
    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "base"],
        env=env,
        capture_output=True,
    )
