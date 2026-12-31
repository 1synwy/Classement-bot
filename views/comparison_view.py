import asyncio
import logging

import aiosqlite
import discord

from services.comparison_stats import load_comparison_stats
from ui.components import container
from ui.theme import THEME
from utils.comparison_image_generator import (
    ComparisonPerson,
    generate_comparison_image,
)


log = logging.getLogger(__name__)
IMAGE_FILENAME = "comparaison_vocale.png"
PERIOD_OPTIONS = (
    discord.SelectOption(label="Général", value="all", default=True),
    discord.SelectOption(label="Aujourd'hui", value="day"),
    discord.SelectOption(label="Cette semaine", value="week"),
    discord.SelectOption(label="Ce mois-ci", value="month"),
)


class ComparisonPeriodSelect(discord.ui.Select):
    def __init__(self, parent: "ComparisonView"):
        options = [
            discord.SelectOption(
                label=option.label,
                value=option.value,
                default=option.value == parent.period,
            )
            for option in PERIOD_OPTIONS
        ]
        super().__init__(
            placeholder="Période",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="comparison:period",
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if await self.parent_view.interaction_check(interaction):
            await self.parent_view.update(interaction, period=self.values[0])


class ComparisonMemberSelect(discord.ui.UserSelect):
    def __init__(self, parent: "ComparisonView"):
        super().__init__(
            placeholder="Choisir un autre membre",
            min_values=1,
            max_values=1,
            custom_id="comparison:member",
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if await self.parent_view.interaction_check(interaction):
            member = self.values[0]
            await self.parent_view.update(interaction, replacement=member)


class ComparisonButton(discord.ui.Button):
    def __init__(self, parent: "ComparisonView", action: str, label: str):
        super().__init__(
            label=label,
            style=THEME.profile_button_style,
            custom_id=f"comparison:{action}",
        )
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view.interaction_check(interaction):
            return
        if self.action == "refresh":
            await self.parent_view.update(interaction)
        elif self.action == "swap":
            await self.parent_view.update(interaction, swap=True)
        elif self.action == "activity":
            await self.parent_view.update(interaction, activity=True)
        elif self.action == "back":
            await self.parent_view.update(interaction, activity=False)


class ComparisonView(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        guild_id: int,
        owner_id: int,
        left_member: discord.Member,
        right_member: discord.Member | None = None,
        period: str = "all",
        activity: bool = False,
        image: discord.File | None = None,
        lock: asyncio.Lock | None = None,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.left_member = left_member
        self.right_member = right_member
        self.period = period
        self.activity = activity
        self.image = image
        self.lock = lock or asyncio.Lock()

        panel = container()
        if image is None:
            panel.add_item(
                discord.ui.TextDisplay(
                    "## Comparaison vocale\n"
                    "-# Sélectionnez un membre pour créer votre comparaison."
                )
            )
            panel.add_item(discord.ui.ActionRow(ComparisonMemberSelect(self)))
        else:
            panel.add_item(
                discord.ui.MediaGallery(
                    discord.MediaGalleryItem(f"attachment://{IMAGE_FILENAME}")
                )
            )
            panel.add_item(discord.ui.ActionRow(ComparisonPeriodSelect(self)))
            panel.add_item(discord.ui.ActionRow(ComparisonMemberSelect(self)))
            if activity:
                panel.add_item(
                    discord.ui.ActionRow(ComparisonButton(self, "back", "Retour"))
                )
            else:
                panel.add_item(
                    discord.ui.ActionRow(
                        ComparisonButton(self, "refresh", "Actualiser"),
                        ComparisonButton(self, "swap", "Inverser"),
                        ComparisonButton(self, "activity", "Activité"),
                    )
                )
        self.add_item(panel)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Utilisez `'compare` pour ouvrir et contrôler votre propre panneau.",
                ephemeral=True,
            )
            return False
        if interaction.guild_id != self.guild_id:
            await interaction.response.send_message(
                "Cette comparaison n'est plus disponible dans ce serveur.",
                ephemeral=True,
            )
            return False
        return True

    async def _get_member(
        self, guild: discord.Guild, member_id: int
    ) -> discord.Member | None:
        member = guild.get_member(member_id)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(member_id)
        except discord.NotFound:
            return None

    async def update(
        self,
        interaction: discord.Interaction,
        *,
        period: str | None = None,
        replacement: discord.User | discord.Member | None = None,
        swap: bool = False,
        activity: bool | None = None,
    ) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.is_finished():
                await interaction.followup.send(
                    "Ce panneau a déjà été actualisé. Utilisez les composants visibles.",
                    ephemeral=True,
                )
                return
            try:
                guild = self.bot.get_guild(self.guild_id)
                if guild is None:
                    await interaction.followup.send(
                        "Le serveur n'est plus disponible.", ephemeral=True
                    )
                    return
                left = await self._get_member(guild, self.left_member.id)
                current_right = (
                    await self._get_member(guild, self.right_member.id)
                    if self.right_member
                    else None
                )
                if left is None:
                    await interaction.followup.send(
                        "Le premier membre n'est plus dans le serveur.",
                        ephemeral=True,
                    )
                    return
                if replacement is not None:
                    if not isinstance(replacement, discord.Member):
                        await interaction.followup.send(
                            "Choisissez un membre de ce serveur.", ephemeral=True
                        )
                        return
                    current_right = await self._get_member(guild, replacement.id)
                if current_right is None:
                    await interaction.followup.send(
                        "Choisissez un membre pour lancer la comparaison.",
                        ephemeral=True,
                    )
                    return
                if left.id == current_right.id:
                    await interaction.followup.send(
                        "Choisissez deux membres différents.", ephemeral=True
                    )
                    return
                if left.bot or current_right.bot:
                    await interaction.followup.send(
                        "Les comptes de bot ne peuvent pas être comparés.",
                        ephemeral=True,
                    )
                    return
                if swap:
                    left, current_right = current_right, left

                selected_period = period or self.period
                selected_activity = self.activity if activity is None else activity
                stats = await load_comparison_stats(
                    self.bot.db, guild.id, (left.id, current_right.id), selected_period
                )
                left_person = ComparisonPerson(left, stats[left.id], stats[left.id].activity)
                right_person = ComparisonPerson(
                    current_right, stats[current_right.id], stats[current_right.id].activity
                )
                image_data = await generate_comparison_image(
                    left_person,
                    right_person,
                    selected_period,
                    activity=selected_activity,
                )
                updated = ComparisonView(
                    self.bot,
                    self.guild_id,
                    self.owner_id,
                    left,
                    current_right,
                    period=selected_period,
                    activity=selected_activity,
                    image=discord.File(image_data, filename=IMAGE_FILENAME),
                    lock=self.lock,
                )
                updated.message = interaction.message
                await interaction.edit_original_response(
                    view=updated,
                    attachments=[updated.image],
                )
                self.stop()
            except (discord.HTTPException, aiosqlite.Error, OSError, ValueError):
                log.exception("Impossible d'actualiser la comparaison vocale.")
                await interaction.followup.send(
                    "La comparaison n'a pas pu être actualisée. Réessayez plus tard.",
                    ephemeral=True,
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
            log.exception("Impossible de désactiver le panneau de comparaison expiré.")
