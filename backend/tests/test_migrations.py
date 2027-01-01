"""Migration tests: upgrade past 0013/0014 and the guarded downgrade of 0013.

Runs alembic in a subprocess against a dedicated database in the same test
Postgres server, using the normal POSTGRES_* configuration.
"""

import os
import subprocess
import sys

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine




def _backend_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _alembic_env(params: dict) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "POSTGRES_DB": "splitwise_mig_test",
            "POSTGRES_USER": params["user"],
            "POSTGRES_PASSWORD": params["password"],
            "POSTGRES_HOST": params["host"],
            "POSTGRES_PORT": str(params["port"]),
            # settings.database_url prefers this when set; needed for socket dirs.
            "DATABASE_URL": _database_url(params, "splitwise_mig_test"),
        }
    )
    return env


def _database_url(params: dict, db_name: str) -> str:
    auth = f"{params['user']}:{params['password']}"
    if params["host"].startswith("/"):
        return f"postgresql+asyncpg://{auth}@/{db_name}?host={params['host']}"
    return f"postgresql+asyncpg://{auth}@{params['host']}:{params['port']}/{db_name}"


def _run_alembic(params: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_backend_dir(),
        env=_alembic_env(params),
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.usefixtures("db")
async def test_migration_upgrade_and_downgrade_guard():
    from db_helpers import db_url_params

    params = db_url_params()
    db_name = "splitwise_mig_test"

    def _pg_url(database: str) -> str:
        return _database_url(params, database)

    engine = create_async_engine(_pg_url("postgres"))
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        exists = await conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": db_name}
        )
        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    await engine.dispose()

    # Start from the previous head so we exercise the new migrations.
    to_0012 = _run_alembic(params, "upgrade", "0012_settlement_expense_link")
    assert to_0012.returncode == 0, to_0012.stderr + to_0012.stdout

    upgraded = _run_alembic(params, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr + upgraded.stdout

    # Seed an 'exact' split entry, then try the guarded downgrade of 0013.
    seed_engine = create_async_engine(_pg_url(db_name))
    async with seed_engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO users (id, display_name, hashed_password)
                VALUES (gen_random_uuid(), 'x', 'x')
                """
            )
        )
        user_id = await conn.scalar(text("SELECT id FROM users LIMIT 1"))
        group_id = await conn.scalar(
            text(
                """
                INSERT INTO groups (id, name, created_by)
                VALUES (gen_random_uuid(), 'g', :user_id)
                RETURNING id
                """
            ),
            {"user_id": user_id},
        )
        entry_id = await conn.scalar(
            text(
                """
                INSERT INTO manual_entries (id, group_id, created_by, description,
                                            total_amount, split_type)
                VALUES (gen_random_uuid(), :group_id, :user_id, 'x', 10, 'exact')
                RETURNING id
                """
            ),
            {"group_id": group_id, "user_id": user_id},
        )
    await seed_engine.dispose()
    assert entry_id is not None

    downgraded = _run_alembic(params, "downgrade", "0012_settlement_expense_link")
    assert downgraded.returncode != 0
    assert "exact" in (downgraded.stderr + downgraded.stdout)
