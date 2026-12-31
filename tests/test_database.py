import asyncio
from pathlib import Path

import pytest

from database.database import Database


@pytest.mark.asyncio
async def test_migration_and_session(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    await db.connect()
    await db.migrate()
    await db.execute(
        "INSERT INTO guild_config(guild_id) VALUES (?)", (123,)
    )
    config = await db.fetchone(
        "SELECT leaderboard_show_icon FROM guild_config WHERE guild_id=?", (123,)
    )
    assert config["leaderboard_show_icon"] == 1
    await db.execute(
        "INSERT INTO member_stats(guild_id,user_id,display_name,total_seconds,session_count) VALUES (?,?,?,?,?)",
        (123, 456, "Test", 3600, 1),
    )
    row = await db.fetchone(
        "SELECT total_seconds FROM member_stats WHERE guild_id=? AND user_id=?", (123, 456)
    )
    assert row["total_seconds"] == 3600
    await db.close()
