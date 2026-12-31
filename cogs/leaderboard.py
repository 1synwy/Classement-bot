import logging

import aiosqlite
import discord
from discord.ext import commands, tasks

from services.ranking import capture_daily_snapshots, ranking
from views.leaderboard_view import build_leaderboard_view
from views.rank_view import create_rank_view


log = logging.getLogger(__name__)


class LeaderboardCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.refresh_loop.start()

    def cog_unload(self) -> None:
        self.refresh_loop.cancel()

    @tasks.loop(seconds=60)
    async def refresh_loop(self) -> None:
        for guild in self.bot.guilds:
            try:
                await capture_daily_snapshots(self.bot.db, guild.id)
            except aiosqlite.Error:
                log.exception(
                    "Impossible d'enregistrer les snapshots de classement pour %s.",
                    guild.id,
                )
            try:
                await self.refresh_guild(guild)
            except aiosqlite.Error:
                log.exception(
                    "Impossible de charger le classement permanent pour %s.",
                    guild.id,
                )

    @refresh_loop.before_loop
    async def before_refresh(self) -> None:
        await self.bot.wait_until_ready()

    async def refresh_guild(self, guild: discord.Guild) -> None:
        row = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (guild.id,)
        )
        if not row or not row["leaderboard_channel_id"]:
            return
        channel = guild.get_channel(row["leaderboard_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return
        period = row["leaderboard_period"] or "week"
        rows = await ranking(self.bot.db, guild.id, period)
        view = await build_leaderboard_view(
            self.bot,
            guild,
            period,
            rows,
            permanent=True,
            show_server_icon=bool(row["leaderboard_show_icon"]),
        )
        message = None
        if row["leaderboard_message_id"]:
            try:
                message = await channel.fetch_message(row["leaderboard_message_id"])
            except discord.NotFound:
                message = None
            except discord.Forbidden:
                log.warning(
                    "Accès refusé au message du classement permanent %s sur %s; "
                    "aucun message de remplacement ne sera créé.",
                    row["leaderboard_message_id"],
                    guild.id,
                )
                return
            except discord.HTTPException:
                log.exception(
                    "Impossible de récupérer le classement permanent du serveur %s.",
                    guild.id,
                )
                return
        try:
            if message:
                try:
                    message = await message.edit(
                        content=None,
                        embeds=[],
                        view=view,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except discord.NotFound:
                    message = None
            if message is None:
                message = await channel.send(
                    view=view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                try:
                    await self.bot.db.execute(
                        "UPDATE guild_config SET leaderboard_message_id=? WHERE guild_id=?",
                        (message.id, guild.id),
                    )
                except aiosqlite.Error:
                    try:
                        await message.delete()
                    except discord.HTTPException:
                        log.exception(
                            "Le nouveau classement %s n'a pas pu être supprimé "
                            "après l'échec de sauvegarde de son identifiant.",
                            message.id,
                        )
                    raise
        except (aiosqlite.Error, discord.Forbidden, discord.HTTPException):
            log.exception(
                "Impossible de publier ou actualiser le classement permanent "
                "du serveur %s.",
                guild.id,
            )
            return
        view.message = message

    @commands.command(name="top")
    @commands.guild_only()
    async def top(self, ctx: commands.Context, period: str = "week") -> None:
        aliases = {"day": "day", "week": "week", "month": "month", "all": "all"}
        period = aliases.get(period.lower(), "week")
        rows = await ranking(self.bot.db, ctx.guild.id, period)
        config = await self.bot.db.fetchone(
            "SELECT leaderboard_show_icon FROM guild_config WHERE guild_id=?",
            (ctx.guild.id,),
        )
        view = await build_leaderboard_view(
            self.bot,
            ctx.guild,
            period,
            rows,
            owner_id=ctx.author.id,
            show_server_icon=bool(config["leaderboard_show_icon"]) if config else True,
        )
        view.message = await ctx.send(
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _send_rank(
        self,
        ctx: commands.Context,
        member: discord.Member,
        period: str = "all",
    ) -> None:
        if member.bot:
            await ctx.send("Les comptes de bot ne sont pas classés.")
            return
        view = await create_rank_view(
            self.bot, ctx.guild, ctx.author.id, member, period
        )
        view.message = await ctx.send(
            view=view,
            file=view.image,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @commands.group(
        name="rank",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def rank(
        self,
        ctx: commands.Context,
        member: discord.Member | None = None,
        period: str = "all",
    ) -> None:
        selected_period = period.lower()
        if selected_period not in {"day", "week", "month", "all"}:
            await ctx.send("Période invalide. Choisissez day, week, month ou all.")
            return
        await self._send_rank(ctx, member or ctx.author, selected_period)

    @rank.command(name="me")
    @commands.guild_only()
    async def rank_me(self, ctx: commands.Context) -> None:
        await self._send_rank(ctx, ctx.author)

    @rank.command(name="day")
    @commands.guild_only()
    async def rank_day(self, ctx: commands.Context) -> None:
        await self._send_rank(ctx, ctx.author, "day")

    @rank.command(name="week")
    @commands.guild_only()
    async def rank_week(self, ctx: commands.Context) -> None:
        await self._send_rank(ctx, ctx.author, "week")

    @rank.command(name="month")
    @commands.guild_only()
    async def rank_month(self, ctx: commands.Context) -> None:
        await self._send_rank(ctx, ctx.author, "month")

    @rank.command(name="all")
    @commands.guild_only()
    async def rank_all(self, ctx: commands.Context) -> None:
        await self._send_rank(ctx, ctx.author, "all")


async def setup(bot):
    await bot.add_cog(LeaderboardCog(bot))
