from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from database.database import Database
from services.profile_stats import load_profile_stats


@pytest.mark.asyncio
async def test_profile_stats_include_active_session_and_configured_tiers(tmp_path: Path):
    db = Database(tmp_path / "profile.db")
    await db.connect()
    await db.migrate()
    guild_id, user_id = 100, 200
    now = datetime.now(timezone.utc)
    joined = now - timedelta(minutes=10)
    closed_start = now - timedelta(hours=1)
    closed_end = now - timedelta(minutes=10)

    await db.execute(
        """INSERT INTO voice_sessions(guild_id,user_id,channel_id,joined_at,left_at)
           VALUES (?,?,?,?,?)""",
        (guild_id, user_id, 300, closed_start.isoformat(), closed_end.isoformat()),
    )
    await db.execute(
        """INSERT INTO member_stats
           (guild_id,user_id,display_name,total_seconds,session_count,longest_session,camera_seconds,stream_seconds)
           VALUES (?,?,?,?,?,?,?,?)""",
        (guild_id, user_id, "Test", 3600, 2, 3000, 30, 60),
    )
    await db.execute(
        """INSERT INTO active_sessions
           (guild_id,user_id,channel_id,joined_at,camera_since)
           VALUES (?,?,?,?,?)""",
        (guild_id, user_id, 300, joined.isoformat(), (now - timedelta(minutes=2)).isoformat()),
    )
    await db.execute(
        "INSERT INTO tier_rewards(guild_id,threshold_seconds,enabled) VALUES (?,?,1)",
        (guild_id, 5000),
    )

    try:
        stats = await load_profile_stats(
            db,
            SimpleNamespace(id=guild_id),
            SimpleNamespace(
                id=user_id,
                voice=SimpleNamespace(channel=object()),
            ),
        )
    finally:
        await db.close()

    assert 4200 <= stats.total_seconds <= 4202
    assert stats.session_count == 3
    assert stats.longest_session_seconds >= 600
    assert stats.camera_seconds >= 150
    assert 3600 <= stats.today_seconds <= 3602
    assert stats.activity[-1].is_today
    assert 3600 <= stats.activity[-1].seconds <= 3602
    assert stats.next_tier_seconds == 5000
    assert stats.position == 1
    assert stats.in_voice
