from datetime import datetime, timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from cogs.leaderboard import LeaderboardCog, _administrator_or_owner
from cogs.commands_help import help_command_count
from ui.help_view import HelpLayout
from views.leaderboard_view import (
    LeaderboardButton,
    LeaderboardPeriodSelect,
    LeaderboardView,
)


def _sample_view(*, static: bool) -> LeaderboardView:
    rows = [(user_id, user_id * 3600) for user_id in range(1, 14)]
    names = {user_id: f"Member {user_id}" for user_id in range(1, 14)}
    guild = cast(
        discord.Guild, SimpleNamespace(id=987, icon=None)
    )
    return LeaderboardView(
        SimpleNamespace(),
        guild,
        "week",
        rows,
        names,
        permanent=True,
        static=static,
        now=datetime(2026, 12, 31, 12, tzinfo=timezone.utc),
    )


def test_permanent_lb_is_static_and_shows_only_ten_of_all_ranked_members() -> None:
    view = _sample_view(static=True)
    children = list(view.walk_children())
    displays = [
        child.content
        for child in children
        if isinstance(child, discord.ui.TextDisplay)
    ]
    rendered = "\n".join(displays)

    assert not any(
        isinstance(child, (discord.ui.Button, discord.ui.Select))
        for child in children
    )
    assert "**Participants** `13`" in rendered
    assert "**Temps cumulé** `91h 0m`" in rendered
    assert "`01` **Member 1**" in rendered
    assert "`10` Member 10" in rendered
    assert "`11` " not in rendered
    assert "`12` " not in rendered


def test_top_view_keeps_its_period_select_and_buttons() -> None:
    children = list(_sample_view(static=False).walk_children())

    assert any(isinstance(child, LeaderboardPeriodSelect) for child in children)
    assert any(isinstance(child, LeaderboardButton) for child in children)


def test_lb_group_exposes_admin_commands_and_period_subcommands() -> None:
    commands = LeaderboardCog.lb.all_commands

    assert {"day", "week", "month", "all", "remove", "refresh"} <= set(commands)
    assert _administrator_or_owner in LeaderboardCog.lb.checks
    assert all(
        _administrator_or_owner in command.checks
        for command in commands.values()
    )
    assert help_command_count({"lb", "custom"}, False, True) == 2


@pytest.mark.asyncio
async def test_lb_permission_check_allows_owner_and_fails_closed() -> None:
    owner_check = AsyncMock(side_effect=[True, False])
    context = SimpleNamespace(
        guild=object(),
        author=SimpleNamespace(id=42),
        bot=SimpleNamespace(is_owner=owner_check),
    )

    assert await _administrator_or_owner(context)
    assert not await _administrator_or_owner(context)
    assert owner_check.await_count == 2


def test_non_admin_bot_owner_sees_lb_in_administration_help() -> None:
    view = HelpLayout(
        SimpleNamespace(),
        owner_id=42,
        is_admin=False,
        is_owner=True,
        category="administration",
    )
    content = "\n".join(
        child.content
        for child in view.walk_children()
        if isinstance(child, discord.ui.TextDisplay)
    )

    assert "`'lb [#salon] [day|week|month|all]`" in content
    assert "`'custom`" in content


@pytest.mark.asyncio
async def test_deleted_permanent_message_is_recreated_once_then_edited(monkeypatch) -> None:
    class FakeDatabase:
        row = {
            "leaderboard_channel_id": 123,
            "leaderboard_message_id": 456,
            "leaderboard_period": "week",
            "leaderboard_show_icon": 1,
        }

        async def fetchone(self, sql: str, parameters: tuple[int]):
            assert "guild_config" in sql
            assert parameters == (987,)
            return self.row.copy()

        async def execute(self, sql: str, parameters: tuple[int, int]):
            assert "leaderboard_message_id=?" in sql
            assert parameters[1] == 987
            self.row["leaderboard_message_id"] = parameters[0]

    database = FakeDatabase()
    message = Mock(spec=discord.Message)
    message.id = 789
    message.edit = AsyncMock(return_value=message)
    channel = Mock(spec=discord.TextChannel)
    channel.id = 123
    missing = discord.NotFound(
        SimpleNamespace(status=404, reason="Not Found", headers={}),
        "message disappeared",
    )
    lookup_count = 0

    async def fetch_message(message_id: int):
        nonlocal lookup_count
        lookup_count += 1
        if lookup_count == 1:
            assert message_id == 456
            raise missing
        assert message_id == 789
        return message

    channel.fetch_message = AsyncMock(side_effect=fetch_message)
    channel.send = AsyncMock(return_value=message)
    monkeypatch.setattr(
        "cogs.leaderboard.ranking", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        "cogs.leaderboard.build_leaderboard_view",
        AsyncMock(return_value=SimpleNamespace(message=None)),
    )

    cog = object.__new__(LeaderboardCog)
    cog.bot = SimpleNamespace(db=database)
    cog._guild_locks = {}
    guild = SimpleNamespace(
        id=987,
        get_channel=lambda channel_id: channel if channel_id == 123 else None,
    )

    assert await cog.refresh_guild(guild)
    assert await cog.refresh_guild(guild)

    channel.send.assert_awaited_once()
    message.edit.assert_awaited_once()
    assert database.row["leaderboard_message_id"] == 789
