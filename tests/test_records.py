from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest

from database.database import Database
from services.records import METRICS, RecordService
from services.voice_tracker import VoiceTracker
from views.records_view import (
    RecordAnnouncementConfigView,
    RecordAnnouncementView,
    RecordHallView,
)


class FakeGuild:
    id = 123
    icon = None
    members_available = True

    def get_member(self, user_id: int):
        if not self.members_available:
            return None
        return SimpleNamespace(
            id=user_id,
            bot=False,
            display_name=f"Member {user_id}",
            display_avatar=SimpleNamespace(url=f"https://example.com/{user_id}.png"),
        )

    def get_channel(self, channel_id: int):
        return None


class FakeBot:
    def __init__(self, db: Database):
        self.db = db
        self.guild = FakeGuild()
        self.user = SimpleNamespace(
            display_avatar=SimpleNamespace(url="https://example.com/bot.png")
        )

    def get_guild(self, guild_id: int):
        return self.guild if guild_id == self.guild.id else None


@pytest.mark.asyncio
async def test_empty_guild_seeds_without_zero_records_or_announcements(tmp_path: Path):
    db = Database(tmp_path / "records-empty.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    try:
        await service.initialize_guild(bot.guild)
        board = await service.get_board(bot.guild.id)
        pending = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements"
        )
    finally:
        await db.close()

    assert len(board["records"]) == 13
    assert board["established"] == 0
    assert board["holders"] == 0
    assert all(not entry["holders"] for entry in board["records"].values())
    assert pending["count"] == 0


@pytest.mark.asyncio
async def test_holder_ties_and_self_improvements_do_not_spam_announcements(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-ties.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    await service.set_channel(bot.guild.id, 456)
    now = datetime.now(timezone.utc)
    try:
        async with db.transaction() as connection:
            await service._record_metric(
                connection, bot.guild.id, "total_seconds", 1, 100, now
            )
        await db.execute("DELETE FROM record_pending_announcements")

        async with db.transaction() as connection:
            await service._record_metric(
                connection, bot.guild.id, "total_seconds", 1, 120, now
            )
        self_history = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_history WHERE guild_id=?",
            (bot.guild.id,),
        )
        self_announcements = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements WHERE guild_id=?",
            (bot.guild.id,),
        )

        async with db.transaction() as connection:
            await service._record_metric(
                connection, bot.guild.id, "total_seconds", 2, 120, now
            )
        tied = await db.fetchall(
            "SELECT user_id,value FROM record_holders WHERE guild_id=? AND metric=?",
            (bot.guild.id, "total_seconds"),
        )
        tie_announcements = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements WHERE guild_id=?",
            (bot.guild.id,),
        )

        async with db.transaction() as connection:
            await service._record_metric(
                connection, bot.guild.id, "total_seconds", 2, 130, now
            )
        async with db.transaction() as connection:
            await service._record_metric(
                connection, bot.guild.id, "total_seconds", 3, 160, now
            )
        final_holders = await db.fetchall(
            "SELECT user_id,value FROM record_holders WHERE guild_id=? AND metric=?",
            (bot.guild.id, "total_seconds"),
        )
        final_announcements = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements WHERE guild_id=?",
            (bot.guild.id,),
        )
        history = await db.fetchall(
            """SELECT previous_user_id,new_user_id,previous_value,new_value
               FROM record_history WHERE guild_id=? ORDER BY id""",
            (bot.guild.id,),
        )
        queued = await db.fetchone(
            """SELECT previous_value,new_value,new_user_id
               FROM record_pending_announcements
               WHERE guild_id=? AND metric='total_seconds'""",
            (bot.guild.id,),
        )
    finally:
        await db.close()

    assert self_history["count"] == 1
    assert self_announcements["count"] == 0
    assert {(row["user_id"], row["value"]) for row in tied} == {(1, 120), (2, 120)}
    assert tie_announcements["count"] == 0
    assert [(row["user_id"], row["value"]) for row in final_holders] == [(3, 160)]
    assert final_announcements["count"] == 1
    assert [(row["previous_user_id"], row["new_user_id"]) for row in history] == [
        (None, 1), (1, 2), (1, 2), (2, 3)
    ]
    assert (queued["previous_value"], queued["new_value"], queued["new_user_id"]) == (
        120, 160, 3
    )


