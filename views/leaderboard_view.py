import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiosqlite
import discord

from services.periods import period_bounds
from services.ranking import ranking
from ui.components import container
from ui.theme import THEME


log = logging.getLogger(__name__)
PARIS = ZoneInfo("Europe/Paris")
PAGE_SIZE = 10
PERIOD_OPTIONS = (
    ("day", "Classement journalier", "Activité vocale de la journée."),
    ("week", "Classement hebdomadaire", "Activité vocale depuis lundi."),
    ("month", "Classement mensuel", "Activité vocale depuis le début du mois."),
    ("all", "Classement global", "Activité vocale depuis le début du suivi."),
)
PERIOD_LABELS = {
    "day": "journalier",
    "week": "hebdomadaire",
    "month": "mensuel",
    "all": "global",
}
MONTHS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)
PODIUM_EMOJI_PREFIXES = {"first": "", "second": "", "third": ""}
STATIC_TITLE_EMOJI = "<:Podium:1588348811712139324>"
STATIC_PODIUM_EMOJIS = (
    "<:Medal1:1588349254689100000>",
    "<:Medal2:1588349293067243533>",
    "<:Medal3:1588349328718700614>",
)
REFRESH_COOLDOWN = 5.0
_refresh_lock = asyncio.Lock()
_refresh_times: dict[tuple[int, int], float] = {}


def _escape_name(name: str) -> str:
    normalized = " ".join(name.split())
    if len(normalized) > 80:
        normalized = f"{normalized[:77]}..."
    return discord.utils.escape_markdown(normalized, as_needed=False).replace("`", "\\`")


def _format_duration(seconds: int, *, exact: bool = True) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    hours_label = f"{hours:,}".replace(",", " ")
    if exact:
        return f"{hours_label}h {minutes:02d}m {secs:02d}s"
    if hours:
        return f"{hours_label}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def _format_duration_words(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    for value, singular, plural in (
        (hours, "heure", "heures"),
        (minutes, "minute", "minutes"),
        (seconds, "seconde", "secondes"),
    ):
        if value:
            parts.append(f"{value} {singular if value == 1 else plural}")
    if not parts:
        return "0 seconde"
    if len(parts) == 1:
        return parts[0]
    return f"{', '.join(parts[:-1])} et {parts[-1]}"


def _period_title(period: str) -> str:
    return {
        "day": "Journalier",
        "week": "Hebdomadaire",
        "month": "Mensuel",
        "all": "Global",
    }[period]


def _date_label(period: str, now: datetime) -> str:
    local_now = now.astimezone(PARIS)
    if period == "all":
        return "Depuis le début du suivi"
    if period == "month":
        return f"{MONTHS[local_now.month - 1].capitalize()} {local_now.year}"
    if period == "day":
        return f"{local_now.day} {MONTHS[local_now.month - 1]} {local_now.year}"

    start, end = period_bounds("week", now)
    start_local = start.astimezone(PARIS)
    end_local = (end - timedelta(days=1)).astimezone(PARIS)
    return (
        f"Du {start_local.day} {MONTHS[start_local.month - 1]} {start_local.year} "
        f"au {end_local.day} {MONTHS[end_local.month - 1]} {end_local.year}"
    )


def _next_reset_timestamp(period: str, now: datetime) -> int | None:
    if period == "all":
        return None
    _, end = period_bounds(period, now)
    return int(end.timestamp())


def _message_page(message: discord.Message | None) -> int | None:
    if message is None:
        return None
    pending = list(message.components)
    while pending:
        component = pending.pop()
        label = getattr(component, "label", None)
        if isinstance(label, str) and "/" in label:
            current, _, _ = label.partition("/")
            try:
                return max(0, int(current.strip()) - 1)
            except ValueError:
                pass
        pending.extend(getattr(component, "children", ()) or ())
        pending.extend(getattr(component, "components", ()) or ())
    return None


