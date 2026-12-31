import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from cogs.leaderboard import LeaderboardCog
from database.database import Database
from database.migrations import MIGRATIONS
from services.rank_stats import (
    PeriodRank,
    RankData,
    RankSnapshot,
    RankedMember,
    load_rank_data,
)
from services.ranking import capture_daily_snapshots, ranking
from utils.rank_image_generator import _duration_exact, generate_rank_card
from views.rank_view import IMAGE_FILENAME, RankView


@pytest.mark.asyncio
async def test_rank_stats_ties_neighbors_snapshots_and_restart(tmp_path: Path):
    db = Database(tmp_path / "rank.db")
    await db.connect()
    await db.migrate()
    now = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
    scores = ((201, 500), (202, 300), (203, 300), (204, 200), (205, 100))
    for user_id, seconds in scores:
        await db.execute(
            """INSERT INTO voice_sessions
               (guild_id,user_id,joined_at,left_at) VALUES (?,?,?,?)""",
            (
                100,
                user_id,
                (now - timedelta(seconds=seconds + 1)).isoformat(),
                (now - timedelta(seconds=1)).isoformat(),
            ),
        )
    old_snapshot_at = (now - timedelta(days=1)).isoformat()
    for user_id, seconds in ((201, 500), (202, 400), (204, 350), (203, 200), (205, 100)):
        await db.execute(
            """INSERT INTO leaderboard_snapshot
               (guild_id,period,user_id,seconds,snapshot_at,period_key)
               VALUES (?,?,?,?,?,?)""",
            (100, "all", user_id, seconds, old_snapshot_at, "all"),
        )

    stats = await load_rank_data(db, 100, 203, "all", now)
    assert stats.selected_position == 3
    assert stats.selected_seconds == 300
    assert stats.periods["all"].position_change == 1
    assert [item.user_id for item in stats.competitors] == [201, 202, 203, 204, 205]
    assert stats.periods["all"].participants == 5

    await asyncio.gather(
        capture_daily_snapshots(db, 100, now),
        capture_daily_snapshots(db, 100, now + timedelta(seconds=1)),
    )
    await capture_daily_snapshots(db, 100, now + timedelta(hours=1))
    snapshot_count = await db.fetchone(
        "SELECT COUNT(*) AS count FROM leaderboard_snapshot WHERE guild_id=?",
        (100,),
    )
    run_count = await db.fetchone(
        "SELECT COUNT(*) AS count FROM rank_snapshot_runs WHERE guild_id=?",
        (100,),
    )
    assert snapshot_count["count"] == 25
    assert run_count["count"] == 4

    await db.close()
    await db.connect()
    await db.migrate()
    restored = await load_rank_data(db, 100, 203, "all", now + timedelta(hours=1))
    assert restored.selected_position == 3
    assert [item.position for item in restored.evolution["all"]] == [4, 3]
    assert restored.periods["all"].position_change == 0
    await db.close()


@pytest.mark.asyncio
async def test_rank_stats_empty_single_member_and_reset_periods(tmp_path: Path):
    db = Database(tmp_path / "rank_empty.db")
    await db.connect()
    await db.migrate()
    now = datetime(2027, 1, 4, 12, tzinfo=timezone.utc)

    empty = await load_rank_data(db, 101, 999, "all", now)
    assert empty.selected_position is None
    assert empty.periods["all"].participants == 0
    assert empty.competitors == ()

    await db.execute(
        """INSERT INTO voice_sessions
           (guild_id,user_id,joined_at,left_at) VALUES (?,?,?,?)""",
        (101, 301, (now - timedelta(hours=1)).isoformat(), now.isoformat()),
    )
    await db.execute(
        """INSERT INTO leaderboard_snapshot
           (guild_id,period,user_id,seconds,snapshot_at,period_key)
           VALUES (?,?,?,?,?,?)""",
        (
            101,
            "week",
            301,
            100,
            (now - timedelta(days=1)).isoformat(),
            "2026-12-28",
        ),
    )
    single = await load_rank_data(db, 101, 301, "week", now)
    assert single.selected_position == 1
    assert single.periods["week"].participants == 1
    assert len(single.competitors) == 1
    assert single.periods["week"].position_change is None
    assert len(single.evolution["week"]) == 1
    assert single.evolution["week"][0].date == "2027-01-04"
    await db.close()


@pytest.mark.asyncio
async def test_snapshots_keep_only_top_ten_without_limiting_live_ranking(tmp_path: Path):
    db = Database(tmp_path / "rank_top_ten.db")
    await db.connect()
    await db.migrate()
    now = datetime(2027, 1, 4, 12, tzinfo=timezone.utc)
    guild_id = 102
    participant_count = 15

    for user_id in range(1, participant_count + 1):
        seconds = (participant_count - user_id + 1) * 600
        await db.execute(
            """INSERT INTO voice_sessions
               (guild_id,user_id,joined_at,left_at) VALUES (?,?,?,?)""",
            (
                guild_id,
                user_id,
                (now - timedelta(seconds=seconds + 1)).isoformat(),
                (now - timedelta(seconds=1)).isoformat(),
            ),
        )

    await capture_daily_snapshots(db, guild_id, now)
    current_rows = await ranking(db, guild_id, "all")
    assert len(current_rows) == participant_count
    assert current_rows[-1][0] == participant_count

    snapshot_counts = await db.fetchall(
        """SELECT period,COUNT(*) AS count
           FROM leaderboard_snapshot
           WHERE guild_id=?
           GROUP BY period""",
        (guild_id,),
    )
    assert {row["period"]: row["count"] for row in snapshot_counts} == {
        "day": 10,
        "week": 10,
        "month": 10,
        "all": 10,
    }

    rank_data = await load_rank_data(db, guild_id, participant_count, "all", now)
    assert rank_data.selected_position == participant_count
    assert rank_data.periods["all"].participants == participant_count
    assert len(rank_data.evolution["all"]) == 1
    await db.close()


