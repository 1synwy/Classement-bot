from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services.profile_stats import ActivityPoint, WEEKDAY_LABELS
from services.periods import period_bounds
from services.ranking import ranking, session_overlap


@dataclass(frozen=True)
class ComparisonStats:
    total_seconds: int
    today_seconds: int
    week_seconds: int
    month_seconds: int
    session_count: int
    longest_session_seconds: int
    average_session_seconds: int
    camera_seconds: int
    stream_seconds: int
    global_rank: int | None
    selected_seconds: int
    selected_sessions: int
    selected_longest_seconds: int
    selected_average_seconds: int
    activity: tuple[ActivityPoint, ...]


async def load_comparison_stats(
    db,
    guild_id: int,
    member_ids: tuple[int, int],
    period: str = "all",
) -> dict[int, ComparisonStats]:
    now = datetime.now(timezone.utc)
    ranges = {
        key: period_bounds(key, now)
        for key in ("day", "week", "month", "all")
    }
    local_today = now.astimezone(ZoneInfo("Europe/Paris")).date()
    first_activity_day = local_today - timedelta(days=6)
    activity_start = datetime.combine(
        first_activity_day,
        datetime.min.time(),
        tzinfo=ZoneInfo("Europe/Paris"),
    ).astimezone(timezone.utc)
    window_start = min(
        activity_start,
        *(ranges[key][0] for key in ("day", "week", "month")),
    )
    activity_ranges = []
    for offset in range(7):
        day = first_activity_day + timedelta(days=offset)
        day_start = datetime.combine(
            day, datetime.min.time(), tzinfo=ZoneInfo("Europe/Paris")
        ).astimezone(timezone.utc)
        day_end = datetime.combine(
            day + timedelta(days=1),
            datetime.min.time(),
            tzinfo=ZoneInfo("Europe/Paris"),
        ).astimezone(timezone.utc)
        activity_ranges.append((day_start, day_end, day == local_today))
    placeholders = ",".join("?" for _ in member_ids)
    params = (guild_id, *member_ids)
    stat_rows = await db.fetchall(
        f"""SELECT user_id,total_seconds,session_count,longest_session,
                   camera_seconds,stream_seconds
            FROM member_stats
            WHERE guild_id=? AND user_id IN ({placeholders})""",
        params,
    )
    session_rows = await db.fetchall(
        f"""SELECT user_id,joined_at,left_at
            FROM voice_sessions
            WHERE guild_id=? AND user_id IN ({placeholders})
              AND joined_at<? AND (left_at IS NULL OR left_at>?)""",
        (*params, now.isoformat(), window_start.isoformat()),
    )
    active_rows = await db.fetchall(
        f"""SELECT user_id,joined_at,camera_since,stream_since
            FROM active_sessions
            WHERE guild_id=? AND user_id IN ({placeholders})""",
        params,
    )
    global_ranks = await ranking(db, guild_id, "all")
    ranks = {
        user_id: index
        for index, (user_id, _) in enumerate(global_ranks, start=1)
        if user_id in member_ids
    }

    stored = {row["user_id"]: row for row in stat_rows}
    sessions_by_user: dict[int, list] = {user_id: [] for user_id in member_ids}
    for row in session_rows:
        sessions_by_user[row["user_id"]].append(row)
    active_by_user = {row["user_id"]: row for row in active_rows}

    results: dict[int, ComparisonStats] = {}
    for user_id in member_ids:
        stat = stored.get(user_id)
        active = active_by_user.get(user_id)
        totals = {key: 0 for key in ("day", "week", "month")}
        counts = {key: 0 for key in totals}
        longest = {key: 0 for key in totals}

        for session in sessions_by_user[user_id]:
            joined = datetime.fromisoformat(session["joined_at"])
            left = datetime.fromisoformat(session["left_at"]) if session["left_at"] else now
            for key in totals:
                seconds = session_overlap(joined, left, *ranges[key])
                if seconds:
                    totals[key] += seconds
                    counts[key] += 1
                    longest[key] = max(longest[key], seconds)

        activity_points = []
        for day_start, day_end, is_today in activity_ranges:
            seconds = 0
            for session in sessions_by_user[user_id]:
                joined = datetime.fromisoformat(session["joined_at"])
                left = datetime.fromisoformat(session["left_at"]) if session["left_at"] else now
                seconds += session_overlap(joined, left, day_start, day_end)
            activity_points.append(
                ActivityPoint(
                    label=WEEKDAY_LABELS[day_start.astimezone(ZoneInfo("Europe/Paris")).weekday()],
                    seconds=seconds,
                    is_today=is_today,
                )
            )

        active_seconds = 0
        camera_active = 0
        stream_active = 0
        if active:
            joined = datetime.fromisoformat(active["joined_at"])
            active_seconds = max(0, int((now - joined).total_seconds()))
            for key in totals:
                seconds = session_overlap(joined, now, *ranges[key])
                if seconds:
                    totals[key] += seconds
                    counts[key] += 1
                    longest[key] = max(longest[key], seconds)
            for index, (day_start, day_end, _) in enumerate(activity_ranges):
                point = activity_points[index]
                activity_points[index] = ActivityPoint(
                    label=point.label,
                    seconds=point.seconds + session_overlap(
                        joined, now, day_start, day_end
                    ),
                    is_today=point.is_today,
                )
            if active["camera_since"]:
                camera_active = max(
                    0,
                    int((now - datetime.fromisoformat(active["camera_since"])).total_seconds()),
                )
            if active["stream_since"]:
                stream_active = max(
                    0,
                    int((now - datetime.fromisoformat(active["stream_since"])).total_seconds()),
                )

        total = (stat["total_seconds"] if stat else 0) + active_seconds
        session_count = (stat["session_count"] if stat else 0) + int(active is not None)
        longest_all = max(
            stat["longest_session"] if stat else 0,
            active_seconds,
        )
        selected_seconds = total if period == "all" else totals[period]
        selected_sessions = session_count if period == "all" else counts[period]
        selected_longest = longest_all if period == "all" else longest[period]
        selected_average = (
            selected_seconds // selected_sessions if selected_sessions else 0
        )

        results[user_id] = ComparisonStats(
            total_seconds=total,
            today_seconds=totals["day"],
            week_seconds=totals["week"],
            month_seconds=totals["month"],
            session_count=session_count,
            longest_session_seconds=longest_all,
            average_session_seconds=total // session_count if session_count else 0,
            camera_seconds=(stat["camera_seconds"] if stat else 0) + camera_active,
            stream_seconds=(stat["stream_seconds"] if stat else 0) + stream_active,
            global_rank=ranks.get(user_id),
            selected_seconds=selected_seconds,
            selected_sessions=selected_sessions,
            selected_longest_seconds=selected_longest,
            selected_average_seconds=selected_average,
            activity=tuple(activity_points),
        )
    return results

