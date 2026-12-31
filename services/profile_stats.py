import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services.ranking import ranking, session_overlap


PARIS = ZoneInfo("Europe/Paris")
WEEKDAY_LABELS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")


@dataclass(frozen=True)
class ActivityPoint:
    label: str
    seconds: int
    is_today: bool


@dataclass(frozen=True)
class ProfileStats:
    total_seconds: int
    today_seconds: int
    week_seconds: int
    month_seconds: int
    camera_seconds: int
    stream_seconds: int
    session_count: int
    longest_session_seconds: int
    average_session_seconds: int
    activity: tuple[ActivityPoint, ...]
    next_tier_seconds: int | None
    last_tier_seconds: int | None
    position: int | None
    in_voice: bool


def _rank_seconds(rows: list[tuple[int, int]], user_id: int) -> int:
    return next((seconds for ranked_user, seconds in rows if ranked_user == user_id), 0)


async def daily_activity(
    db,
    guild_id: int,
    user_id: int,
    now: datetime | None = None,
) -> tuple[ActivityPoint, ...]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local_now = now.astimezone(PARIS)
    today = local_now.date()
    first_day = today - timedelta(days=6)
    start_local = datetime.combine(first_day, datetime.min.time(), tzinfo=PARIS)
    end_local = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=PARIS)
    range_start = start_local.astimezone(timezone.utc)
    range_end = end_local.astimezone(timezone.utc)

    sessions = await db.fetchall(
        """SELECT joined_at,left_at FROM voice_sessions
           WHERE guild_id=? AND user_id=? AND joined_at<?
             AND (left_at IS NULL OR left_at>?)""",
        (guild_id, user_id, range_end.isoformat(), range_start.isoformat()),
    )
    active = await db.fetchall(
        "SELECT joined_at FROM active_sessions WHERE guild_id=? AND user_id=?",
        (guild_id, user_id),
    )
    points = []
    for offset in range(7):
        local_day = first_day + timedelta(days=offset)
        day_start = datetime.combine(local_day, datetime.min.time(), tzinfo=PARIS).astimezone(timezone.utc)
        day_end = datetime.combine(local_day + timedelta(days=1), datetime.min.time(), tzinfo=PARIS).astimezone(timezone.utc)
        seconds = 0
        for session in sessions:
            joined = datetime.fromisoformat(session["joined_at"])
            left = datetime.fromisoformat(session["left_at"]) if session["left_at"] else now
            seconds += session_overlap(joined, left, day_start, day_end)
        for session in active:
            joined = datetime.fromisoformat(session["joined_at"])
            seconds += session_overlap(joined, now, day_start, day_end)
        points.append(
            ActivityPoint(
                label=WEEKDAY_LABELS[local_day.weekday()],
                seconds=seconds,
                is_today=local_day == today,
            )
        )
    return tuple(points)


async def load_profile_stats(db, guild, member) -> ProfileStats:
    row = await db.fetchone(
        "SELECT * FROM member_stats WHERE guild_id=? AND user_id=?",
        (guild.id, member.id),
    )
    stored_total = row["total_seconds"] if row else 0
    stored_sessions = row["session_count"] if row else 0
    longest = row["longest_session"] if row else 0
    camera = row["camera_seconds"] if row else 0
    stream = row["stream_seconds"] if row else 0

    active = await db.fetchone(
        "SELECT * FROM active_sessions WHERE guild_id=? AND user_id=?",
        (guild.id, member.id),
    )
    now = datetime.now(timezone.utc)
    active_seconds = 0
    if active:
        active_seconds = session_overlap(
            datetime.fromisoformat(active["joined_at"]),
            now,
            datetime.min.replace(tzinfo=timezone.utc),
            now,
        )
        longest = max(longest, active_seconds)
        if active["camera_since"]:
            camera += max(
                0,
                int((now - datetime.fromisoformat(active["camera_since"])).total_seconds()),
            )
        if active["stream_since"]:
            stream += max(
                0,
                int((now - datetime.fromisoformat(active["stream_since"])).total_seconds()),
            )

    total = stored_total + active_seconds
    session_count = stored_sessions + int(active is not None)
    average = total // session_count if session_count else 0

    today_rows, week_rows, month_rows, global_rows = await asyncio.gather(
        ranking(db, guild.id, "day"),
        ranking(db, guild.id, "week"),
        ranking(db, guild.id, "month"),
        ranking(db, guild.id, "all"),
    )
    position = next(
        (index for index, (user_id, _) in enumerate(global_rows, start=1) if user_id == member.id),
        None,
    )

    tiers = await db.fetchall(
        """SELECT threshold_seconds FROM tier_rewards
           WHERE guild_id=? AND enabled=1 ORDER BY threshold_seconds""",
        (guild.id,),
    )
    tier_values = [tier["threshold_seconds"] for tier in tiers]
    next_tier = next((threshold for threshold in tier_values if threshold > total), None)
    last_tier = tier_values[-1] if tier_values else None

    return ProfileStats(
        total_seconds=total,
        today_seconds=_rank_seconds(today_rows, member.id),
        week_seconds=_rank_seconds(week_rows, member.id),
        month_seconds=_rank_seconds(month_rows, member.id),
        camera_seconds=camera,
        stream_seconds=stream,
        session_count=session_count,
        longest_session_seconds=longest,
        average_session_seconds=average,
        activity=await daily_activity(db, guild.id, member.id, now),
        next_tier_seconds=next_tier,
        last_tier_seconds=last_tier,
        position=position,
        in_voice=bool(getattr(getattr(member, "voice", None), "channel", None)),
    )
