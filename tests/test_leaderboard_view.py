import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from views.leaderboard_view import (
    LeaderboardView,
    _escape_name,
    _format_duration,
    _message_page,
    build_personal_rank_view,
)


def _view(rows, page=0, period="week", names=None):
    guild = SimpleNamespace(id=123, icon=None)
    return LeaderboardView(
        SimpleNamespace(),
        guild,
        period,
        rows,
        names or {user_id: f"Joueur {user_id}" for user_id, _ in rows},
        page,
        now=datetime(2027, 1, 3, 12, tzinfo=timezone.utc),
    )


def _payload(view):
    return view.to_components()[0]


def _texts(payload):
    return [
        component["content"]
        for component in payload["components"]
        if component["type"] == discord.ComponentType.text_display.value
    ]


def _buttons(payload):
    return [
        button
        for component in payload["components"]
        if component["type"] == discord.ComponentType.action_row.value
        for button in component["components"]
        if button["type"] == discord.ComponentType.button.value
    ]


@pytest.mark.parametrize("count", [0, 1, 2, 3, 5, 10])
def test_first_page_has_compact_podium_and_hides_unneeded_pagination(count):
    rows = [(user_id, user_id * 3600) for user_id in range(1, count + 1)]
    payload = _payload(_view(rows))
    text = "\n".join(_texts(payload))

    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    assert "**Participants**" not in text if count == 0 else "`%s`" % count in text
    assert ("**Podium**" in text) == bool(count)
    assert ("**Classement**\n" in text) == (count > 3)
    assert all(button["style"] == discord.ButtonStyle.secondary.value for button in _buttons(payload))
    assert not any(button["label"].endswith(" / 1") for button in _buttons(payload))
    assert not any(button["label"] in {"Précédent", "Suivant"} for button in _buttons(payload))

    if count == 5:
        podium = next(value for value in _texts(payload) if value.startswith("**Podium**"))
        ranking = next(value for value in _texts(payload) if value.startswith("**Classement**"))
        assert podium.count("\n") == 3
        assert ranking.count("\n") == 2
        assert "`15h 0m`" in text


def test_pagination_uses_ten_entries_and_second_page_starts_at_eleven():
    rows = [(user_id, user_id * 1000) for user_id in range(1, 26)]
    first = _payload(_view(rows))
    second_view = _view(rows, page=1)
    second = _payload(second_view)

    first_text = "\n".join(_texts(first))
    second_text = "\n".join(_texts(second))
    assert first_text.count("`") >= 20
    assert "`10`" in first_text
    assert "`11`" not in first_text
    assert "**Podium**" not in second_text
    assert "`11`" in second_text
    assert "`20`" in second_text
    assert "`21`" not in second_text
    assert second_view.page == 1
    assert second_view.page_count == 3
    assert {button["label"] for button in _buttons(second)} >= {
        "Précédent", "2 / 3", "Suivant"
    }
    second_buttons = {button["label"]: button for button in _buttons(second)}
    assert second_buttons["Précédent"]["disabled"] is False
    assert second_buttons["Suivant"]["disabled"] is False

    first_buttons = {button["label"]: button for button in _buttons(first)}
    assert first_buttons["Précédent"]["disabled"] is True

    last_buttons = {
        button["label"]: button for button in _buttons(_payload(_view(rows, page=2)))
    }
    assert last_buttons["Suivant"]["disabled"] is True


def test_empty_global_state_has_no_reset_and_unicode_names_are_safe():
    empty = _payload(_view([], period="all"))
    empty_text = "\n".join(_texts(empty))
    assert "Classement global" in empty_text
    assert "Aucune activité enregistrée" in empty_text
    assert "Prochaine réinitialisation" not in empty_text
    assert "#00" not in empty_text

    unicode_view = _view(
        [(1, 36_000_000)],
        names={1: _escape_name("*中文 日本語 한국어*")},
    )
    unicode_text = "\n".join(_texts(_payload(unicode_view)))
    assert r"\*中文 日本語 한국어\*" in unicode_text
    assert _format_duration(10_000 * 3600 + 62) == "10 000h 01m 02s"


def test_weekly_header_uses_paris_monday_to_sunday_dates():
    text = "\n".join(_texts(_payload(_view([(1, 1)]))))
    assert "Du 28 décembre 2026 au 3 janvier 2027" in text


def test_icon_thumbnail_is_optional_and_permanent_view_is_persistent():
    guild = SimpleNamespace(
        id=123,
        icon=SimpleNamespace(url="https://example.invalid/server.png"),
    )
    with_icon = LeaderboardView(
        SimpleNamespace(),
        guild,
        "week",
        [(1, 10)],
        {1: "Joueur"},
        permanent=True,
    )
    without_icon = LeaderboardView(
        SimpleNamespace(),
        guild,
        "week",
        [(1, 10)],
        {1: "Joueur"},
        permanent=True,
        show_server_icon=False,
    )
    assert with_icon.to_components()[0]["components"][0]["type"] == (
        discord.ComponentType.section.value
    )
    assert without_icon.to_components()[0]["components"][0]["type"] == (
        discord.ComponentType.text_display.value
    )
    assert with_icon.timeout is None
    assert with_icon.is_persistent()


