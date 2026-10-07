import asyncio
from logging.config import fileConfig
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from alembic import context

from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
# Import models to ensure they register on Base.metadata
import aiops_its.alerts.persistence  # noqa: F401
import aiops_its.rca.persistence  # noqa: F401
import aiops_its.notifications.persistence  # noqa: F401
import aiops_its.lab.models  # noqa: F401
import aiops_its.integrations.models  # noqa: F401
import aiops_its.telegram_chat.persistence  # noqa: F401
import aiops_its.actions.models  # noqa: F401
import aiops_its.chat_sessions.persistence  # noqa: F401
import aiops_its.telegram_chat.action_models  # noqa: F401
import aiops_its.its.inventory.models  # noqa: F401
import aiops_its.llm.models  # noqa: F401
import aiops_its.detection.smart.persistence  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = settings.DATABASE_URL
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = settings.DATABASE_URL

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
