import logging

import discord
from discord.ext import commands, tasks

from services.records import RecordService
from services.voice_tracker import VoiceTracker

log = logging.getLogger(__name__)


class VoiceCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        if not hasattr(bot, "record_service"):
            bot.record_service = RecordService(bot)
        self.tracker = VoiceTracker(bot)
        self.save_loop.start()

    def cog_unload(self) -> None:
        self.save_loop.cancel()

    async def cog_load(self) -> None:
        pass

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self.recover_active_voice()

    async def recover_active_voice(self) -> None:
        for guild in self.bot.guilds:
            await self.bot.record_service.sync_guild(guild, announce=False)
            for channel in guild.voice_channels:
                for member in channel.members:
                    if not member.bot:
                        existing = await self.bot.db.fetchone(
                            "SELECT 1 FROM active_sessions WHERE guild_id=? AND user_id=?",
                            (guild.id, member.id),
                        )
                        if not existing:
                            await self.tracker.start(member, channel, announce=False)
                        else:
                            await self.tracker.update_state_fields(member)
            await self.bot.record_service.sync_guild(guild, announce=False)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        if before.channel is None and after.channel is not None:
            await self.tracker.start(member, after.channel)
        elif before.channel is not None and after.channel is None:
            await self.tracker.stop(member.guild.id, member.id)
        elif before.channel is not None and after.channel is not None and before.channel.id != after.channel.id:
            await self.tracker.stop(member.guild.id, member.id)
            await self.tracker.start(member, after.channel)
        else:
            await self.tracker.update_state_fields(member)

    @tasks.loop(seconds=30)
    async def save_loop(self) -> None:
        if self.bot.db.connection:
            await self.bot.db.connection.execute("PRAGMA wal_checkpoint(PASSIVE)")
            await self.bot.db.connection.commit()
        for guild in self.bot.guilds:
            await self.bot.record_service.sync_guild(guild)
        await self.bot.record_service.flush_announcements()

    @save_loop.error
    async def save_loop_error(self, error: Exception) -> None:
        log.error(
            "Échec de la synchronisation des records vocaux.",
            exc_info=(type(error), error, error.__traceback__),
        )


async def setup(bot):
    await bot.add_cog(VoiceCog(bot))
