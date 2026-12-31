import logging

import aiosqlite
import discord
from discord.ext import commands

from services.comparison_stats import load_comparison_stats
from services.profile_stats import load_profile_stats
from utils.comparison_image_generator import ComparisonPerson, generate_comparison_image
from utils.image_generator import generate_profile_card
from views.comparison_view import ComparisonView, IMAGE_FILENAME as COMPARISON_IMAGE_FILENAME
from views.profile_view import IMAGE_FILENAME, ProfileView
from views.records_view import PersonalRecordsView, RecordHallView


log = logging.getLogger(__name__)


class StatisticsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="voc")
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.member)
    async def voc(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        member = member or ctx.author
        await ctx.typing()
        stats = await load_profile_stats(self.bot.db, ctx.guild, member)
        card = await generate_profile_card(member, stats)
        view = ProfileView(
            self.bot,
            ctx.guild.id,
            member.id,
            ctx.author.id,
            discord.File(card, filename=IMAGE_FILENAME),
        )
        message = await ctx.send(view=view, file=view.image)
        view.message = message

    @commands.command(name="compare")
    @commands.guild_only()
    async def compare(
        self,
        ctx: commands.Context,
        members: commands.Greedy[discord.Member],
    ) -> None:
        if len(members) > 2:
            await ctx.reply("Indiquez au maximum deux membres.")
            return
        if not members:
            view = ComparisonView(
                self.bot,
                ctx.guild.id,
                ctx.author.id,
                ctx.author,
            )
            message = await ctx.send(view=view)
            view.message = message
            return

        left, right = (ctx.author, members[0]) if len(members) == 1 else members
        if left.id == right.id:
            await ctx.reply("Choisissez deux membres différents.")
            return
        if left.bot or right.bot:
            await ctx.reply("Les comptes de bot ne peuvent pas être comparés.")
            return

        await ctx.typing()
        stats = await load_comparison_stats(
            self.bot.db, ctx.guild.id, (left.id, right.id), "all"
        )
        people = (
            ComparisonPerson(left, stats[left.id], stats[left.id].activity),
            ComparisonPerson(right, stats[right.id], stats[right.id].activity),
        )
        image = await generate_comparison_image(*people, "all")
        view = ComparisonView(
            self.bot,
            ctx.guild.id,
            ctx.author.id,
            left,
            right,
            image=discord.File(image, filename=COMPARISON_IMAGE_FILENAME),
        )
        message = await ctx.send(view=view, file=view.image)
        view.message = message

    @commands.command(name="history")
    @commands.guild_only()
    async def history(self, ctx: commands.Context, page: int = 1) -> None:
        page = max(1, page)
        offset = (page - 1) * 10
        rows = await self.bot.db.fetchall(
            """SELECT channel_id,joined_at,left_at FROM voice_sessions
               WHERE guild_id=? AND user_id=? ORDER BY joined_at DESC LIMIT 10 OFFSET ?""",
            (ctx.guild.id, ctx.author.id, offset),
        )
        embed = discord.Embed(title="Historique vocal", color=0x5865F2)
        if not rows:
            embed.description = "Aucune session enregistrée."
        else:
            lines = []
            for row in rows:
                channel = ctx.guild.get_channel(row["channel_id"])
                channel_name = channel.name if channel else "Salon supprimé"
                joined = row["joined_at"][:16].replace("T", " ")
                left = row["left_at"][:16].replace("T", " ") if row["left_at"] else "En cours"
                lines.append(f"{channel_name} — {joined} → {left}")
            embed.description = "\n".join(lines)
        embed.set_footer(text=f"Page {page}")
        await ctx.send(embed=embed)

    @commands.group(
        name="record",
        aliases=("records", "hof", "halloffame"),
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def record(
        self, ctx: commands.Context, member: discord.Member | None = None
    ) -> None:
        try:
            if member is not None:
                await self._send_personal_records(ctx, member)
                return
            await self.bot.record_service.sync_guild(ctx.guild)
            board = await self.bot.record_service.get_board(ctx.guild.id)
            view = RecordHallView(
                self.bot, ctx.guild, ctx.author.id, board
            )
            message = await ctx.send(
                view=view, allowed_mentions=discord.AllowedMentions.none()
            )
            view.message = message
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher le Hall of Fame.")
            await ctx.send("Le Hall of Fame n'a pas pu être chargé.")

    @record.command(name="me")
    @commands.guild_only()
    async def record_me(self, ctx: commands.Context) -> None:
        await self._send_personal_records(ctx, ctx.author)

    @record.command(name="history")
    @commands.guild_only()
    async def record_history(self, ctx: commands.Context) -> None:
        try:
            board = await self.bot.record_service.get_board(ctx.guild.id)
            rows, total = await self.bot.record_service.get_history(
                ctx.guild.id, 0, 5
            )
            board["history_rows"] = rows
            board["history_total"] = total
            view = RecordHallView(
                self.bot,
                ctx.guild,
                ctx.author.id,
                board,
                category="history",
            )
            message = await ctx.send(
                view=view, allowed_mentions=discord.AllowedMentions.none()
            )
            view.message = message
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher l'historique des records.")
            await ctx.send("L'historique des records n'a pas pu être chargé.")

    async def _send_personal_records(
        self, ctx: commands.Context, member: discord.Member
    ) -> None:
        try:
            personal = await self.bot.record_service.get_personal(
                ctx.guild.id, member.id
            )
            board = await self.bot.record_service.get_board(ctx.guild.id)
            title = "Mes records" if member.id == ctx.author.id else f"Records de {member.display_name}"
            view = PersonalRecordsView(
                member.display_name,
                personal,
                board["records"],
                title=title,
            )
            await ctx.send(
                view=view, allowed_mentions=discord.AllowedMentions.none()
            )
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher les records personnels.")
            await ctx.send("Les records personnels n'ont pas pu être chargés.")


async def setup(bot):
    await bot.add_cog(StatisticsCog(bot))
