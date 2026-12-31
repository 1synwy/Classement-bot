import logging

import aiosqlite
import discord

from utils.embeds import themed_embed
from views.records_view import RecordAnnouncementConfigView


log = logging.getLogger(__name__)


class ConfigModal(discord.ui.Modal, title="Configuration du bot"):
    accent = discord.ui.TextInput(label="Couleur hexadécimale", placeholder="5865F2", required=False)
    refresh = discord.ui.TextInput(label="Actualisation en secondes", placeholder="60", required=False)

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Permission Administrateur requise.", ephemeral=True)
            return
        accent = int(str(self.accent.value).lstrip("#"), 16) if self.accent.value else None
        refresh = int(str(self.refresh.value)) if self.refresh.value else None
        updates, params = [], []
        if accent is not None:
            updates.append("accent_color=?")
            params.append(accent)
        if refresh is not None and refresh >= 10:
            updates.append("refresh_seconds=?")
            params.append(refresh)
        if updates:
            await self.bot.db.execute(
                f"UPDATE guild_config SET {','.join(updates)} WHERE guild_id=?",
                tuple(params) + (interaction.guild_id,),
            )
        await interaction.response.send_message("Configuration enregistrée.", ephemeral=True)


class AdminPanelView(discord.ui.View):
    def __init__(self, bot, show_server_icon: bool = True):
        super().__init__(timeout=None)
        self.bot = bot
        self.show_server_icon = show_server_icon
        self._icon_toggle_button = next(
            item
            for item in self.children
            if getattr(item, "custom_id", None) == "voice_admin:leaderboard_icon"
        )
        self._icon_toggle_button.label = self._icon_toggle_label()

    def _icon_toggle_label(self) -> str:
        state = "activée" if self.show_server_icon else "désactivée"
        return f"Icône du classement : {state}"

    @discord.ui.button(label="Modifier les valeurs", style=discord.ButtonStyle.primary, custom_id="voice_admin:values")
    async def values(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Permission Administrateur requise.", ephemeral=True)
            return
        await interaction.response.send_modal(ConfigModal(self.bot))

    @discord.ui.button(label="Options de comptage", style=discord.ButtonStyle.secondary, custom_id="voice_admin:counting")
    async def counting(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Permission Administrateur requise.", ephemeral=True)
            return
        row = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (interaction.guild_id,)
        )
        embed = themed_embed("Options de comptage")
        embed.add_field(name="Seul", value="Activé" if row["count_solo"] else "Désactivé")
        embed.add_field(name="Mute", value="Activé" if row["count_muted"] else "Désactivé")
        embed.add_field(name="Casque coupé", value="Activé" if row["count_deafened"] else "Désactivé")
        embed.add_field(name="Statistiques", value="Activées" if row["stats_enabled"] else "Désactivées")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(
        label="Annonces de records",
        style=discord.ButtonStyle.secondary,
        custom_id="voice_admin:records",
    )
    async def records(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "Permission Administrateur requise.", ephemeral=True
            )
            return
        await self.bot.record_service.ensure_config(interaction.guild_id)
        config = await self.bot.record_service.announcement_config(
            interaction.guild_id
        )
        await interaction.response.send_message(
            view=RecordAnnouncementConfigView(
                self.bot, interaction.guild, config
            ),
            ephemeral=True,
        )

    @discord.ui.button(
        label="Icône du classement : activée",
        style=discord.ButtonStyle.secondary,
        custom_id="voice_admin:leaderboard_icon",
    )
    async def icon_toggle(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "Permission Administrateur requise.", ephemeral=True
            )
            return
        self.show_server_icon = not self.show_server_icon
        button.label = self._icon_toggle_label()
        try:
            await self.bot.db.execute(
                "UPDATE guild_config SET leaderboard_show_icon=? WHERE guild_id=?",
                (int(self.show_server_icon), interaction.guild_id),
            )
        except aiosqlite.Error:
            log.exception("Impossible de modifier l'icône du classement.")
            self.show_server_icon = not self.show_server_icon
            button.label = self._icon_toggle_label()
            await interaction.response.send_message(
                "La préférence d'icône n'a pas pu être enregistrée.",
                ephemeral=True,
            )
            return
        await interaction.response.edit_message(view=self)
        leaderboard = self.bot.get_cog("LeaderboardCog")
        if leaderboard is not None:
            try:
                await leaderboard.refresh_guild(interaction.guild)
            except (aiosqlite.Error, discord.HTTPException):
                log.exception(
                    "Préférence d'icône enregistrée, mais le classement "
                    "permanent n'a pas pu être actualisé."
                )
                await interaction.followup.send(
                    "La préférence a été enregistrée, mais le classement "
                    "permanent n'a pas pu être actualisé.",
                    ephemeral=True,
                )
