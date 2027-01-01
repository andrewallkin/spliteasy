import os

os.environ.setdefault("APP_NAME", "SplitEasy API")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("POSTGRES_DB", "splitwise")
os.environ.setdefault("POSTGRES_USER", "splitwise")
os.environ.setdefault("POSTGRES_PASSWORD", "splitwise")
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PORT", "5432")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-test-secret-test-secret")
os.environ.setdefault("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "15")
os.environ.setdefault("JWT_REFRESH_TOKEN_EXPIRE_DAYS", "7")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("OPENROUTER_API_KEY", "test")
os.environ.setdefault("OPENROUTER_MODEL", "google/gemini-2.5-flash")

from collections.abc import AsyncGenerator
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.security import create_token
from app.db.base import Base
from app.db.session import get_db
from app.models.group import Group
from app.models.group_member import GroupMember
from app.models.user import User

TEST_DB_NAME = "splitwise_test"


def _test_database_url() -> str | None:
    """Connection URL for the dedicated endpoint-test database, or None.

    Precedence: TEST_DATABASE_URL (used in CI with a Postgres service container),
    then an embedded pgserver instance for local runs. Endpoint tests are skipped
    when neither is available.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    try:
        import pgserver
    except ImportError:
        return None
    server = pgserver.get_server(
        os.environ.setdefault("SPLITEASY_TEST_PGDATA", "/tmp/spliteasy-test-pgdata")
    )
    return server.get_uri().replace("postgresql://", "postgresql+asyncpg://", 1)


def _set_database_name(url: str, database: str) -> str:
    """Swap the database name in an asyncpg URL, preserving query/socket options."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, ""))


@pytest.fixture(scope="session")
def _db_url() -> str:
    url = _test_database_url()
    if url is None:
        pytest.skip(
            "Endpoint tests need a database: set TEST_DATABASE_URL or install pgserver",
        )
    return _set_database_name(url, TEST_DB_NAME)


@pytest_asyncio.fixture(scope="session")
async def _db_engine(_db_url: str) -> AsyncGenerator:
    admin_url = _set_database_name(_db_url, "postgres")
    admin_engine = create_async_engine(admin_url, pool_pre_ping=False)
    async with admin_engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        exists = await conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": TEST_DB_NAME}
        )
        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
    await admin_engine.dispose()

    engine = create_async_engine(_db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db(_db_engine) -> AsyncGenerator:
    """A clean database: all tables truncated before the test starts."""
    async with _db_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(text(f'TRUNCATE TABLE "{table.name}" CASCADE'))
    yield _db_engine


@pytest_asyncio.fixture
async def db_session(db):
    """A session bound to the test engine, for direct data seeding."""

    maker = async_sessionmaker(db, expire_on_commit=False)
    async with maker() as session:
        yield session


@pytest_asyncio.fixture
async def client(db) -> AsyncGenerator[AsyncClient, None]:
    """HTTP client bound to the app, with get_db overridden to the test engine."""
    from app.main import app

    maker = async_sessionmaker(db, expire_on_commit=False)

    async def override_get_db():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test/api") as async_client:
        yield async_client
    app.dependency_overrides.pop(get_db, None)


class TestUser:
    def __init__(self, user: User, token: str):
        self.user = user
        self.token = token
        self.id = str(user.id)
        self.headers = {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def make_user(db_session) -> AsyncGenerator:
    """Factory creating activated users with valid auth headers."""

    async def _make(display_name: str, email: str | None = None) -> TestUser:
        user = User(
            email=email or f"{display_name.lower().replace(' ', '.')}@example.com",
            display_name=display_name,
            hashed_password="not-a-real-hash",
        )
        db_session.add(user)
        await db_session.commit()
        token, _ = create_token(str(user.id), timedelta(minutes=15))
        return TestUser(user, token)

    yield _make


@pytest_asyncio.fixture
async def make_group(db_session) -> AsyncGenerator:
    """Factory creating a group with the given users as members (first = owner)."""

    async def _make(name: str, users: list[User]) -> Group:
        group = Group(name=name, created_by=users[0].id)
        db_session.add(group)
        await db_session.flush()
        for index, member_user in enumerate(users):
            db_session.add(
                GroupMember(
                    group_id=group.id,
                    user_id=member_user.id,
                    role="owner" if index == 0 else "member",
                )
            )
        await db_session.commit()
        return group

    yield _make
