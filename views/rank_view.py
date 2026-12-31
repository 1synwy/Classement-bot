import asyncio
import logging

import aiosqlite
import discord

from services.rank_stats import load_rank_data
from ui.components import container
from ui.theme import THEME
from utils.rank_image_generator import generate_rank_card


log = logging.getLogger(__name__)
IMAGE_FILENAME = "classement_personnel.png"
PERIOD_OPTIONS = (
    ("day", "Aujourd'hui"),
    ("week", "Cette semaine"),
    ("month", "Ce mois"),
    ("all", "Global"),
)


async def _resolve_member(bot, guild: discord.Guild, user_id: int):
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.NotFound:
        return await bot.fetch_user(user_id)


async def _load_people(bot, guild, member, stats):
    people = {}
    for row in stats.competitors:
        person = (
            member
            if row.user_id == member.id
            else await _resolve_member(bot, guild, row.user_id)
        )
        people[row.user_id] = {
            "name": getattr(person, "display_name", person.name),
            "member": person,
        }
    people.setdefault(
        member.id,
        {
            "name": getattr(member, "display_name", member.name),
            "member": member,
        },
    )
    return people


class RankPeriodSelect(discord.ui.Select):
    def __init__(self, parent: "RankView"):
        options = [
            discord.SelectOption(
                label=label,
                value=value,
                default=value == parent.period,
            )
            for value, label in PERIOD_OPTIONS
        ]
        super().__init__(
            placeholder="Période du classement",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="rank:period",
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.change(interaction, period=self.values[0])


class RankButton(discord.ui.Button):
    def __init__(self, parent: "RankView", action: str, label: str):
        super().__init__(
            label=label,
            style=THEME.profile_button_style,
            custom_id=f"rank:{action}",
        )
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        page = {
            "objectives": "objectives",
            "evolution": "evolution",
            "back": "main",
            "refresh": self.parent_view.page,
        }[self.action]
        await self.parent_view.change(interaction, page=page)


class RankView(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        guild_id: int,
        owner_id: int,
        member: discord.Member | discord.User,
        period: str,
        page: str,
        stats,
        people: dict,
        image: discord.File,
        lock: asyncio.Lock | None = None,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.member = member
        self.period = period
        self.page = page
        self.stats = stats
        self.people = people
        self.image = image
        self.lock = lock or asyncio.Lock()

        panel = container()
        panel.add_item(
            discord.ui.TextDisplay(
                f"## Classement personnel\n"
                f"-# Profil de {getattr(member, 'display_name', member.name)}"
            )
        )
        panel.add_item(
            discord.ui.MediaGallery(
                discord.MediaGalleryItem(f"attachment://{IMAGE_FILENAME}")
            )
        )
        panel.add_item(discord.ui.ActionRow(RankPeriodSelect(self)))
        if page == "main":
            panel.add_item(
                discord.ui.ActionRow(
                    RankButton(self, "refresh", "Actualiser"),
                    RankButton(self, "objectives", "Objectifs"),
                    RankButton(self, "evolution", "Évolution"),
                )
            )
        else:
            panel.add_item(discord.ui.ActionRow(RankButton(self, "back", "Retour")))
        self.add_item(panel)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Utilisez votre propre commande `'rank` pour contrôler ce panneau.",
                ephemeral=True,
            )
            return False
        if interaction.guild_id != self.guild_id:
            await interaction.response.send_message(
                "Ce classement n'est plus disponible dans ce serveur.",
                ephemeral=True,
            )
            return False
        return True

    async def change(
        self,
        interaction: discord.Interaction,
        *,
        period: str | None = None,
        page: str | None = None,
    ) -> None:
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer()
        async with self.lock:
            if self.is_finished():
                await interaction.followup.send(
                    "Ce panneau a expiré. Utilisez à nouveau `'rank`.",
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
                member = await _resolve_member(self.bot, guild, self.member.id)
                selected_period = period or self.period
                selected_page = page or self.page
                stats = await load_rank_data(
                    self.bot.db,
                    self.guild_id,
                    member.id,
                    selected_period,
                )
                people = (
                    await _load_people(self.bot, guild, member, stats)
                    if selected_page == "main"
                    else {}
                )
                image_data = await generate_rank_card(
                    member,
                    stats,
                    people,
                    selected_period,
                    view=selected_page,
                    is_self=member.id == self.owner_id,
                )
                updated = RankView(
                    self.bot,
                    self.guild_id,
                    self.owner_id,
                    member,
                    selected_period,
                    selected_page,
                    stats,
                    people,
                    discord.File(image_data, filename=IMAGE_FILENAME),
                    self.lock,
                )
                updated.message = interaction.message
                await interaction.edit_original_response(
                    view=updated,
                    attachments=[updated.image],
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                self.stop()
            except (discord.HTTPException, aiosqlite.Error, OSError, ValueError):
                log.exception("Impossible d'actualiser le classement personnel.")
                await interaction.followup.send(
                    "Le classement n'a pas pu être actualisé. Réessayez plus tard.",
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
            log.exception("Impossible de désactiver le classement expiré.")


async def create_rank_view(
    bot,
    guild: discord.Guild,
    owner_id: int,
    member: discord.Member | discord.User,
    period: str,
):
    stats = await load_rank_data(bot.db, guild.id, member.id, period)
    people = await _load_people(bot, guild, member, stats)
    image_data = await generate_rank_card(
        member,
        stats,
        people,
        period,
        is_self=member.id == owner_id,
    )
    return RankView(
        bot,
        guild.id,
        owner_id,
        member,
        period,
        "main",
        stats,
        people,
        discord.File(image_data, filename=IMAGE_FILENAME),
    )
