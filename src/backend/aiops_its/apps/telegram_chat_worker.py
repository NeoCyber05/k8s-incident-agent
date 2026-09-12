"""Process entry point for durable two-way Telegram chat."""

import asyncio

from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.telegram_chat.worker import TelegramChatWorker


async def main() -> None:
    await TelegramChatWorker(get_session_factory()).run_loop()


if __name__ == "__main__":
    asyncio.run(main())
