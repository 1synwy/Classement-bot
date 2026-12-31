import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import aiosqlite
import discord

from services.records import METRICS, format_record_value
from ui.components import container
from ui.theme import THEME


log = logging.getLogger(__name__)
CATEGORY_LABELS = {
    "general": "Records généraux",
    "activity": "Records d'activité",
    "temporal": "Records temporels",
    "community": "Records communautaires",
}
CATEGORY_DESCRIPTIONS = {
    "general": "Temps vocal, sessions et régularité.",
    "activity": "Caméra et partage d'écran.",
    "temporal": "Performances journalières, hebdomadaires et mensuelles.",
    "community": "Fréquentation et activité collective.",
}
HOME_METRICS = (
    "total_seconds",
    "longest_session_seconds",
    "camera_seconds",
    "stream_seconds",
)
MONTHS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)
PARIS = ZoneInfo("Europe/Paris")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _date_label(value: str | None) -> str:
    if not value:
        return "Date d'obtention inconnue"
    local = _parse_datetime(value).astimezone(PARIS)
    return f"{local.day} {MONTHS[local.month - 1]} {local.year}"


def _datetime_label(value: str | None) -> str:
    if not value:
        return "Date inconnue"
    local = _parse_datetime(value).astimezone(PARIS)
    return f"{local.day} {MONTHS[local.month - 1]} {local.year} à {local:%H:%M}"


def _metric_value(metric, value: int) -> str:
    return format_record_value(value, metric)


def _holder_label(guild: discord.Guild, holder) -> str:
    user_id = holder["user_id"]
    if user_id is not None:
        return f"<@{user_id}>"
    name = discord.utils.escape_markdown(holder["display_name"] or "Membre")
    return f"@{name}"


def _record_text(guild: discord.Guild, entry: dict) -> str:
    metric = entry["metric"]
    holders = entry["holders"]
    if not holders:
        return f"**{metric.label}**\n-# Aucun record établi pour le moment."
    value = holders[0]["value"]
    holder_labels = (
        "Communauté"
        if metric.category == "community"
        else "\n".join(
            [_holder_label(guild, row) for row in holders[:50]]
            + ([f"-# et {len(holders) - 50} autres détenteurs à égalité"] if len(holders) > 50 else [])
        )
    )
    dates = [
        _parse_datetime(row["obtained_at"]).astimezone(timezone.utc)
        for row in holders
        if row["obtained_at"]
    ]
    obtained_at = min(dates).isoformat() if dates else None
    if metric.key.startswith("longest_"):
        date_text = f"Réalisé le {_date_label(obtained_at)}"
    else:
        date_text = f"Record établi le {_date_label(obtained_at)}"
    return (
        f"**{metric.label}**\n{holder_labels}\n"
        f"`{_metric_value(metric, value)}`\n-# {date_text}"
    )


