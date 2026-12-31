from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from services.periods import period_bounds, period_key, utc_now


PARIS = ZoneInfo("Europe/Paris")
RANK_PERIODS = ("day", "week", "month", "all")
SNAPSHOT_LIMIT = 10


async def rankings(
    db,
    guild_id: int,
    periods: tuple[str, ...] = RANK_PERIODS,
    now: datetime | None = None,
) -> dict[str, list[tuple[int, int]]]:
    now = (now or utc_now()).astimezone(timezone.utc)
    ranges = {period: period_bounds(period, now) for period in periods}
    rows = await db.fetchall(
        "SELECT user_id,joined_at,left_at,channel_id FROM voice_sessions WHERE guild_id=?",
        (guild_id,),
    )
    totals: dict[str, dict[int, int]] = {
        period: defaultdict(int) for period in periods
    }
    for row in rows:
        joined = datetime.fromisoformat(row["joined_at"])
        left = datetime.fromisoformat(row["left_at"]) if row["left_at"] else now
        for period, (start, end) in ranges.items():
            overlap = session_overlap(joined, left, start, end)
            if overlap:
                totals[period][row["user_id"]] += overlap

    active = await db.fetchall(
        "SELECT user_id,joined_at FROM active_sessions WHERE guild_id=?", (guild_id,)
    )
    for row in active:
        joined = datetime.fromisoformat(row["joined_at"])
        for period, (start, end) in ranges.items():
            overlap = session_overlap(joined, now, start, end)
            if overlap:
                totals[period][row["user_id"]] += overlap
    return {
        period: sorted(period_totals.items(), key=lambda item: (-item[1], item[0]))
        for period, period_totals in totals.items()
    }


async def ranking(db, guild_id: int, period: str) -> list[tuple[int, int]]:
    return (await rankings(db, guild_id, (period,)))[period]


async def capture_daily_snapshots(
    db,
    guild_id: int,
    now: datetime | None = None,
) -> None:
    now = (now or utc_now()).astimezone(timezone.utc)
    local_now = now.astimezone(PARIS)
    snapshot_date = local_now.date().isoformat()
    keys = {period: period_key(period, now) for period in RANK_PERIODS}
    existing = await db.fetchall(
        """SELECT period FROM rank_snapshot_runs
           WHERE guild_id=? AND snapshot_date=?""",
        (guild_id, snapshot_date),
    )
    existing_periods = {row["period"] for row in existing}
    missing = tuple(period for period in RANK_PERIODS if period not in existing_periods)
    if not missing:
        return

    ranked = await rankings(db, guild_id, missing, now)
    async with db.transaction() as connection:
        for period in missing:
            cursor = await connection.execute(
                """INSERT OR IGNORE INTO rank_snapshot_runs
                   (guild_id,period,period_key,snapshot_date,captured_at)
                   VALUES (?,?,?,?,?)""",
                (guild_id, period, keys[period], snapshot_date, now.isoformat()),
            )
            if cursor.rowcount == 0:
                await cursor.close()
                continue
            await cursor.close()
            rows = ranked[period]
            snapshot_rows = rows[:SNAPSHOT_LIMIT]
            if snapshot_rows:
                await connection.executemany(
                    """INSERT OR IGNORE INTO leaderboard_snapshot
                       (guild_id,period,user_id,seconds,snapshot_at,period_key)
                       VALUES (?,?,?,?,?,?)""",
                    [
                        (guild_id, period, user_id, seconds, now.isoformat(), keys[period])
                        for user_id, seconds in snapshot_rows
                    ],
                )


def session_overlap(joined: datetime, left: datetime | None, start: datetime, end: datetime) -> int:
    if joined.tzinfo is None:
        from datetime import timezone
        joined = joined.replace(tzinfo=timezone.utc)
    if left is None:
        left = utc_now()
    if left.tzinfo is None:
        from datetime import timezone
        left = left.replace(tzinfo=timezone.utc)
    actual_start = max(joined, start)
    actual_end = min(left, end)
    return max(0, int((actual_end - actual_start).total_seconds()))
