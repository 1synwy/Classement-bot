from types import SimpleNamespace

import discord
import pytest
from discord.ext import commands

from cogs.commands_help import (
    additional_admin_command_count,
    available_commands,
    help_command_count,
)
from ui.help_view import HelpLayout


@pytest.fixture
def bot_stub():
    return SimpleNamespace(user=None)


def category_options(view):
    select = next(
        item for item in view.walk_children()
        if getattr(item, "custom_id", None) == "help:category"
    )
    return {option.value for option in select.options}


def test_home_layout_is_compact_monochrome_v2(bot_stub):
    view = HelpLayout(
        bot_stub, 123, False,
        requester_name="Nas", command_count=10,
    )
    serialized = view.to_components()

    assert serialized[0]["type"] == 17
    assert category_options(view) == {"statistics", "leaderboards", "close"}
    assert "Demandé par Nas" in str(serialized)
    assert "**Commandes** `10`" in str(serialized)
    assert "**Catégories** `2`" in str(serialized)
    assert serialized[0]["accent_color"] is None
    assert all(item["type"] != 9 for item in serialized[0]["components"])
    assert "\u2014" not in str(serialized)
    assert all(
        not isinstance(item, discord.ui.Button)
        for item in view.walk_children()
    )


def test_admin_home_shows_dynamic_extra_commands(bot_stub):
    view = HelpLayout(
        bot_stub, 123, True,
        requester_name="Nas", command_count=21, additional_admin_count=8,
    )
    content = str(view.to_components())

    assert category_options(view) == {
        "statistics", "leaderboards", "administration", "close"
    }
    assert "**Catégories** `3`" in content
    assert "`+8`" in content
    assert "type': 14" in content


def test_admin_commands_are_explained_on_one_page(bot_stub):
    view = HelpLayout(bot_stub, 123, True, category="administration")
    content = str(view.to_components())

    assert "`'resetall`" in content
    assert "`'setleaderboard #salon`" in content
    assert content.count("type': 14") == 3
    assert all(
        not isinstance(item, discord.ui.Button)
        for item in view.walk_children()
    )


def test_banner_is_optional_and_has_no_placeholder(monkeypatch, tmp_path):
    from ui import theme

    banner_path = tmp_path / "help.png"
    monkeypatch.setattr(
        theme,
        "THEME",
        SimpleNamespace(
            separator_spacing=discord.SeparatorSpacing.small,
            banner_path=banner_path,
        ),
    )
    view_without_banner = HelpLayout(SimpleNamespace(user=None), 1, False)
    assert all(item["type"] != _gallery_type() for item in view_without_banner.to_components()[0]["components"])

    banner_path.write_bytes(b"test")
    view_with_banner = HelpLayout(
        SimpleNamespace(user=None), 1, True, category="administration"
    )
    assert view_with_banner.to_components()[0]["components"][0]["type"] == _gallery_type()
    assert len(view_with_banner.to_components()[0]["components"]) <= 10
    upload = view_with_banner.banner_upload()
    assert upload.filename == "help.png"
    upload.close()


def _gallery_type() -> int:
    return discord.ComponentType.media_gallery.value


@pytest.mark.asyncio
async def test_timeout_disables_select(bot_stub):
    view = HelpLayout(bot_stub, 123, False)

    class FakeMessage:
        view = None

        async def edit(self, **kwargs):
            self.view = kwargs["view"]

    message = FakeMessage()
    view.message = message
    await view.on_timeout()

    assert message.view is view
    assert all(
        item.disabled
        for item in view.walk_children()
        if hasattr(item, "disabled")
    )


@pytest.mark.asyncio
async def test_help_counts_use_available_commands_and_admin_extras():
    class FakeCommand:
        def __init__(self, name, available=True):
            self.name = name
            self.hidden = False
            self.available = available

        async def can_run(self, ctx):
            if not self.available:
                raise commands.CheckFailure("not available")
            return True

    bot = SimpleNamespace(commands=[
        FakeCommand("help"),
        FakeCommand("voc"),
        FakeCommand("top"),
        FakeCommand("config", available=False),
        FakeCommand("setleaderboard"),
        FakeCommand("addleaderboardtime"),
    ])
    available = await available_commands(bot, object())

    assert help_command_count(available, is_admin=False) == 6
    assert help_command_count(available, is_admin=True) == 8
    assert additional_admin_command_count(available) == 2
