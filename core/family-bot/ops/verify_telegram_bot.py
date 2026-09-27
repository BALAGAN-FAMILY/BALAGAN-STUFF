"""Verify the deployed bot token without printing it."""

from __future__ import annotations

import asyncio
import os

from aiogram import Bot


async def main() -> None:
    bot = Bot(os.environ["BALAGAN_FAMILY_BOT_TOKEN"])
    try:
        me = await bot.get_me()
        print("Telegram bot verified:", me.id, me.username)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
