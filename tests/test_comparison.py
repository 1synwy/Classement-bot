from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from database.database import Database
from services.comparison_stats import ComparisonStats, load_comparison_stats
from utils.comparison_image_generator import (
    ComparisonPerson,
    _format_exact_duration,
    bar_proportions,
    bar_segment_widths,
    comparison_score,
    generate_comparison_image,
)
from views.comparison_view import ComparisonView, IMAGE_FILENAME


@pytest.mark.asyncio
async def test_comparison_stats_include_active_session_and_period_data(tmp_path: Path):
    db = Database(tmp_path / "comparison.db")
    await db.connect()
    await db.migrate()
    now = datetime.now(timezone.utc)
    left_id, right_id = 201, 202
    await db.execute(
        """INSERT INTO voice_sessions(guild_id,user_id,channel_id,joined_at,left_at)
           VALUES (?,?,?,?,?)""",
        (100, left_id, 300, (now - timedelta(hours=1)).isoformat(), (now - timedelta(minutes=30)).isoformat()),
    )
    await db.execute(
        """INSERT INTO voice_sessions(guild_id,user_id,channel_id,joined_at,left_at)
           VALUES (?,?,?,?,?)""",
        (100, right_id, 300, (now - timedelta(minutes=40)).isoformat(), (now - timedelta(minutes=10)).isoformat()),
    )
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session,camera_seconds,stream_seconds)
           VALUES (?,?,?,?,?,?,?,?)""",
        (100, left_id, "Left", 3600, 1, 1800, 120, 60),
    )
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session)
           VALUES (?,?,?,?,?,?)""",
        (100, right_id, "Right", 1800, 1, 1800),
    )
    await db.execute(
        """INSERT INTO active_sessions
           (guild_id,user_id,channel_id,joined_at,camera_since)
           VALUES (?,?,?,?,?)""",
        (100, left_id, 300, (now - timedelta(minutes=10)).isoformat(), (now - timedelta(minutes=2)).isoformat()),
    )

    try:
        stats = await load_comparison_stats(db, 100, (left_id, right_id), "week")
    finally:
        await db.close()

    assert stats[left_id].selected_sessions == 2
    assert stats[right_id].selected_sessions == 1
    assert stats[left_id].selected_seconds >= 2399
    assert stats[right_id].selected_seconds >= 1799
    assert stats[left_id].global_rank == 1
    assert stats[right_id].global_rank == 2
    assert stats[left_id].camera_seconds >= 239
    assert len(stats[left_id].activity) == 7
    assert stats[left_id].activity[-1].is_today


@pytest.mark.asyncio
async def test_comparison_card_is_rendered_at_expected_size():
    left = SimpleNamespace(
        id=1, name="joueur_a", display_name="Joueur A", display_avatar=None, voice=None
    )
    right = SimpleNamespace(
        id=2, name="joueur_b", display_name="Joueur B", display_avatar=None, voice=None
    )

    stats = await _empty_stats()
    card = await generate_comparison_image(
        ComparisonPerson(left, stats[1], stats[1].activity),
        ComparisonPerson(right, stats[2], stats[2].activity),
        "all",
    )
    image = Image.open(card)

    assert image.size == (1600, 1180)
    assert image.mode == "RGB"
    filtered_card = await generate_comparison_image(
        ComparisonPerson(left, stats[1], stats[1].activity),
        ComparisonPerson(right, stats[2], stats[2].activity),
        "day",
    )
    assert Image.open(filtered_card).size == (1600, 820)


async def _empty_stats():
    class EmptyDatabase:
        async def fetchall(self, query, params=()):
            return []

    return await load_comparison_stats(EmptyDatabase(), 100, (1, 2), "all")


def test_comparison_view_uses_v2_gallery_and_neutral_controls():
    view = ComparisonView(
        SimpleNamespace(),
        1,
        2,
        SimpleNamespace(id=3, name="one", display_name="One"),
        SimpleNamespace(id=4, name="two", display_name="Two"),
        image=discord.File(BytesIO(b"image"), filename=IMAGE_FILENAME),
    )
    payload = view.to_components()[0]

    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    assert payload["components"][0]["type"] == discord.ComponentType.media_gallery.value
    rows = payload["components"][1:]
    assert rows[0]["components"][0]["type"] == discord.ComponentType.string_select.value
    assert rows[1]["components"][0]["type"] == discord.ComponentType.user_select.value
    assert [button["label"] for button in rows[2]["components"]] == [
        "Actualiser", "Inverser", "Activité"
    ]
    assert all(
        button["style"] == discord.ButtonStyle.secondary.value
        for button in rows[2]["components"]
    )


def _stats_for_score(**overrides) -> ComparisonStats:
    values = {
        "total_seconds": 0,
        "today_seconds": 0,
        "week_seconds": 0,
        "month_seconds": 0,
        "session_count": 0,
        "longest_session_seconds": 0,
        "average_session_seconds": 0,
        "camera_seconds": 0,
        "stream_seconds": 0,
        "global_rank": None,
        "selected_seconds": 0,
        "selected_sessions": 0,
        "selected_longest_seconds": 0,
        "selected_average_seconds": 0,
        "activity": (),
    }
    values.update(overrides)
    return ComparisonStats(**values)


def test_comparison_score_excludes_global_rank_and_ties():
    left = _stats_for_score(
        total_seconds=100,
        today_seconds=100,
        week_seconds=100,
        month_seconds=100,
        session_count=100,
        longest_session_seconds=100,
        average_session_seconds=100,
        camera_seconds=100,
        stream_seconds=100,
        global_rank=99,
    )
    right = _stats_for_score(global_rank=1)

    assert comparison_score(left, right) == (9, 0)
    assert comparison_score(left, left) == (0, 0)
    assert bar_proportions(75, 25) == (0.75, 0.25)
    assert bar_proportions(0, 0) == (0.0, 0.0)
    left_width, right_width, gap = bar_segment_widths(75, 25, 100, 8)
    assert left_width / right_width == 3
    assert left_width + right_width + gap == 100
    assert bar_segment_widths(100, 0, 100, 8) == (100, 0, 0)
    assert _format_exact_duration(32 * 3600 + 18 * 60 + 12) == "32h 18m 12s"


def test_filtered_score_uses_selected_period_metrics_only():
    left = _stats_for_score(
        total_seconds=10000,
        camera_seconds=10000,
        selected_seconds=60,
        selected_sessions=1,
        selected_longest_seconds=60,
        selected_average_seconds=60,
    )
    right = _stats_for_score(
        selected_seconds=120,
        selected_sessions=2,
        selected_longest_seconds=120,
        selected_average_seconds=60,
    )

    assert comparison_score(left, right, "day") == (0, 3)


def test_comparison_selection_view_provides_a_user_select():
    view = ComparisonView(
        SimpleNamespace(),
        1,
        2,
        SimpleNamespace(id=3, name="one", display_name="One"),
    )
    payload = view.to_components()[0]

    assert payload["components"][0]["type"] == discord.ComponentType.text_display.value
    assert payload["components"][1]["components"][0]["type"] == discord.ComponentType.user_select.value
