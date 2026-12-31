import logging
import os
import re

import aiosqlite
import discord
from discord.ext import commands

from services.backups import create_backup
from services.bot_hosting import BotHostingError, restart_deployment
from cogs.leaderboard import LeaderboardConfigurationError
from views.admin_panel import AdminPanelView
from views.confirmation import ConfirmationView
from views.records_view import RecordAnnouncementConfigView
from utils.formatting import format_duration

log = logging.getLogger(__name__)


def parse_duration(text: str) -> int:
    match = re.findall(r"(\d+(?:[.,]\d+)?)([hms]?)", text.lower())
    total = 0
    for value, unit in match:
        number = float(value.replace(",", "."))
        total += int(number * {"h": 3600, "m": 60, "": 1, "s": 1}[unit])
    return total


class AdministrationCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="config")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def config(self, ctx: commands.Context) -> None:
        await self.bot.db.execute(
            "INSERT OR IGNORE INTO guild_config(guild_id) VALUES (?)", (ctx.guild.id,)
        )
        row = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (ctx.guild.id,)
        )
        embed = discord.Embed(title="Panel administrateur", color=row["accent_color"])
        embed.add_field(name="Classement", value=f"<#{row['leaderboard_channel_id']}>" if row["leaderboard_channel_id"] else "Non configuré", inline=False)
        embed.add_field(name="Période", value=row["leaderboard_period"], inline=True)
        embed.add_field(name="Actualisation", value=f"{row['refresh_seconds']} secondes", inline=True)
        embed.add_field(
            name="Icône du classement",
            value="Activée" if row["leaderboard_show_icon"] else "Désactivée",
            inline=True,
        )
        embed.add_field(name="Récompenses", value=f"<#{row['rewards_channel_id']}>" if row["rewards_channel_id"] else "Non configuré", inline=True)
        embed.add_field(name="Logs", value=f"<#{row['logs_channel_id']}>" if row["logs_channel_id"] else "Non configuré", inline=True)
        await ctx.send(
            embed=embed,
            view=AdminPanelView(
                self.bot, show_server_icon=bool(row["leaderboard_show_icon"])
            ),
        )

    @commands.command(name="setleaderboard")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def setleaderboard(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        leaderboard = self.bot.get_cog("LeaderboardCog")
        if leaderboard is None:
            await ctx.send("Le service de classement n'est pas disponible.")
            return
        try:
            updated = await leaderboard.configure_leaderboard(
                ctx.guild, channel
            )
        except LeaderboardConfigurationError as error:
            await ctx.send(
                str(error), allowed_mentions=discord.AllowedMentions.none()
            )
            return
        except aiosqlite.Error:
            log.exception("Impossible de configurer le classement permanent.")
            await ctx.send("Le classement permanent n'a pas pu être configuré.")
            return
        message = (
            f"Salon du classement défini sur **#{channel.name}**."
            if updated
            else "Le salon est configuré, mais le classement n'a pas pu être publié."
        )
        await ctx.send(message, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="setrecord")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def setrecord(
        self, ctx: commands.Context, channel: discord.TextChannel
    ) -> None:
        try:
            await self.bot.record_service.set_channel(ctx.guild.id, channel.id)
            await ctx.send(
                f"Salon des annonces de records défini sur {channel.mention}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (aiosqlite.Error, discord.HTTPException):
            log.exception("Impossible de configurer les annonces de records.")
            await ctx.send("Le salon des annonces de records n'a pas pu être configuré.")

    @commands.command(name="addleaderboardtime")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def addtime(self, ctx: commands.Context, member: discord.Member, duration: str) -> None:
        seconds = parse_duration(duration)
        await self.bot.db.execute(
            "INSERT INTO member_stats(guild_id,user_id,display_name,total_seconds) VALUES (?,?,?,?) "
            "ON CONFLICT(guild_id,user_id) DO UPDATE SET total_seconds=total_seconds+?",
            (ctx.guild.id, member.id, member.display_name, seconds, seconds),
        )
        await self.bot.record_service.manual_stats_changed(ctx.guild.id, member.id)
        await ctx.send(f"{format_duration(seconds)} ajoutées à {member.display_name}.")

    @commands.command(name="removetime")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def removetime(self, ctx: commands.Context, member: discord.Member, duration: str) -> None:
        seconds = parse_duration(duration)
        await self.bot.db.execute(
            "UPDATE member_stats SET total_seconds=MAX(0,total_seconds-?) WHERE guild_id=? AND user_id=?",
            (seconds, ctx.guild.id, member.id),
        )
        await self.bot.record_service.manual_stats_changed(ctx.guild.id, member.id)
        await ctx.send(f"{format_duration(seconds)} retirées de {member.display_name}.")

    async def reset_user(self, interaction: discord.Interaction, member: discord.Member) -> None:
        create_backup()
        await self.bot.db.execute(
            "DELETE FROM voice_sessions WHERE guild_id=? AND user_id=?", (interaction.guild_id, member.id)
        )
        await self.bot.db.execute(
            "DELETE FROM active_sessions WHERE guild_id=? AND user_id=?", (interaction.guild_id, member.id)
        )
        await self.bot.db.execute(
            "DELETE FROM member_stats WHERE guild_id=? AND user_id=?", (interaction.guild_id, member.id)
        )
        await interaction.followup.send("Statistiques du membre réinitialisées.", ephemeral=True)

    @commands.command(name="resetuser")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def resetuser(self, ctx: commands.Context, member: discord.Member) -> None:
        view = ConfirmationView(lambda interaction: self.reset_user(interaction, member))
        await ctx.send(f"Réinitialiser toutes les statistiques de {member.display_name} ?", view=view)

    @commands.command(name="resetall")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def resetall(self, ctx: commands.Context) -> None:
        async def confirm(interaction):
            create_backup()
            await self.bot.db.execute("DELETE FROM voice_sessions WHERE guild_id=?", (interaction.guild_id,))
            await self.bot.db.execute("DELETE FROM active_sessions WHERE guild_id=?", (interaction.guild_id,))
            await self.bot.db.execute("DELETE FROM member_stats WHERE guild_id=?", (interaction.guild_id,))
            await interaction.followup.send("Toutes les statistiques ont été réinitialisées.", ephemeral=True)
        await ctx.send("Réinitialiser toutes les statistiques du serveur ?", view=ConfirmationView(confirm))

    @commands.command(name="resetday")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def resetday(self, ctx: commands.Context) -> None:
        await ctx.send("La période journalière est calculée dynamiquement.", view=None)

    @commands.command(name="resetweek")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def resetweek(self, ctx: commands.Context) -> None:
        create_backup()
        await ctx.send("Le classement hebdomadaire sera recalculé à la prochaine frontière de semaine.")

    @commands.command(name="resetmonth")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def resetmonth(self, ctx: commands.Context) -> None:
        create_backup()
        await ctx.send("Le classement mensuel sera recalculé à la prochaine frontière de mois.")

    @commands.command(name="refresh")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def refresh(self, ctx: commands.Context) -> None:
        cog = self.bot.get_cog("LeaderboardCog")
        if cog:
            await cog.refresh_guild(ctx.guild)
        await ctx.send("Classement actualisé.")

    @commands.command(name="upd")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 30, commands.BucketType.user)
    async def update_hosted_bot(self, ctx: commands.Context) -> None:
        api_key = os.getenv("BH_API_KEY")
        deployment_id = os.getenv("BH_DEPLOYMENT_ID")
        if not api_key or not deployment_id:
            await ctx.send(
                "La mise à jour Bot-Hosting n'est pas configurée. "
                "Ajoutez BH_API_KEY et BH_DEPLOYMENT_ID aux variables "
                "d'environnement du bot."
            )
            return

        status_message = await ctx.send(
            "J'envoie la demande de redémarrage à Bot-Hosting..."
        )
        try:
            await restart_deployment(api_key, deployment_id)
        except BotHostingError as error:
            await status_message.edit(content=str(error))
            return
        await status_message.edit(
            content=(
                "Demande acceptée par Bot-Hosting. Le déploiement redémarre "
                "et récupérera la dernière version GitHub si "
                "« Pull automatically at every restart » est activé."
            )
        )

    @commands.command(name="backup")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def backup(self, ctx: commands.Context) -> None:
        path = create_backup()
        await ctx.send("Sauvegarde créée.", file=discord.File(path))


async def setup(bot):
    await bot.add_cog(AdministrationCog(bot))
