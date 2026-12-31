import asyncio
import logging

import aiosqlite
import discord
from discord.ext import commands, tasks

from services.ranking import capture_daily_snapshots, ranking
from views.leaderboard_view import build_leaderboard_view
from views.rank_view import create_rank_view


log = logging.getLogger(__name__)
VALID_PERIODS = {"day", "week", "month", "all"}


class LeaderboardConfigurationError(Exception):
    pass


async def _administrator_or_owner(ctx: commands.Context) -> bool:
    if ctx.guild is None:
        return False
    if (
        isinstance(ctx.author, discord.Member)
        and ctx.author.guild_permissions.administrator
    ):
        return True
    return await ctx.bot.is_owner(ctx.author)


class LeaderboardCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._guild_locks: dict[int, asyncio.Lock] = {}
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

    def _guild_lock(self, guild_id: int) -> asyncio.Lock:
        return self._guild_locks.setdefault(guild_id, asyncio.Lock())

    async def refresh_guild(self, guild: discord.Guild) -> bool:
        async with self._guild_lock(guild.id):
            return await self._refresh_guild_unlocked(guild)

    async def _refresh_guild_unlocked(self, guild: discord.Guild) -> bool:
        row = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (guild.id,)
        )
        if not row or not row["leaderboard_channel_id"]:
            return False
        channel = guild.get_channel(row["leaderboard_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return False
        period = row["leaderboard_period"] or "week"
        rows = await ranking(self.bot.db, guild.id, period)
        view = await build_leaderboard_view(
            self.bot,
            guild,
            period,
            rows,
            permanent=True,
            static=True,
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
                return False
            except discord.HTTPException:
                log.exception(
                    "Impossible de récupérer le classement permanent du serveur %s.",
                    guild.id,
                )
                return False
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
            return False
        view.message = message
        return True

    async def _delete_saved_message(
        self,
        guild: discord.Guild,
        channel_id: int | None,
        message_id: int | None,
    ) -> None:
        if channel_id is None or message_id is None:
            return
        channel = guild.get_channel(channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(channel_id)
            except discord.NotFound:
                return
            except (discord.Forbidden, discord.HTTPException) as error:
                raise LeaderboardConfigurationError(
                    "L'ancien salon n'est pas accessible; le classement n'a pas été déplacé."
                ) from error
        if not isinstance(channel, discord.TextChannel):
            raise LeaderboardConfigurationError(
                "L'ancien salon n'est pas un salon textuel accessible; "
                "le classement n'a pas été déplacé."
            )
        try:
            message = await channel.fetch_message(message_id)
        except discord.NotFound:
            return
        except (discord.Forbidden, discord.HTTPException) as error:
            raise LeaderboardConfigurationError(
                "L'ancien message n'a pas pu être vérifié; le classement n'a pas été déplacé."
            ) from error
        try:
            await message.delete()
        except discord.NotFound:
            return
        except (discord.Forbidden, discord.HTTPException) as error:
            raise LeaderboardConfigurationError(
                "L'ancien message n'a pas pu être supprimé; le classement n'a pas été déplacé."
            ) from error

    async def configure_leaderboard(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        period: str | None = None,
    ) -> bool:
        if period is not None and period not in VALID_PERIODS:
            raise LeaderboardConfigurationError(
                "Période invalide. Choisissez day, week, month ou all."
            )
        async with self._guild_lock(guild.id):
            await self.bot.db.execute(
                "INSERT OR IGNORE INTO guild_config(guild_id) VALUES (?)",
                (guild.id,),
            )
            row = await self.bot.db.fetchone(
                """SELECT leaderboard_channel_id,leaderboard_message_id,
                          leaderboard_period
                   FROM guild_config WHERE guild_id=?""",
                (guild.id,),
            )
            if row is None:
                raise LeaderboardConfigurationError(
                    "La configuration du serveur est indisponible."
                )
            selected_period = period or row["leaderboard_period"] or "week"
            old_channel_id = row["leaderboard_channel_id"]
            if old_channel_id and old_channel_id != channel.id:
                await self._delete_saved_message(
                    guild, old_channel_id, row["leaderboard_message_id"]
                )
            await self.bot.db.execute(
                """UPDATE guild_config
                   SET leaderboard_channel_id=?,leaderboard_message_id=CASE
                       WHEN leaderboard_channel_id=? THEN leaderboard_message_id
                       ELSE NULL END,leaderboard_period=?
                   WHERE guild_id=?""",
                (channel.id, channel.id, selected_period, guild.id),
            )
            return await self._refresh_guild_unlocked(guild)

    async def remove_leaderboard(self, guild: discord.Guild) -> bool:
        async with self._guild_lock(guild.id):
            row = await self.bot.db.fetchone(
                """SELECT leaderboard_channel_id,leaderboard_message_id
                   FROM guild_config WHERE guild_id=?""",
                (guild.id,),
            )
            if row is None or row["leaderboard_channel_id"] is None:
                return False
            await self._delete_saved_message(
                guild,
                row["leaderboard_channel_id"],
                row["leaderboard_message_id"],
            )
            await self.bot.db.execute(
                """UPDATE guild_config
                   SET leaderboard_channel_id=NULL,leaderboard_message_id=NULL
                   WHERE guild_id=?""",
                (guild.id,),
            )
            return True

    async def _install_from_context(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel | None,
        period: str,
    ) -> None:
        guild = ctx.guild
        if guild is None:
            await ctx.send("Cette commande est uniquement disponible dans un serveur.")
            return
        channel = channel or ctx.channel
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != guild.id
        ):
            await ctx.send("Choisissez un salon textuel de ce serveur.")
            return
        if period not in VALID_PERIODS:
            await ctx.send("Période invalide. Choisissez day, week, month ou all.")
            return
        try:
            updated = await self.configure_leaderboard(guild, channel, period)
        except LeaderboardConfigurationError as error:
            await ctx.send(
                str(error), allowed_mentions=discord.AllowedMentions.none()
            )
            return
        except aiosqlite.Error:
            log.exception("Impossible d'enregistrer le classement permanent.")
            await ctx.send("La configuration du classement n'a pas pu être enregistrée.")
            return
        if updated:
            await ctx.send(
                f"Classement installé dans **#{channel.name}** "
                f"(période {period}).",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await ctx.send(
                "La configuration est enregistrée, mais le classement n'a pas pu "
                "être publié. La tâche automatique réessaiera.",
                allowed_mentions=discord.AllowedMentions.none(),
            )

    async def _remove_from_context(self, ctx: commands.Context) -> None:
        if ctx.guild is None:
            await ctx.send("Cette commande est uniquement disponible dans un serveur.")
            return
        try:
            removed = await self.remove_leaderboard(ctx.guild)
        except LeaderboardConfigurationError as error:
            await ctx.send(
                str(error), allowed_mentions=discord.AllowedMentions.none()
            )
            return
        except aiosqlite.Error:
            log.exception("Impossible de retirer le classement permanent.")
            await ctx.send("Le classement permanent n'a pas pu être retiré.")
            return
        message = (
            "Le classement permanent a été retiré."
            if removed
            else "Aucun classement permanent n'est configuré."
        )
        await ctx.send(message, allowed_mentions=discord.AllowedMentions.none())

    async def _refresh_from_context(self, ctx: commands.Context) -> None:
        if ctx.guild is None:
            await ctx.send("Cette commande est uniquement disponible dans un serveur.")
            return
        try:
            updated = await self.refresh_guild(ctx.guild)
        except aiosqlite.Error:
            log.exception("Impossible d'actualiser le classement permanent.")
            updated = False
        message = (
            "Le classement permanent a été actualisé."
            if updated
            else "Le classement n'a pas pu être actualisé. Vérifiez sa configuration."
        )
        await ctx.send(message, allowed_mentions=discord.AllowedMentions.none())

    @commands.group(name="lb", invoke_without_command=True)
    @commands.guild_only()
    @commands.check(_administrator_or_owner)
    async def lb(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel | None = None,
        period: str = "week",
    ) -> None:
        await self._install_from_context(ctx, channel, period.lower())

    @lb.command(name="day")
    @commands.check(_administrator_or_owner)
    async def lb_day(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None
    ) -> None:
        await self._install_from_context(ctx, channel, "day")

    @lb.command(name="week")
    @commands.check(_administrator_or_owner)
    async def lb_week(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None
    ) -> None:
        await self._install_from_context(ctx, channel, "week")

    @lb.command(name="month")
    @commands.check(_administrator_or_owner)
    async def lb_month(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None
    ) -> None:
        await self._install_from_context(ctx, channel, "month")

    @lb.command(name="all")
    @commands.check(_administrator_or_owner)
    async def lb_all(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None
    ) -> None:
        await self._install_from_context(ctx, channel, "all")

    @lb.command(name="remove")
    @commands.check(_administrator_or_owner)
    async def lb_remove(self, ctx: commands.Context) -> None:
        await self._remove_from_context(ctx)

    @lb.command(name="refresh")
    @commands.check(_administrator_or_owner)
    async def lb_refresh(self, ctx: commands.Context) -> None:
        await self._refresh_from_context(ctx)

    @commands.command(name="top")
    @commands.guild_only()
    async def top(self, ctx: commands.Context, period: str = "week") -> None:
        guild = ctx.guild
        if guild is None:
            return
        aliases = {"day": "day", "week": "week", "month": "month", "all": "all"}
        period = aliases.get(period.lower(), "week")
        rows = await ranking(self.bot.db, guild.id, period)
        config = await self.bot.db.fetchone(
            "SELECT leaderboard_show_icon FROM guild_config WHERE guild_id=?",
            (guild.id,),
        )
        view = await build_leaderboard_view(
            self.bot,
            guild,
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
