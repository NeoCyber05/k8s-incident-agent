import os
import re
import uuid

import pytest

try:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
except ImportError:
    text = None
    AsyncSession = None
    async_sessionmaker = None
    create_async_engine = None

_SCHEMA_NAME_RE = re.compile(r"^test_wake_[0-9a-f]{32}$")
_CHANNEL_NAME_RE = re.compile(r"^wake_[0-9a-f]{32}$")


def _require_postgres_url() -> str:
    if create_async_engine is None:
        pytest.skip("SQLAlchemy not installed; skipping PostgreSQL-only tests")
    url = os.environ.get("AIOPS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AIOPS_TEST_POSTGRES_URL not set; skipping PostgreSQL-only tests")
    return url


def _to_sqlalchemy_async_url(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


def _to_asyncpg_dsn(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


def _validate_schema_name(schema: str) -> str:
    if not _SCHEMA_NAME_RE.fullmatch(schema):
        raise ValueError(f"Refusing to manage unexpected schema name: {schema!r}")
    return schema


def _validate_channel_name(channel: str) -> str:
    if not _CHANNEL_NAME_RE.fullmatch(channel):
        raise ValueError(f"Refusing to use unexpected wake channel name: {channel!r}")
    return channel


@pytest.fixture
async def postgres_work_wake_env():
    """Opt-in PostgreSQL fixture with isolated schema and NOTIFY channel."""
    raw_url = _require_postgres_url()
    sqlalchemy_url = _to_sqlalchemy_async_url(raw_url)
    asyncpg_dsn = _to_asyncpg_dsn(raw_url)
    token = uuid.uuid4().hex
    schema = _validate_schema_name(f"test_wake_{token}")
    # LISTEN/NOTIFY is database-wide; unique channel avoids parallel crosstalk.
    channel = _validate_channel_name(f"wake_{token}")

    admin_engine = create_async_engine(sqlalchemy_url, echo=False)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        sqlalchemy_url,
        echo=False,
        connect_args={"server_settings": {"search_path": schema}},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    try:
        yield {
            "schema": schema,
            "channel": channel,
            "session_factory": session_factory,
            "asyncpg_dsn": asyncpg_dsn,
            "sqlalchemy_url": sqlalchemy_url,
        }
    finally:
        await engine.dispose()
        safe_schema = _validate_schema_name(schema)
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{safe_schema}" CASCADE'))
        await admin_engine.dispose()


@pytest.fixture
async def postgres_work_queue_env():
    """Opt-in PostgreSQL fixture with isolated schema and populated DDL."""
    raw_url = _require_postgres_url()
    sqlalchemy_url = _to_sqlalchemy_async_url(raw_url)
    token = uuid.uuid4().hex
    schema = _validate_schema_name(f"test_wake_{token}")

    admin_engine = create_async_engine(sqlalchemy_url, echo=False)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        sqlalchemy_url,
        echo=False,
        connect_args={"server_settings": {"search_path": schema}},
    )
    from k8s_incident_agent.platform_kernel.database import Base

    if getattr(Base, "metadata", None) is not None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    try:
        yield {
            "schema": schema,
            "session_factory": session_factory,
            "engine": engine,
            "sqlalchemy_url": sqlalchemy_url,
        }
    finally:
        await engine.dispose()
        safe_schema = _validate_schema_name(schema)
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{safe_schema}" CASCADE'))
        await admin_engine.dispose()