class RecordCategorySelect(discord.ui.Select):
    def __init__(self, parent: "RecordHallView"):
        options = [
            discord.SelectOption(label="Accueil", value="home"),
            *[
                discord.SelectOption(
                    label=CATEGORY_LABELS[key],
                    value=key,
                    description=CATEGORY_DESCRIPTIONS[key],
                )
                for key in CATEGORY_LABELS
            ],
        ]
        super().__init__(
            placeholder="Choisir une catégorie",
            min_values=1,
            max_values=1,
            options=options,
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.change_category(interaction, self.values[0])


class RecordHallButton(discord.ui.Button):
    def __init__(self, parent: "RecordHallView", action: str, label: str):
        super().__init__(label=label, style=discord.ButtonStyle.secondary)
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.action == "me":
            await self.parent_view.show_personal(interaction)
        elif self.action == "history":
            await self.parent_view.show_history(interaction)
        elif self.action == "refresh":
            await self.parent_view.refresh(interaction)
        elif self.action == "home":
            await self.parent_view.change_category(interaction, "home")


class RecordHistoryButton(discord.ui.Button):
    def __init__(self, parent: "RecordHallView", direction: int, disabled: bool):
        super().__init__(
            label="Précédent" if direction < 0 else "Suivant",
            style=discord.ButtonStyle.secondary,
            disabled=disabled,
        )
        self.parent_view = parent
        self.direction = direction

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.change_history_page(
            interaction, self.parent_view.page + self.direction
        )


class RecordHallView(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        guild: discord.Guild,
        owner_id: int,
        board: dict,
        *,
        category: str = "home",
        page: int = 0,
        message=None,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id
        self.board = board
        self.category = category
        self.page = page
        self.message = message
        self._lock = board.get("_interaction_lock")
        if self._lock is None:
            self._lock = asyncio.Lock()
            board["_interaction_lock"] = self._lock

        panel = container()
        panel.add_item(
            discord.ui.TextDisplay(
                "## Hall of Fame\n"
                "-# Découvrez les performances les plus remarquables du serveur.\n\n"
                f"**Records** `{board['established']}`  "
                f"**Détenteurs** `{board['holders']}`\n"
                f"**{('Historique' if category == 'history' else 'Accueil' if category == 'home' else CATEGORY_LABELS[category])}**"
            )
        )

        if category == "history":
            self._add_history(panel)
        else:
            metric_keys = (
                HOME_METRICS if category == "home"
                else tuple(metric.key for metric in METRICS if metric.category == category)
            )
            for index, key in enumerate(metric_keys):
                entry = board["records"][key]
                if category == "home":
                    record_section = discord.ui.Section(
                        discord.ui.TextDisplay(_record_text(guild, entry)),
                        accessory=discord.ui.Thumbnail(
                            self._avatar_url(entry["holders"])
                        ),
                    )
                    panel.add_item(record_section)
                else:
                    panel.add_item(
                        discord.ui.TextDisplay(_record_text(guild, entry))
                    )
                if index < len(metric_keys) - 1:
                    panel.add_item(
                        discord.ui.Separator(spacing=THEME.separator_spacing)
                    )

        panel.add_item(
            discord.ui.ActionRow(RecordCategorySelect(self))
        )
        actions = [
            RecordHallButton(self, "me", "Mes records"),
            RecordHallButton(self, "history", "Historique"),
            RecordHallButton(self, "refresh", "Actualiser"),
        ]
        if category == "history":
            panel.add_item(
                discord.ui.ActionRow(
                    actions[0],
                    RecordHallButton(self, "home", "Accueil"),
                    actions[2],
                )
            )
            total = board["history_total"]
            page_count = max(1, (total + 4) // 5)
            panel.add_item(
                discord.ui.ActionRow(
                    RecordHistoryButton(self, -1, page <= 0),
                    RecordHistoryButton(self, 1, page >= page_count - 1),
                )
            )
        else:
            panel.add_item(discord.ui.ActionRow(*actions))
        self.add_item(panel)

    def _avatar_url(self, holders) -> str:
        for holder in holders:
            if holder["avatar_url"]:
                return holder["avatar_url"]
        return self.guild.icon.url if self.guild.icon else self.bot.user.display_avatar.url

    def _add_history(self, panel: discord.ui.Container) -> None:
        rows = self.board["history_rows"]
        if not rows:
            panel.add_item(
                discord.ui.TextDisplay("## Historique des records\n-# Aucun changement enregistré.")
            )
            return
        chunks = []
        for row in rows:
            metric = next(item for item in METRICS if item.key == row["metric"])
            timestamp = _date_label(row["changed_at"])
            if metric.category == "community":
                previous = new = "Communauté"
            else:
                previous = (
                    f"<@{row['previous_user_id']}>"
                    if row["previous_user_id"] is not None
                    else "Aucun détenteur"
                )
                new = (
                    f"<@{row['new_user_id']}>"
                    if row["new_user_id"] is not None
                    else discord.utils.escape_markdown(row["new_name"] or "Membre")
                )
            old_value = _metric_value(metric, row["previous_value"])
            new_value = _metric_value(metric, row["new_value"])
            diff = _metric_value(metric, max(0, row["new_value"] - row["previous_value"]))
            chunks.append(
                f"**{timestamp}**\n**{metric.label}**\n"
                f"{previous} -> {new}\n`{old_value}` -> `{new_value}`\n"
                + (
                    "-# Égalité établie"
                    if row["new_value"] == row["previous_value"]
                    else f"-# Amélioration de {diff}"
                )
            )
        panel.add_item(discord.ui.TextDisplay("## Historique des records"))
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(discord.ui.TextDisplay("\n\n".join(chunks)))
        panel.add_item(
            discord.ui.TextDisplay(
                f"-# Page {self.page + 1} sur {max(1, (self.board['history_total'] + 4) // 5)}"
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Seul l'auteur de la commande peut utiliser ce panneau.",
                ephemeral=True,
            )
            return False
        return True

    async def _replace(
        self,
        interaction: discord.Interaction,
        *,
        category: str,
        page: int = 0,
        sync: bool = False,
    ) -> None:
        async with self._lock:
            await interaction.response.defer()
            try:
                if sync:
                    await self.bot.record_service.sync_guild(self.guild)
                board = await self.bot.record_service.get_board(self.guild.id)
                board["_interaction_lock"] = self._lock
                if category == "history":
                    rows, total = await self.bot.record_service.get_history(
                        self.guild.id, page, 5
                    )
                    requested_page = page
                    page = min(page, max(0, (total - 1) // 5))
                    if page != requested_page:
                        rows, total = await self.bot.record_service.get_history(
                            self.guild.id, page, 5
                        )
                    board["history_rows"] = rows
                    board["history_total"] = total
                updated = RecordHallView(
                    self.bot,
                    self.guild,
                    self.owner_id,
                    board,
                    category=category,
                    page=page,
                    message=interaction.message,
                )
                self.stop()
                await interaction.edit_original_response(
                    view=updated,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.HTTPException, aiosqlite.Error, ValueError):
                log.exception("Impossible d'actualiser le Hall of Fame.")
                await interaction.followup.send(
                    "Le Hall of Fame n'a pas pu être actualisé.",
                    ephemeral=True,
                )

    async def change_category(
        self, interaction: discord.Interaction, category: str
    ) -> None:
        await self._replace(interaction, category=category)

    async def refresh(self, interaction: discord.Interaction) -> None:
        await self._replace(
            interaction,
            category=self.category,
            page=self.page,
            sync=True,
        )

    async def show_history(self, interaction: discord.Interaction) -> None:
        await self._replace(interaction, category="history")

    async def change_history_page(
        self, interaction: discord.Interaction, page: int
    ) -> None:
        await self._replace(interaction, category="history", page=max(0, page))

    async def show_personal(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            personal = await self.bot.record_service.get_personal(
                self.guild.id, interaction.user.id
            )
            board = await self.bot.record_service.get_board(self.guild.id)
            view = PersonalRecordsView(
                interaction.user.display_name,
                personal,
                board["records"],
            )
            await interaction.edit_original_response(view=view)
        except (discord.HTTPException, aiosqlite.Error, ValueError):
            log.exception("Impossible d'afficher les records personnels.")
            await interaction.followup.send(
                "Les records personnels n'ont pas pu être chargés.",
                ephemeral=True,
            )

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        if self.message is None:
            return
        try:
            await self.message.edit(view=self)
        except discord.NotFound:
            pass
        except discord.HTTPException:
            log.exception("Impossible de désactiver le Hall of Fame expiré.")


class PersonalRecordsView(discord.ui.LayoutView):
    def __init__(
        self,
        display_name: str,
        personal: dict,
        records: dict,
        *,
        title: str = "Mes records",
    ):
        super().__init__(timeout=300)
        held_count = len(personal["held"])
        lines = [
            f"## {title}",
            f"-# Performances personnelles de {discord.utils.escape_markdown(display_name)}",
            "",
            f"**Records détenus** `{held_count}`",
            f"**Records remportés par le passé** `{personal['past_wins']}`",
        ]
        for metric in METRICS:
            own = personal["personal"].get(metric.key)
            server_entry = records[metric.key]["holders"]
            own_value = _metric_value(metric, own["value"]) if own else None
            current_value = (
                _metric_value(metric, server_entry[0]["value"])
                if server_entry else None
            )
            if own_value is None and current_value is None:
                continue
            gap = (
                _metric_value(metric, max(0, server_entry[0]["value"] - own["value"]))
                if own and server_entry else None
            )
            lines.extend(
                [
                    "",
                    f"**{metric.label}**",
                    f"Votre record : `{own_value}`" if own_value else "Votre record : -# Aucune donnée disponible.",
                    f"Record du serveur : `{current_value}`" if current_value else "Record du serveur : -# Aucun record établi.",
                    f"Écart : `{gap}`" if gap is not None else "Écart : -# Non disponible.",
                ]
            )
        if held_count == 0:
            lines.extend(["", "-# Vous ne détenez actuellement aucun record."])

        panel = container()
        panel.add_item(discord.ui.TextDisplay("\n".join(lines)))
        self.add_item(panel)


class RecordAnnouncementView(discord.ui.LayoutView):
    def __init__(self, row):
        super().__init__(timeout=None)
        metric = next(item for item in METRICS if item.key == row["metric"])
        old_value = format_record_value(row["previous_value"], metric)
        new_value = format_record_value(row["new_value"], metric)
        difference = format_record_value(
            max(0, row["new_value"] - row["previous_value"]), metric
        )
        old_holder = (
            f"<@{row['previous_user_id']}>"
            if row["previous_user_id"] is not None
            else (
                "Communauté"
                if metric.category == "community" and row["previous_value"] > 0
                else discord.utils.escape_markdown(row["previous_name"] or "Aucun détenteur")
            )
        )
        new_holder = (
            f"<@{row['new_user_id']}>"
            if row["new_user_id"] is not None
            else discord.utils.escape_markdown(row["new_name"] or "Communauté")
        )
        timestamp = _datetime_label(row["changed_at"])
        panel = container()
        panel.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    "## Nouveau record !\n\n"
                    f"**{new_holder}** vient de battre le record de **{metric.label.lower()}** du serveur."
                ),
                accessory=discord.ui.Thumbnail(
                    row["new_avatar_url"] or "https://cdn.discordapp.com/embed/avatars/0.png"
                ),
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.TextDisplay(
                f"**Ancien détenteur**\n{old_holder} · `{old_value}`\n\n"
                f"**Nouveau détenteur**\n{new_holder} · `{new_value}`\n\n"
                f"**Différence**\n`+{difference}`\n\n"
                f"-# {timestamp}"
            )
        )
        self.add_item(panel)


class RecordAnnouncementChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: "RecordAnnouncementConfigView"):
        super().__init__(
            placeholder="Choisir le salon des annonces",
            min_values=1,
            max_values=1,
            channel_types=[discord.ChannelType.text],
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.set_channel(interaction, self.values[0].id)


class RecordAnnouncementCategoryButton(discord.ui.Button):
    def __init__(self, parent: "RecordAnnouncementConfigView", category: str, enabled: bool):
        super().__init__(
            label=f"{CATEGORY_LABELS[category]} : {'activé' if enabled else 'désactivé'}",
            style=discord.ButtonStyle.secondary,
        )
        self.parent_view = parent
        self.category = category

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.toggle_category(interaction, self.category)


class RecordAnnouncementConfigView(discord.ui.LayoutView):
    def __init__(self, bot, guild: discord.Guild, config):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild = guild
        self.config = config
        panel = container()
        channel_id = config["channel_id"]
        channel = guild.get_channel(channel_id) if channel_id else None
        panel.add_item(
            discord.ui.TextDisplay(
                "## Annonces de records\n"
                f"-# Salon : {channel.mention if channel else 'Non configuré'}"
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.ActionRow(RecordAnnouncementChannelSelect(self))
        )
        categories = tuple(CATEGORY_LABELS)
        for start in range(0, len(categories), 2):
            panel.add_item(
                discord.ui.ActionRow(
                    *[
                        RecordAnnouncementCategoryButton(
                            self, category, bool(config[f"{category}_enabled"])
                        )
                        for category in categories[start:start + 2]
                    ]
                )
            )
        self.add_item(panel)

    async def _authorized(self, interaction: discord.Interaction) -> bool:
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "Permission Administrateur requise.", ephemeral=True
            )
            return False
        return True

    async def set_channel(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        if not await self._authorized(interaction):
            return
        try:
            await self.bot.record_service.set_channel(self.guild.id, channel_id)
            await interaction.response.edit_message(
                view=RecordAnnouncementConfigView(
                    self.bot,
                    self.guild,
                    await self.bot.record_service.announcement_config(self.guild.id),
                )
            )
        except (aiosqlite.Error, discord.HTTPException):
            log.exception("Impossible d'enregistrer le salon des annonces de records.")
            if interaction.response.is_done():
                await interaction.followup.send(
                    "Le salon des annonces n'a pas pu être enregistré.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Le salon des annonces n'a pas pu être enregistré.",
                    ephemeral=True,
                )

    async def toggle_category(
        self, interaction: discord.Interaction, category: str
    ) -> None:
        if not await self._authorized(interaction):
            return
        try:
            await self.bot.record_service.toggle_category(self.guild.id, category)
            await interaction.response.edit_message(
                view=RecordAnnouncementConfigView(
                    self.bot,
                    self.guild,
                    await self.bot.record_service.announcement_config(self.guild.id),
                )
            )
        except (aiosqlite.Error, discord.HTTPException):
            log.exception("Impossible de modifier les annonces de records.")
            if interaction.response.is_done():
                await interaction.followup.send(
                    "Les options d'annonce n'ont pas pu être modifiées.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Les options d'annonce n'ont pas pu être modifiées.",
                    ephemeral=True,
                )