@pytest.mark.asyncio
async def test_migration_trims_existing_snapshots_to_top_ten(tmp_path: Path):
    db = Database(tmp_path / "rank_snapshot_migration.db")
    await db.connect()
    await db.connection.execute(
        "CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY)"
    )
    for version, statements in MIGRATIONS:
        if version >= 7:
            break
        for statement in statements:
            await db.connection.execute(statement)
        await db.connection.execute(
            "INSERT INTO migrations(version) VALUES (?)", (version,)
        )
    await db.connection.commit()

    snapshot_at = "2027-01-04T12:00:00+00:00"
    await db.connection.executemany(
        """INSERT INTO leaderboard_snapshot
           (guild_id,period,user_id,seconds,snapshot_at,period_key)
           VALUES (?,?,?,?,?,?)""",
        [
            (103, "all", user_id, 1000 - user_id, snapshot_at, "all")
            for user_id in range(1, 16)
        ],
    )
    await db.connection.commit()
    await db.migrate()

    remaining = await db.fetchall(
        """SELECT user_id FROM leaderboard_snapshot
           WHERE guild_id=? ORDER BY seconds DESC,user_id ASC""",
        (103,),
    )
    assert [row["user_id"] for row in remaining] == list(range(1, 11))
    await db.close()


def _sample_data(position: int = 3, participants: int = 9, seconds: int = 36_000):
    rows = tuple(
        RankedMember(index, seconds + (position - index) * 600, index)
        for index in range(1, participants + 1)
    )
    periods = {
        key: PeriodRank(
            key,
            "all" if key == "all" else "2027-01-01",
            position,
            participants,
            seconds,
            2,
        )
        for key in ("day", "week", "month", "all")
    }
    return RankData(
        periods=periods,
        selected_rows=rows,
        selected_position=position,
        selected_seconds=seconds,
        competitors=rows[max(0, position - 3):min(participants, position + 2)],
        evolution={
            key: (
                RankSnapshot("2027-01-01", 8),
                RankSnapshot("2027-01-02", 6),
                RankSnapshot("2027-01-03", 4),
            )
            for key in ("day", "week", "month", "all")
        },
    )


def _sample_people(stats, member):
    people = {
        row.user_id: {
            "name": "陳小龍" if row.user_id == member.id else f"Joueur {row.user_id}",
            "member": member,
        }
        for row in stats.competitors
    }
    people[member.id] = {"name": member.display_name, "member": member}
    return people


@pytest.mark.asyncio
async def test_rank_card_renders_main_objectives_and_evolution_at_mobile_size():
    member = SimpleNamespace(
        id=3,
        name="chen",
        display_name="陳小龍",
        display_avatar=None,
        voice=None,
    )
    stats = _sample_data(position=3, participants=9, seconds=36_000_000)
    people = _sample_people(stats, member)

    for page in ("main", "objectives", "evolution"):
        image_file = await generate_rank_card(
            member, stats, people.copy(), "all", view=page
        )
        image = Image.open(image_file)
        assert image.size == (1200, 825)
        assert image.mode == "RGB"
        assert image.resize((600, 413), Image.Resampling.LANCZOS).size == (600, 413)
    assert _duration_exact(2 * 3600 + 20 * 60 + 1) == "2h 20m 01s"


def test_rank_view_uses_components_v2_and_secondary_buttons():
    member = SimpleNamespace(
        id=3,
        name="chen",
        display_name="陳小龍",
        display_avatar=None,
        voice=None,
    )
    stats = _sample_data()
    view = RankView(
        SimpleNamespace(),
        guild_id=100,
        owner_id=3,
        member=member,
        period="all",
        page="main",
        stats=stats,
        people=_sample_people(stats, member),
        image=discord.File(BytesIO(b"image"), filename=IMAGE_FILENAME),
    )
    payload = view.to_components()[0]
    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    assert payload["components"][1]["type"] == discord.ComponentType.media_gallery.value
    rows = payload["components"][2:]
    assert rows[0]["components"][0]["type"] == discord.ComponentType.string_select.value
    assert [button["label"] for button in rows[1]["components"]] == [
        "Actualiser", "Objectifs", "Évolution"
    ]
    assert all(
        button["style"] == discord.ButtonStyle.secondary.value
        for button in rows[1]["components"]
    )


def test_rank_group_exposes_period_and_member_subcommands():
    group = LeaderboardCog.rank
    assert {command.name for command in group.commands} == {
        "me", "day", "week", "month", "all"
    }
    assert group.aliases == []