async def _display_names(bot, guild: discord.Guild, user_ids: list[int]) -> dict[int, str]:
    unique_ids = tuple(dict.fromkeys(user_ids))
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    stored_rows = await bot.db.fetchall(
        f"""SELECT user_id,display_name FROM member_stats
            WHERE guild_id=? AND user_id IN ({placeholders})""",
        (guild.id, *unique_ids),
    )
    stored_names = {
        row["user_id"]: row["display_name"]
        for row in stored_rows
        if row["display_name"]
    }
    names = {}
    for user_id in unique_ids:
        member = guild.get_member(user_id)
        cached_user = bot.get_user(user_id)
        raw_name = (
            member.display_name
            if member is not None
            else stored_names.get(user_id)
            or getattr(cached_user, "name", None)
            or "Membre indisponible"
        )
        names[user_id] = _escape_name(raw_name)
    return names


async def _refresh_retry_after(guild_id: int, user_id: int) -> float:
    now = time.monotonic()
    key = (guild_id, user_id)
    async with _refresh_lock:
        last_used = _refresh_times.get(key)
        if last_used is not None and now - last_used < REFRESH_COOLDOWN:
            return REFRESH_COOLDOWN - (now - last_used)
        _refresh_times[key] = now
        if len(_refresh_times) > 5000:
            cutoff = now - REFRESH_COOLDOWN
            for old_key, used_at in tuple(_refresh_times.items()):
                if used_at < cutoff:
                    _refresh_times.pop(old_key, None)
        return 0.0