def test_persistent_pagination_can_recover_page_from_message_components():
    message = SimpleNamespace(
        components=[
            SimpleNamespace(
                components=[SimpleNamespace(label="3 / 5")]
            )
        ]
    )
    assert _message_page(message) == 2
    assert _message_page(None) is None


class _FakeDatabase:
    async def fetchall(self, _query, parameters):
        user_ids = parameters[1:]
        return [
            {"user_id": user_id, "display_name": f"Joueur {user_id}"}
            for user_id in user_ids
        ]


@pytest.mark.asyncio
async def test_personal_rank_handles_equal_scores_and_one_member():
    guild = SimpleNamespace(id=123, get_member=lambda _user_id: None)
    bot = SimpleNamespace(db=_FakeDatabase(), get_user=lambda _user_id: None)
    tied = await build_personal_rank_view(
        bot,
        guild,
        "week",
        [(1, 3600), (2, 3600)],
        2,
    )
    tied_text = "\n".join(_texts(_payload(tied)))
    assert "**Position** `#2 sur 2`" in tied_text
    assert "`0h 00m 01s`" in tied_text
    assert "Joueur 1" in tied_text

    tied_for_first = await build_personal_rank_view(
        bot,
        guild,
        "week",
        [(1, 3600), (2, 3600)],
        1,
    )
    first_tie_text = "\n".join(_texts(_payload(tied_for_first)))
    assert "À égalité avec le deuxième." in first_tie_text
    assert "Avance sur le deuxième" not in first_tie_text

    first = await build_personal_rank_view(
        bot,
        guild,
        "all",
        [(1, 3600)],
        1,
    )
    first_text = "\n".join(_texts(_payload(first)))
    assert "Vous êtes actuellement premier." in first_text
    assert "sur 1" in first_text
    assert "Prochaine position" not in first_text

    unranked = await build_personal_rank_view(
        bot, guild, "day", [], None
    )
    unranked_text = "\n".join(_texts(_payload(unranked)))
    assert "Aucune activité enregistrée" in unranked_text
    assert "Rejoignez un salon vocal" in unranked_text


@pytest.mark.asyncio
async def test_concurrent_owner_page_clicks_advance_from_latest_page(monkeypatch):
    rows = [(user_id, 10_000 - user_id) for user_id in range(1, 26)]

    async def get_ranking(_db, _guild_id, _period):
        return rows

    monkeypatch.setattr("views.leaderboard_view.ranking", get_ranking)

    class FakeDatabase:
        async def fetchall(self, _query, _parameters):
            return []

        async def fetchone(self, _query, _parameters):
            return {"leaderboard_period": "week", "leaderboard_show_icon": 1}

    class FakeResponse:
        def __init__(self):
            self.defer_options = None

        async def defer(self, **_kwargs):
            self.defer_options = _kwargs
            return None

    class FakeInteraction:
        def __init__(self, guild):
            self.guild = guild
            self.user = SimpleNamespace(id=7)
            self.response = FakeResponse()
            self.followup = SimpleNamespace(send=lambda **_kwargs: None)
            self.message = SimpleNamespace(components=[])
            self.pages = []

        async def edit_original_response(self, *, view, **_kwargs):
            self.pages.append(view.page)
            return SimpleNamespace()

    guild = SimpleNamespace(
        id=123,
        icon=None,
        get_member=lambda user_id: SimpleNamespace(display_name=f"Joueur {user_id}"),
    )
    bot = SimpleNamespace(db=FakeDatabase(), get_user=lambda _user_id: None)
    view = LeaderboardView(
        bot,
        guild,
        "week",
        rows,
        {user_id: f"Joueur {user_id}" for user_id, _ in rows},
        owner_id=7,
    )
    interactions = [FakeInteraction(guild), FakeInteraction(guild)]

    await asyncio.gather(
        *(view.change(interaction, page_delta=1) for interaction in interactions)
    )

    assert view.page == 2
    assert sorted(page for interaction in interactions for page in interaction.pages) == [1, 2]

    permanent_view = LeaderboardView(
        bot,
        guild,
        "week",
        rows,
        {user_id: f"Joueur {user_id}" for user_id, _ in rows},
        permanent=True,
    )
    permanent_interactions = [FakeInteraction(guild), FakeInteraction(guild)]
    await asyncio.gather(
        *(
            permanent_view.change(interaction, page_delta=1)
            for interaction in permanent_interactions
        )
    )
    assert permanent_view.page == 0
    assert all(
        interaction.response.defer_options == {"ephemeral": True, "thinking": True}
        for interaction in permanent_interactions
    )