@pytest.mark.asyncio
async def test_longest_performance_date_tracks_self_improvement(tmp_path: Path):
    db = Database(tmp_path / "records-performance-date.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    improved = datetime(2026, 1, 2, tzinfo=timezone.utc)
    try:
        async with db.transaction() as connection:
            await service._record_metric(
                connection,
                bot.guild.id,
                "longest_session_seconds",
                1,
                100,
                first,
                announce=False,
            )
        async with db.transaction() as connection:
            await service._record_metric(
                connection,
                bot.guild.id,
                "longest_session_seconds",
                1,
                200,
                improved,
                announce=False,
            )
        holder = await db.fetchone(
            """SELECT value,obtained_at FROM record_holders
               WHERE guild_id=? AND metric='longest_session_seconds'""",
            (bot.guild.id,),
        )
        history = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_history WHERE guild_id=?",
            (bot.guild.id,),
        )
    finally:
        await db.close()

    assert holder["value"] == 200
    assert holder["obtained_at"] == improved.isoformat()
    assert history["count"] == 1


@pytest.mark.asyncio
async def test_manual_admin_stat_updates_are_silent_and_have_unknown_dates(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-manual.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    await service.set_channel(bot.guild.id, 456)
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session)
           VALUES (?,?,?,?,?,?)""",
        (bot.guild.id, 5, "Admin-adjusted", 9000, 1, 9000),
    )
    try:
        await service.manual_stats_changed(bot.guild.id, 5)
        holder = await db.fetchone(
            """SELECT value,obtained_at FROM record_holders
               WHERE guild_id=? AND metric='total_seconds'""",
            (bot.guild.id,),
        )
        history = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_history WHERE guild_id=?",
            (bot.guild.id,),
        )
        pending = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements WHERE guild_id=?",
            (bot.guild.id,),
        )
    finally:
        await db.close()

    assert holder["value"] == 9000
    assert holder["obtained_at"] is None
    assert history["count"] == 0
    assert pending["count"] == 0


@pytest.mark.asyncio
async def test_disabled_announcement_category_does_not_queue_records(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-disabled-announcements.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    await service.set_channel(bot.guild.id, 456)
    await service.toggle_category(bot.guild.id, "general")
    try:
        async with db.transaction() as connection:
            await service._record_metric(
                connection,
                bot.guild.id,
                "total_seconds",
                1,
                600,
                datetime.now(timezone.utc),
            )
        pending = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements"
        )
        config = await service.announcement_config(bot.guild.id)
    finally:
        await db.close()

    assert config["general_enabled"] == 0
    assert pending["count"] == 0


@pytest.mark.asyncio
async def test_historical_seed_uses_stored_sessions_and_survives_restart(
    tmp_path: Path,
):
    path = tmp_path / "records-history.db"
    db = Database(path)
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    bot.guild.members_available = False
    joined = "2026-01-10T10:00:00+00:00"
    left = "2026-01-10T11:00:00+00:00"
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session)
           VALUES (?,?,?,?,?,?)""",
        (bot.guild.id, 77, "Ancien membre", 3600, 1, 3600),
    )
    await db.execute(
        """INSERT INTO voice_sessions
           (guild_id,user_id,channel_id,joined_at,left_at)
           VALUES (?,?,?,?,?)""",
        (bot.guild.id, 77, 88, joined, left),
    )

    try:
        service = RecordService(bot)
        await service.initialize_guild(bot.guild)
        history = await db.fetchall(
            """SELECT new_name,changed_at FROM record_history
               WHERE guild_id=? AND metric='total_seconds'""",
            (bot.guild.id,),
        )
        pending = await db.fetchone(
            "SELECT COUNT(*) AS count FROM record_pending_announcements"
        )
        await db.close()

        reopened = Database(path)
        await reopened.connect()
        await reopened.migrate()
        board = await RecordService(FakeBot(reopened)).get_board(bot.guild.id)
        holder = board["records"]["total_seconds"]["holders"][0]
    finally:
        if db.connection:
            await db.close()
        if "reopened" in locals():
            await reopened.close()

    assert history[0]["new_name"] == "Ancien membre"
    assert history[0]["changed_at"] == left
    assert pending["count"] == 0
    assert holder["user_id"] == 77
    assert holder["display_name"] == "Ancien membre"


