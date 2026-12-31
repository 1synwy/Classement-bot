import asyncio
import logging
import os
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from config import COMMAND_PREFIX
from database.database import Database
from views.leaderboard_view import LeaderboardView


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def setup_logging() -> None:
    (BASE_DIR / "logs").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(BASE_DIR / "logs" / "bot.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


class VoiceStatsBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        intents.voice_states = True
        super().__init__(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)
        self.db = Database(BASE_DIR / "data" / "voice.db")

    async def setup_hook(self) -> None:
        await self.db.connect()
        await self.db.migrate()
        for cog in (
            "cogs.voice",
            "cogs.leaderboard",
            "cogs.customization",
            "cogs.statistics",
            "cogs.administration",
            "cogs.rewards",
            "cogs.commands_help",
        ):
            await self.load_extension(cog)
        self.add_view(LeaderboardView(self, permanent=True, register_all=True))

    async def close(self) -> None:
        await self.db.close()
        await super().close()


async def main() -> None:
    setup_logging()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN manquant. Renseignez-le dans le fichier .env.")
    bot = VoiceStatsBot()
    await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
