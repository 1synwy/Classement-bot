import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite
import discord

from services.profile_stats import load_profile_stats
from services.ranking import ranking
from ui.components import container
from ui.theme import THEME
from utils.formatting import format_duration
from utils.image_generator import format_card_duration, generate_profile_card


log = logging.getLogger(__name__)
IMAGE_FILENAME = "profil_vocal.png"
PARIS = ZoneInfo("Europe/Paris")


class ProfileButton(discord.ui.Button):
    def __init__(self, parent: "ProfileView", action: str, label: str):
        super().__init__(
            label=label,
            style=THEME.profile_button_style,
            custom_id=f"profile:{action}",
        )
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view.interaction_check(interaction):
            return
        if self.action == "refresh":
            await self.parent_view.refresh(interaction)
        elif self.action == "history":
            await self.parent_view.show_history(interaction)
        elif self.action == "ranking":
            await self.parent_view.show_ranking(interaction)


class ProfileView(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        guild_id: int,
        member_id: int,
        owner_id: int,
        image: discord.File,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.member_id = member_id
        self.owner_id = owner_id

        profile = container()
        profile.add_item(
            discord.ui.MediaGallery(
                discord.MediaGalleryItem(f"attachment://{IMAGE_FILENAME}")
            )
        )
        profile.add_item(
            discord.ui.ActionRow(
                ProfileButton(self, "refresh", "Actualiser"),
                ProfileButton(self, "history", "Historique"),
                ProfileButton(self, "ranking", "Classement"),
            )
        )
        self.add_item(profile)
        self.image = image

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Utilisez `'voc` pour afficher et contrôler votre propre carte.",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            guild = self.bot.get_guild(self.guild_id)
            member = guild.get_member(self.member_id) if guild else None
            if guild is None:
                await interaction.followup.send(
                    "Le serveur n'est plus disponible.", ephemeral=True
                )
                return
            if member is None:
                try:
                    member = await guild.fetch_member(self.member_id)
                except discord.NotFound:
                    member = await self.bot.fetch_user(self.member_id)

            stats = await load_profile_stats(self.bot.db, guild, member)
            image = await generate_profile_card(member, stats)
            updated = ProfileView(
                self.bot, self.guild_id, self.member_id, self.owner_id,
                discord.File(image, filename=IMAGE_FILENAME),
            )
            updated.message = interaction.message
            await interaction.edit_original_response(
                view=updated,
                attachments=[updated.image],
            )
        except (discord.HTTPException, aiosqlite.Error, OSError, ValueError):
            log.exception("Impossible d'actualiser la carte vocale.")
            await interaction.followup.send(
                "La carte n'a pas pu être actualisée. Réessayez plus tard.",
                ephemeral=True,
            )

    async def show_history(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            rows = await self.bot.db.fetchall(
                """SELECT channel_id,joined_at,left_at FROM voice_sessions
                   WHERE guild_id=? AND user_id=? ORDER BY joined_at DESC LIMIT 10""",
                (self.guild_id, self.member_id),
            )
            guild = interaction.guild or self.bot.get_guild(self.guild_id)
            lines = []
            for row in rows:
                channel = guild.get_channel(row["channel_id"]) if guild else None
                channel_name = channel.name if channel else "Salon supprimé"
                joined = datetime.fromisoformat(row["joined_at"]).astimezone(PARIS)
                if row["left_at"]:
                    left = datetime.fromisoformat(row["left_at"]).astimezone(PARIS)
                    duration = int((left - joined).total_seconds())
                    interval = f"{joined:%d/%m %H:%M} à {left:%H:%M}"
                    lines.append(
                        f"**{channel_name}**\n{interval} · {format_card_duration(duration)}"
                    )
                else:
                    lines.append(f"**{channel_name}**\n{joined:%d/%m %H:%M} · En cours")

            embed = discord.Embed(
                title="Historique vocal",
                description="\n\n".join(lines) if lines else "Aucune session enregistrée.",
                color=THEME.card_surface_secondary[0] << 16
                | THEME.card_surface_secondary[1] << 8
                | THEME.card_surface_secondary[2],
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher l'historique vocal.")
            await interaction.followup.send(
                "L'historique n'a pas pu être chargé.", ephemeral=True
            )

    async def show_ranking(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            rows = await ranking(self.bot.db, self.guild_id, "week")
            guild = interaction.guild or self.bot.get_guild(self.guild_id)
            lines = []
            for position, (user_id, seconds) in enumerate(rows[:10], start=1):
                member = guild.get_member(user_id) if guild else None
                if member:
                    display_name = member.display_name
                else:
                    saved_name = await self.bot.db.fetchone(
                        "SELECT display_name FROM member_stats WHERE guild_id=? AND user_id=?",
                        (self.guild_id, user_id),
                    )
                    display_name = saved_name["display_name"] if saved_name and saved_name["display_name"] else "Membre"
                lines.append(
                    f"**{position:02d}. {display_name}**  {format_duration(seconds)}"
                )
            embed = discord.Embed(
                title="Classement hebdomadaire",
                description="\n".join(lines) if lines else "Aucun temps vocal enregistré.",
                color=THEME.card_surface_secondary[0] << 16
                | THEME.card_surface_secondary[1] << 8
                | THEME.card_surface_secondary[2],
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher le classement vocal.")
            await interaction.followup.send(
                "Le classement n'a pas pu être chargé.", ephemeral=True
            )

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        message = getattr(self, "message", None)
        if message is None:
            return
        try:
            await message.edit(view=self)
        except discord.NotFound:
            pass
        except discord.HTTPException:
            log.exception("Impossible de désactiver les boutons de la carte expirée.")