@pytest.mark.asyncio
async def test_temporal_records_finalize_from_real_session_contributions(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-periods.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    service = RecordService(bot)
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session)
           VALUES (?,?,?,?,?,?)""",
        (bot.guild.id, 91, "Test", 8 * 86400, 1, 8 * 86400),
    )
    try:
        await service.session_finished(
            bot.guild.id,
            91,
            "2026-01-26T00:00:00+01:00",
            "2026-02-03T00:00:00+01:00",
            camera_segment=0,
            stream_segment=0,
            announce=False,
        )
        rows = await db.fetchall(
            "SELECT metric,value FROM record_holders WHERE guild_id=?",
            (bot.guild.id,),
        )
        periods = {row["metric"]: row["value"] for row in rows}
    finally:
        await db.close()

    assert periods["daily_seconds"] == 86400
    assert periods["weekly_seconds"] == 7 * 86400
    assert periods["monthly_seconds"] == 6 * 86400


@pytest.mark.asyncio
async def test_voice_stop_keeps_existing_counters_and_records_feature_segments(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-tracker.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    bot.record_service = RecordService(bot)
    joined = datetime.now(timezone.utc) - timedelta(hours=2)
    camera_since = datetime.now(timezone.utc) - timedelta(hours=1)
    stream_since = datetime.now(timezone.utc) - timedelta(minutes=30)
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session,
            camera_seconds,stream_seconds)
           VALUES (?,?,?,?,?,?,?,?)""",
        (bot.guild.id, 91, "Test", 0, 0, 0, 0, 0),
    )
    await db.execute(
        """INSERT INTO active_sessions
           (guild_id,user_id,channel_id,joined_at,camera_since,stream_since,
            camera_segment_max,stream_segment_max,camera_record_since,stream_record_since)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            bot.guild.id, 91, 500, joined.isoformat(), camera_since.isoformat(),
            stream_since.isoformat(), 1800, 0, camera_since.isoformat(),
            stream_since.isoformat(),
        ),
    )

    try:
        await VoiceTracker(bot).stop(bot.guild.id, 91)
        stats = await db.fetchone(
            """SELECT total_seconds,session_count,longest_session,
                      camera_seconds,stream_seconds
               FROM member_stats WHERE guild_id=? AND user_id=?""",
            (bot.guild.id, 91),
        )
        session = await db.fetchone(
            """SELECT camera_seconds,stream_seconds FROM voice_sessions
               WHERE guild_id=? AND user_id=?""",
            (bot.guild.id, 91),
        )
        records = await db.fetchall(
            """SELECT metric,value FROM record_holders
               WHERE guild_id=? AND user_id=?""",
            (bot.guild.id, 91),
        )
    finally:
        await db.close()

    assert 7198 <= stats["total_seconds"] <= 7202
    assert stats["session_count"] == 1
    assert stats["longest_session"] == stats["total_seconds"]
    assert session["camera_seconds"] >= 3598
    assert session["stream_seconds"] >= 1798
    assert stats["camera_seconds"] == session["camera_seconds"]
    assert stats["stream_seconds"] == session["stream_seconds"]
    assert {row["metric"]: row["value"] for row in records}[
        "longest_camera_session_seconds"
    ] >= 3598
    assert {row["metric"]: row["value"] for row in records}[
        "longest_stream_session_seconds"
    ] >= 1798


@pytest.mark.asyncio
async def test_continuous_feature_records_start_at_deployment_for_active_sessions(
    tmp_path: Path,
):
    db = Database(tmp_path / "records-active-feature.db")
    await db.connect()
    await db.migrate()
    bot = FakeBot(db)
    bot.record_service = RecordService(bot)
    joined = datetime.now(timezone.utc) - timedelta(hours=2)
    camera_since = datetime.now(timezone.utc) - timedelta(hours=1)
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session,
            camera_seconds,stream_seconds)
           VALUES (?,?,?,?,?,?,?,?)""",
        (bot.guild.id, 91, "Test", 0, 0, 0, 0, 0),
    )
    await db.execute(
        """INSERT INTO active_sessions
           (guild_id,user_id,channel_id,joined_at,camera_since)
           VALUES (?,?,?,?,?)""",
        (
            bot.guild.id, 91, 500, joined.isoformat(), camera_since.isoformat()
        ),
    )
    member = SimpleNamespace(
        id=91,
        guild=bot.guild,
        voice=SimpleNamespace(
            mute=False,
            self_deaf=False,
            self_video=True,
            self_stream=False,
        ),
    )

    try:
        tracker = VoiceTracker(bot)
        await tracker.update_state_fields(member)
        record_started = datetime.now(timezone.utc) - timedelta(seconds=30)
        await db.execute(
            """UPDATE active_sessions SET camera_record_since=?
               WHERE guild_id=? AND user_id=?""",
            (record_started.isoformat(), bot.guild.id, 91),
        )
        await tracker.stop(bot.guild.id, 91)
        cumulative = await db.fetchone(
            "SELECT camera_seconds FROM member_stats WHERE guild_id=? AND user_id=?",
            (bot.guild.id, 91),
        )
        longest = await db.fetchone(
            """SELECT value FROM record_holders
               WHERE guild_id=? AND metric='longest_camera_session_seconds'""",
            (bot.guild.id,),
        )
    finally:
        await db.close()

    assert cumulative["camera_seconds"] >= 3598
    assert 29 <= longest["value"] < 3600