class LeaderboardPeriodSelect(discord.ui.Select):
    def __init__(self, parent: "LeaderboardView"):
        options = [
            discord.SelectOption(
                label=label,
                value=value,
                description=description,
                default=value == parent.period,
            )
            for value, label, description in PERIOD_OPTIONS
        ]
        super().__init__(
            placeholder="Choisir une période",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="voice_leaderboard:period",
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.change(interaction, period=self.values[0])


class LeaderboardButton(discord.ui.Button):
    def __init__(
        self,
        parent: "LeaderboardView",
        action: str,
        label: str,
        *,
        disabled: bool = False,
    ):
        super().__init__(
            label=label,
            style=discord.ButtonStyle.secondary,
            disabled=disabled,
            custom_id=f"voice_leaderboard:{action}",
        )
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.action == "me":
            await self.parent_view.show_personal_rank(interaction)
        elif self.action == "refresh":
            await self.parent_view.refresh(interaction)
        else:
            delta = -1 if self.action == "prev" else 1
            if self.parent_view.permanent and self.parent_view.guild is None:
                await self.parent_view.change(interaction, page_delta=delta)
            else:
                await self.parent_view.change(interaction, page_delta=delta)


class LeaderboardPageIndicator(discord.ui.Button):
    def __init__(self, page: int, page_count: int):
        super().__init__(
            label=f"{page + 1} / {page_count}",
            style=discord.ButtonStyle.secondary,
            disabled=True,
            custom_id="voice_leaderboard:page",
        )

    async def callback(self, _interaction: discord.Interaction) -> None:
        return


class LeaderboardView(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        guild: discord.Guild | None = None,
        period: str = "week",
        rows: list[tuple[int, int]] | None = None,
        names: dict[int, str] | None = None,
        page: int = 0,
        *,
        owner_id: int | None = None,
        permanent: bool = False,
        static: bool = False,
        show_server_icon: bool = True,
        register_all: bool = False,
        lock: asyncio.Lock | None = None,
        now: datetime | None = None,
    ):
        super().__init__(timeout=None if permanent else 300)
        self.bot = bot
        self.guild = guild
        self.guild_id = guild.id if guild else None
        self.period = period if period in PERIOD_LABELS else "week"
        self.rows = rows or []
        self.names = names or {}
        self.page = max(0, page)
        self.owner_id = owner_id
        self.permanent = permanent
        self.static = static
        self.show_server_icon = show_server_icon
        self.lock = lock or asyncio.Lock()
        self.now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        self.page_count = max(1, (len(self.rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        if register_all and self.guild is None:
            self.page_count = 2
        self.page = min(self.page, self.page_count - 1)
        self._build()

    def _name(self, user_id: int) -> str:
        return self.names.get(user_id, "Membre indisponible")

    def _entry_line(self, index: int, row: tuple[int, int], *, podium: bool) -> str:
        user_id, seconds = row
        position = f"`{index:02d}`"
        name = self._name(user_id)
        if podium:
            marker = PODIUM_EMOJI_PREFIXES[("first", "second", "third")[index - 1]]
            name = f"**{marker}{name}**"
        return f"{position} {name} · `{_format_duration(seconds)}`"

    def _build(self) -> None:
        panel = container()
        if self.static:
            self._build_static(panel)
            self.add_item(panel)
            return

        if self.rows:
            summary = (
                "## Classement vocal\n"
                f"-# {_date_label(self.period, self.now)}\n\n"
                f"**Participants** `{len(self.rows)}`  "
                f"**Temps cumulé** "
                f"`{_format_duration(sum(seconds for _, seconds in self.rows), exact=False)}`"
            )
        else:
            summary = (
                "## Classement vocal\n"
                f"-# Classement {PERIOD_LABELS[self.period]}"
            )
        icon_url = (
            self.guild.icon.url
            if self.guild and self.show_server_icon and self.guild.icon
            else None
        )
        if icon_url:
            panel.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(summary),
                    accessory=discord.ui.Thumbnail(icon_url),
                )
            )
        else:
            panel.add_item(discord.ui.TextDisplay(summary))

        if not self.rows:
            panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
            panel.add_item(
                discord.ui.TextDisplay(
                    "Aucune activité enregistrée pour cette période.\n\n"
                    "Rejoignez un salon vocal pour apparaître dans le classement."
                )
            )
        else:
            first_page = self.page == 0
            if first_page:
                podium = self.rows[:3]
                panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
                panel.add_item(
                    discord.ui.TextDisplay(
                        "**Podium**\n"
                        + "\n".join(
                            self._entry_line(index, row, podium=True)
                            for index, row in enumerate(podium, start=1)
                        )
                    )
                )
                remaining = self.rows[3:PAGE_SIZE]
                if remaining:
                    panel.add_item(
                        discord.ui.Separator(spacing=THEME.separator_spacing)
                    )
                    panel.add_item(
                        discord.ui.TextDisplay(
                            "**Classement**\n"
                            + "\n".join(
                                self._entry_line(index, row, podium=False)
                                for index, row in enumerate(remaining, start=4)
                            )
                        )
                    )
            else:
                start = self.page * PAGE_SIZE
                current_page = self.rows[start:start + PAGE_SIZE]
                panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
                panel.add_item(
                    discord.ui.TextDisplay(
                        "**Classement**\n"
                        + "\n".join(
                            self._entry_line(index, row, podium=False)
                            for index, row in enumerate(
                                current_page, start=start + 1
                            )
                        )
                    )
                )

        reset_timestamp = _next_reset_timestamp(self.period, self.now)
        footer_items = []
        if reset_timestamp is not None:
            footer_items.append(
                f"-# Prochaine réinitialisation <t:{reset_timestamp}:R>"
            )
        footer_items.append(
            f"-# Dernière actualisation <t:{int(self.now.timestamp())}:R>"
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(discord.ui.TextDisplay("\n".join(footer_items)))
        if not self.static:
            panel.add_item(discord.ui.ActionRow(LeaderboardPeriodSelect(self)))
            if self.page_count > 1 or (self.permanent and self.guild is None):
                panel.add_item(
                    discord.ui.ActionRow(
                        LeaderboardButton(
                            self, "prev", "Précédent", disabled=self.page == 0
                        ),
                        LeaderboardPageIndicator(self.page, self.page_count),
                        LeaderboardButton(
                            self,
                            "next",
                            "Suivant",
                            disabled=self.page == self.page_count - 1,
                        ),
                    )
                )
            panel.add_item(
                discord.ui.ActionRow(
                    LeaderboardButton(self, "me", "Mon classement"),
                    LeaderboardButton(self, "refresh", "Actualiser"),
                )
            )
        self.add_item(panel)

    def _build_static(self, panel: discord.ui.Container) -> None:
        count = len(self.rows)
        panel.add_item(
            discord.ui.TextDisplay(
                f"## {STATIC_TITLE_EMOJI} Classement vocal\n"
                f"**{_period_title(self.period)}** ・ `{count} "
                f"{'participant' if count == 1 else 'participants'}`"
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))

        for position, (user_id, seconds) in enumerate(self.rows[:3], start=1):
            member = self.guild.get_member(user_id) if self.guild else None
            cached_user = self.bot.get_user(user_id)
            avatar_url = (
                member.display_avatar.url
                if member is not None
                else cached_user.display_avatar.url
                if cached_user is not None
                else f"https://cdn.discordapp.com/embed/avatars/{(user_id >> 22) % 6}.png"
            )
            panel.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"`{position:02d}` "
                        f"{STATIC_PODIUM_EMOJIS[position - 1]} **<@{user_id}>**\n"
                        f"-# ⤷ {_format_duration_words(seconds)}"
                    ),
                    accessory=discord.ui.Thumbnail(avatar_url),
                )
            )

        remaining = self.rows[3:PAGE_SIZE]
        if remaining:
            panel.add_item(
                discord.ui.Separator(spacing=THEME.separator_spacing)
            )
            panel.add_item(
                discord.ui.TextDisplay(
                    "\n".join(
                        f"`{position:02d}` <@{user_id}> ⤷ "
                        f"`{_format_duration(seconds)}`"
                        for position, (user_id, seconds) in enumerate(
                            remaining, start=4
                        )
                    )
                )
            )

        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        information = [
            f"**Informations**\n"
            f"⤷ Temps cumulé : "
            f"`{_format_duration(sum(seconds for _, seconds in self.rows), exact=False)}`"
        ]
        reset_timestamp = _next_reset_timestamp(self.period, self.now)
        if reset_timestamp is not None:
            information.append(
                f"⤷ Réinitialisation : <t:{reset_timestamp}:R>"
            )
        information.extend(
            (
                f"⤷ Actualisation : <t:{int(self.now.timestamp())}:R>",
                "",
                "-# Utilisez `'rank` pour consulter votre position.",
            )
        )
        panel.add_item(discord.ui.TextDisplay("\n".join(information)))

    async def _configured_options(self, guild_id: int) -> tuple[str, bool]:
        row = await self.bot.db.fetchone(
            """SELECT leaderboard_period,leaderboard_show_icon
               FROM guild_config WHERE guild_id=?""",
            (guild_id,),
        )
        if row is None:
            return self.period, self.show_server_icon
        period = row["leaderboard_period"] or "week"
        return period, bool(row["leaderboard_show_icon"])

    async def change(
        self,
        interaction: discord.Interaction,
        *,
        period: str | None = None,
        page: int | None = None,
        page_delta: int | None = None,
        refresh: bool = False,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Ce classement est uniquement disponible dans un serveur.",
                ephemeral=True,
            )
            return
        if refresh:
            retry_after = await _refresh_retry_after(
                guild.id, interaction.user.id
            )
            if retry_after:
                await interaction.response.send_message(
                    f"Attendez `{retry_after:.1f}s` avant une autre actualisation.",
                    ephemeral=True,
                )
                return
        is_ephemeral_copy = (
            self.permanent
            or self.owner_id is None
            or interaction.user.id != self.owner_id
        )
        try:
            if is_ephemeral_copy:
                await interaction.response.defer(ephemeral=True, thinking=True)
            else:
                await interaction.response.defer()
            lock = self.lock if not is_ephemeral_copy else asyncio.Lock()
            async with lock:
                base_period, show_icon = (
                    await self._configured_options(guild.id)
                    if self.permanent
                    else (self.period, self.show_server_icon)
                )
                selected_period = period or base_period
                rows = await ranking(self.bot.db, guild.id, selected_period)
                current_page = self.page
                if self.permanent and self.guild is None:
                    current_page = _message_page(interaction.message) or 0
                selected_page = (
                    0
                    if period is not None
                    else current_page + page_delta
                    if page_delta is not None
                    else current_page
                    if page is None
                    else page
                )
                view = await build_leaderboard_view(
                    self.bot,
                    guild,
                    selected_period,
                    rows,
                    selected_page,
                    owner_id=interaction.user.id if is_ephemeral_copy else self.owner_id,
                    permanent=False,
                    show_server_icon=show_icon,
                    lock=asyncio.Lock(),
                )
                message = await interaction.edit_original_response(
                    view=view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                view.message = message
                if not is_ephemeral_copy:
                    self.period = selected_period
                    self.rows = rows
                    self.names = view.names
                    self.page = view.page
                    self.page_count = view.page_count
                    self.show_server_icon = show_icon
                    self.stop()
        except (aiosqlite.Error, discord.HTTPException, ValueError):
            log.exception("Impossible d'actualiser le classement vocal.")
            await interaction.followup.send(
                "Le classement n'a pas pu être actualisé. Réessayez plus tard.",
                ephemeral=True,
            )

    async def refresh(self, interaction: discord.Interaction) -> None:
        await self.change(interaction, refresh=True)

    async def show_personal_rank(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Ce classement est uniquement disponible dans un serveur.",
                ephemeral=True,
            )
            return
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            period = self.period
            if self.permanent:
                period, _ = await self._configured_options(guild.id)
            rows = await ranking(self.bot.db, guild.id, period)
            position = next(
                (
                    index
                    for index, (user_id, _) in enumerate(rows, start=1)
                    if user_id == interaction.user.id
                ),
                None,
            )
            view = await build_personal_rank_view(
                self.bot, guild, period, rows, position
            )
            message = await interaction.edit_original_response(
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            view.message = message
        except (aiosqlite.Error, discord.HTTPException, ValueError):
            log.exception("Impossible d'afficher le classement personnel.")
            await interaction.followup.send(
                "Le classement personnel n'a pas pu être affiché.",
                ephemeral=True,
            )

    async def on_timeout(self) -> None:
        if self.permanent:
            return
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


class PersonalRankView(discord.ui.LayoutView):
    def __init__(self, period: str, content: str):
        super().__init__(timeout=300)
        panel = container()
        panel.add_item(
            discord.ui.TextDisplay(
                f"## Votre position\n-# Classement {PERIOD_LABELS[period]}"
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(discord.ui.TextDisplay(content))
        self.add_item(panel)


async def build_leaderboard_view(
    bot,
    guild: discord.Guild,
    period: str,
    rows: list[tuple[int, int]],
    page: int = 0,
    *,
    owner_id: int | None = None,
    permanent: bool = False,
    static: bool = False,
    show_server_icon: bool = True,
    lock: asyncio.Lock | None = None,
) -> LeaderboardView:
    page_count = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page_count - 1, page))
    start = page * PAGE_SIZE
    visible_rows = rows[start:start + PAGE_SIZE]
    names = await _display_names(
        bot, guild, [user_id for user_id, _ in visible_rows]
    )
    return LeaderboardView(
        bot,
        guild,
        period,
        rows,
        names,
        page,
        owner_id=owner_id,
        permanent=permanent,
        static=static,
        show_server_icon=show_server_icon,
        lock=lock,
    )


async def build_personal_rank_view(
    bot,
    guild: discord.Guild,
    period: str,
    rows: list[tuple[int, int]],
    position: int | None,
) -> PersonalRankView:
    if position is None:
        content = (
            "Aucune activité enregistrée pour cette période.\n\n"
            "Rejoignez un salon vocal pour apparaître dans le classement."
        )
        return PersonalRankView(period, content)

    seconds = rows[position - 1][1]
    details = [
        f"**Position** `#{position} sur {len(rows)}`",
        f"**Temps vocal** `{_format_duration(seconds)}`",
    ]
    if position == 1:
        if len(rows) > 1:
            lead = seconds - rows[1][1]
            if lead:
                details.extend(
                    (
                        "",
                        "**Avance sur le deuxième**",
                        f"`{_format_duration(lead)}`",
                    )
                )
            else:
                details.extend(("", "À égalité avec le deuxième."))
        else:
            details.extend(("", "Vous êtes actuellement premier."))
    else:
        rival_id, rival_seconds = rows[position - 2]
        names = await _display_names(bot, guild, [rival_id])
        remaining = max(0, rival_seconds - seconds + 1)
        place = position - 1
        place_label = {
            1: "première",
            2: "deuxième",
            3: "troisième",
            4: "quatrième",
            5: "cinquième",
        }.get(place, f"{place}e")
        details.extend(
            (
                "",
                "**Prochaine position**",
                f"{names[rival_id]} · `{_format_duration(rival_seconds)}`",
                "",
                f"Il vous manque **`{_format_duration(remaining)}`** "
                f"pour atteindre la {place_label} place.",
            )
        )
    return PersonalRankView(period, "\n".join(details))