def test_hall_of_fame_uses_v2_components_and_secondary_buttons():
    guild = FakeGuild()
    bot = SimpleNamespace(
        user=SimpleNamespace(
            display_avatar=SimpleNamespace(url="https://example.com/bot.png")
        )
    )
    records = {
        metric.key: {
            "metric": metric,
            "holders": [
                {
                    "user_id": 321,
                    "value": 3600,
                    "obtained_at": "2026-12-24T12:00:00+00:00",
                    "display_name": "Test",
                    "avatar_url": "https://example.com/member.png",
                }
            ],
            "community_members": [],
        }
        for metric in METRICS
    }
    view = RecordHallView(
        bot,
        guild,
        321,
        {"records": records, "established": 13, "holders": 1},
    )
    payload = view.to_components()[0]

    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    assert sum(
        component["type"] == discord.ComponentType.section.value
        for component in payload["components"]
    ) == 4
    rows = [
        component for component in payload["components"]
        if component["type"] == discord.ComponentType.action_row.value
    ]
    assert len(rows) == 2
    assert [button["label"] for button in rows[-1]["components"]] == [
        "Mes records", "Historique", "Actualiser"
    ]
    assert all(
        button["style"] == discord.ButtonStyle.secondary.value
        for button in rows[-1]["components"]
    )


@pytest.mark.parametrize("category", ["general", "activity", "temporal", "community"])
def test_record_category_pages_fit_components_v2_limits(category: str):
    guild = FakeGuild()
    bot = SimpleNamespace(
        user=SimpleNamespace(
            display_avatar=SimpleNamespace(url="https://example.com/bot.png")
        )
    )
    records = {
        metric.key: {
            "metric": metric,
            "holders": [],
            "community_members": [],
        }
        for metric in METRICS
    }
    view = RecordHallView(
        bot,
        guild,
        321,
        {"records": records, "established": 0, "holders": 0},
        category=category,
    )
    payload = view.to_components()[0]

    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    assert len(payload["components"]) <= 10


def test_record_announcement_and_configuration_are_v2():
    announcement = RecordAnnouncementView(
        {
            "metric": "longest_session_seconds",
            "previous_value": 3600,
            "new_value": 7200,
            "previous_user_id": 12,
            "new_user_id": 34,
            "previous_name": "Ancien",
            "new_name": "Nouveau",
            "new_avatar_url": "https://example.com/member.png",
            "changed_at": "2026-12-24T12:00:00+00:00",
        }
    )
    config = RecordAnnouncementConfigView(
        SimpleNamespace(record_service=None),
        FakeGuild(),
        {
            "channel_id": None,
            "general_enabled": 1,
            "activity_enabled": 1,
            "temporal_enabled": 1,
            "community_enabled": 1,
        },
    )

    announcement_payload = announcement.to_components()[0]
    config_payload = config.to_components()[0]
    assert announcement_payload["type"] == discord.ComponentType.container.value
    assert announcement_payload["accent_color"] is None
    assert config_payload["type"] == discord.ComponentType.container.value
    assert config_payload["accent_color"] is None
