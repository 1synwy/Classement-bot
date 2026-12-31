import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from services.ranking import session_overlap
from utils.formatting import format_duration


log = logging.getLogger(__name__)
PARIS = ZoneInfo("Europe/Paris")
ANNOUNCEMENT_DELAY = timedelta(seconds=20)


@dataclass(frozen=True)
class RecordMetric:
    key: str
    label: str
    category: str
    duration: bool = True


METRICS = (
    RecordMetric("total_seconds", "Temps vocal total", "general"),
    RecordMetric("longest_session_seconds", "Plus longue session", "general"),
    RecordMetric("session_count", "Nombre de sessions", "general", False),
    RecordMetric("consecutive_days", "Jours consécutifs", "general", False),
    RecordMetric("camera_seconds", "Temps cumulé en caméra", "activity"),
    RecordMetric("stream_seconds", "Temps cumulé en stream", "activity"),
    RecordMetric("longest_camera_session_seconds", "Plus longue session caméra", "activity"),
    RecordMetric("longest_stream_session_seconds", "Plus longue session stream", "activity"),
    RecordMetric("daily_seconds", "Temps vocal maximal en une journée", "temporal"),
    RecordMetric("weekly_seconds", "Temps vocal maximal en une semaine", "temporal"),
    RecordMetric("monthly_seconds", "Temps vocal maximal en un mois", "temporal"),
    RecordMetric("peak_concurrent_members", "Membres simultanément en vocal", "community", False),
    RecordMetric("peak_channel_members", "Membres simultanément dans un même salon", "community", False),
)
METRIC_BY_KEY = {metric.key: metric for metric in METRICS}
PERIOD_METRIC = {"day": "daily_seconds", "week": "weekly_seconds", "month": "monthly_seconds"}
PERIODS = ("day", "week", "month")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result


def _period_key(day: date, period: str) -> str:
    if period == "day":
        return day.isoformat()
    if period == "week":
        return (day - timedelta(days=day.weekday())).isoformat()
    return day.strftime("%Y-%m")


def _period_end(period: str, key: str) -> datetime:
    if period == "day":
        start = datetime.combine(date.fromisoformat(key), time.min, PARIS)
        end = start + timedelta(days=1)
    elif period == "week":
        start = datetime.combine(date.fromisoformat(key), time.min, PARIS)
        end = start + timedelta(days=7)
    else:
        year, month = (int(part) for part in key.split("-"))
        start = datetime(year, month, 1, tzinfo=PARIS)
        end = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=PARIS)
    return end.astimezone(timezone.utc)


def _session_contributions(
    user_id: int,
    session_key: str,
    joined: datetime,
    left: datetime,
) -> tuple[list[tuple], list[tuple]]:
    period_totals: dict[tuple[str, str, int, str], int] = defaultdict(int)
    days: list[tuple] = []
    if left <= joined:
        return [], days
    local_day = joined.astimezone(PARIS).date()
    last_day = (left - timedelta(microseconds=1)).astimezone(PARIS).date()
    while local_day <= last_day:
        start = datetime.combine(local_day, time.min, PARIS).astimezone(timezone.utc)
        end = datetime.combine(local_day + timedelta(days=1), time.min, PARIS).astimezone(timezone.utc)
        seconds = session_overlap(joined, left, start, end)
        if seconds:
            day_key = local_day.isoformat()
            days.append((user_id, day_key, session_key, seconds))
            for period in PERIODS:
                key = (period, _period_key(local_day, period), user_id, session_key)
                period_totals[key] += seconds
        local_day += timedelta(days=1)
    return [
        (*key, seconds) for key, seconds in period_totals.items()
    ], days


def format_record_value(value: int, metric: RecordMetric) -> str:
    if metric.duration:
        return format_duration(value).replace("min", "m")
    return f"{value:,}".replace(",", " ")


async def _fetchone(connection, sql: str, parameters=()):
    async with connection.execute(sql, parameters) as cursor:
        return await cursor.fetchone()


async def _fetchall(connection, sql: str, parameters=()):
    async with connection.execute(sql, parameters) as cursor:
        return await cursor.fetchall()


def _timeline_history(metric: str, events: list[tuple], names: dict[int, str]) -> list[tuple]:
    previous_value = 0
    holders: list[int] = []
    personal_bests: dict[int, int] = {}
    history = []
    for changed_at, user_id, value, period_key in sorted(events, key=lambda event: event[0]):
        if value <= personal_bests.get(user_id, 0):
            continue
        history_at = changed_at.isoformat()
        personal_bests[user_id] = value
        if value > previous_value:
            if not holders:
                history.append((
                    metric, None, f"user:{user_id}", None, user_id, None,
                    names.get(user_id), 0, value, history_at, period_key,
                ))
            else:
                for old_id in holders:
                    if old_id == user_id:
                        continue
                    history.append((
                        metric, f"user:{old_id}", f"user:{user_id}", old_id, user_id,
                        names.get(old_id), names.get(user_id), previous_value, value,
                        history_at, period_key,
                    ))
            previous_value = value
            holders = [user_id]
        elif value == previous_value and user_id not in holders:
            old_id = holders[0] if holders else None
            history.append((
                metric, f"user:{old_id}" if old_id is not None else None,
                f"user:{user_id}", old_id, user_id,
                names.get(old_id) if old_id is not None else None,
                names.get(user_id), previous_value, value, history_at, period_key,
            ))
            holders.append(user_id)
    return history


def _community_timeline(intervals: list[tuple]) -> dict[str, object]:
    events: dict[datetime, dict[str, list]] = defaultdict(lambda: {"end": [], "start": []})
    for user_id, channel_id, joined, left in intervals:
        if left <= joined:
            continue
        events[joined]["start"].append((user_id, channel_id))
        events[left]["end"].append((user_id, channel_id))

    active: dict[int, int] = {}
    channel_members: dict[int, set[int]] = defaultdict(set)
    maxima = {"peak_concurrent_members": 0, "peak_channel_members": 0}
    snapshots: dict[str, list[tuple[datetime, set[int]]]] = {
        key: [] for key in maxima
    }
    changes = []
    for moment in sorted(events):
        for user_id, channel_id in events[moment]["end"]:
            active.pop(user_id, None)
            if channel_id is not None:
                channel_members[channel_id].discard(user_id)
        for user_id, channel_id in events[moment]["start"]:
            active[user_id] = channel_id
            if channel_id is not None:
                channel_members[channel_id].add(user_id)

        channel_peak = max((len(users) for users in channel_members.values()), default=0)
        channel_holders = (
            set().union(
                *(users for users in channel_members.values() if len(users) == channel_peak)
            )
            if channel_peak
            else set()
        )
        counts = {
            "peak_concurrent_members": (len(active), set(active)),
            "peak_channel_members": (channel_peak, channel_holders),
        }
        for metric, (value, members) in counts.items():
            if value > maxima[metric]:
                changes.append((metric, maxima[metric], value, moment))
                maxima[metric] = value
                snapshots[metric] = [(moment, members)]
            elif value and value == maxima[metric]:
                snapshots[metric].append((moment, members))
    return {"values": maxima, "snapshots": snapshots, "changes": changes}


class RecordService:
    def __init__(self, bot):
        self.bot = bot

    async def ensure_config(self, guild_id: int):
        await self.bot.db.execute(
            "INSERT OR IGNORE INTO record_announcement_config(guild_id) VALUES (?)",
            (guild_id,),
        )

    def _member_snapshot(self, guild_id: int, user_id: int, saved_name: str | None = None):
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id) if guild else None
        if member:
            return member.display_name, str(member.display_avatar.url)
        return saved_name or "Membre", None

    async def initialize_guild(self, guild) -> None:
        guild_id = guild.id
        now = _now()
        async with self.bot.db.transaction() as connection:
            if await _fetchone(
                connection, "SELECT 1 FROM record_seed_state WHERE guild_id=?", (guild_id,)
            ):
                return
            stats_rows = await _fetchall(
                connection, "SELECT * FROM member_stats WHERE guild_id=?", (guild_id,)
            )
            sessions = await _fetchall(
                connection,
                """SELECT v.id,v.user_id,v.channel_id,v.joined_at,v.left_at,
                          v.camera_seconds,v.stream_seconds
                   FROM voice_sessions v
                   WHERE v.guild_id=? AND NOT EXISTS (
                     SELECT 1 FROM active_sessions a
                     WHERE a.guild_id=v.guild_id AND a.user_id=v.user_id
                       AND a.joined_at=v.joined_at
                   )
                   ORDER BY COALESCE(v.left_at,v.joined_at),v.id""",
                (guild_id,),
            )
            active_rows = await _fetchall(
                connection,
                "SELECT user_id,channel_id,joined_at,camera_since,stream_since FROM active_sessions WHERE guild_id=?",
                (guild_id,),
            )

            bot_ids = {
                row["user_id"]
                for row in stats_rows
                if (member := guild.get_member(row["user_id"])) is not None and member.bot
            }
            names = {
                row["user_id"]: row["display_name"] or "Membre"
                for row in stats_rows
                if row["user_id"] not in bot_ids
            }
            identities = {
                user_id: self._member_snapshot(guild_id, user_id, saved_name)
                for user_id, saved_name in names.items()
            }
            period_contributions = []
            day_contributions = []
            intervals = []
            timeline: dict[str, list[tuple]] = defaultdict(list)
            running: dict[int, dict[str, int]] = defaultdict(
                lambda: {"total_seconds": 0, "session_count": 0, "camera_seconds": 0, "stream_seconds": 0}
            )
            longest_sessions: dict[int, tuple[int, str]] = {}
            for row in sessions:
                user_id = row["user_id"]
                if user_id in bot_ids:
                    continue
                joined = _parse(row["joined_at"])
                left = _parse(row["left_at"]) if row["left_at"] else now
                source_key = f"{user_id}:{row['joined_at']}"
                periods, days = _session_contributions(user_id, source_key, joined, left)
                period_contributions.extend(periods)
                day_contributions.extend(days)
                intervals.append((user_id, row["channel_id"], joined, left))

                duration = max(0, int((left - joined).total_seconds()))
                running[user_id]["total_seconds"] += duration
                running[user_id]["session_count"] += 1
                running[user_id]["camera_seconds"] += row["camera_seconds"] or 0
                running[user_id]["stream_seconds"] += row["stream_seconds"] or 0
                timeline["total_seconds"].append((left, user_id, running[user_id]["total_seconds"], None))
                timeline["session_count"].append((left, user_id, running[user_id]["session_count"], None))
                timeline["camera_seconds"].append((left, user_id, running[user_id]["camera_seconds"], None))
                timeline["stream_seconds"].append((left, user_id, running[user_id]["stream_seconds"], None))
                timeline["longest_session_seconds"].append((left, user_id, duration, None))
                if duration > longest_sessions.get(user_id, (0, ""))[0]:
                    longest_sessions[user_id] = (duration, row["left_at"] or left.isoformat())

            active_durations: dict[int, dict[str, int]] = {}
            for row in active_rows:
                user_id = row["user_id"]
                if user_id in bot_ids:
                    continue
                joined = _parse(row["joined_at"])
                source_key = f"{user_id}:{row['joined_at']}"
                periods, days = _session_contributions(user_id, source_key, joined, now)
                period_contributions.extend(periods)
                day_contributions.extend(days)
                intervals.append((user_id, row["channel_id"], joined, now))
                camera = (
                    max(0, int((now - _parse(row["camera_since"])).total_seconds()))
                    if row["camera_since"] else 0
                )
                stream = (
                    max(0, int((now - _parse(row["stream_since"])).total_seconds()))
                    if row["stream_since"] else 0
                )
                active_durations[user_id] = {
                    "total_seconds": max(0, int((now - joined).total_seconds())),
                    "camera_seconds": camera,
                    "stream_seconds": stream,
                }

            if period_contributions:
                await connection.executemany(
                    """INSERT OR REPLACE INTO record_period_contributions
                       (guild_id,period,period_key,user_id,session_key,seconds)
                       VALUES (?,?,?,?,?,?)""",
                    [(guild_id, *entry) for entry in period_contributions],
                )
            if day_contributions:
                await connection.executemany(
                    """INSERT OR REPLACE INTO record_day_contributions
                       (guild_id,user_id,activity_date,session_key,seconds)
                       VALUES (?,?,?,?,?)""",
                    [(guild_id, *entry) for entry in day_contributions],
                )
            closure_rows = set()
            for period, period_key, _, _, _ in period_contributions:
                period_end = _period_end(period, period_key)
                if period_end <= now:
                    closure_rows.add((guild_id, period, period_key, period_end.isoformat()))
            if closure_rows:
                await connection.executemany(
                    """INSERT OR IGNORE INTO record_period_closures
                       (guild_id,period,period_key,closed_at) VALUES (?,?,?,?)""",
                    list(closure_rows),
                )

            period_totals = await _fetchall(
                connection,
                """SELECT c.period,c.period_key,c.user_id,SUM(c.seconds) AS seconds
                   FROM record_period_contributions c
                   JOIN record_period_closures x
                     ON x.guild_id=c.guild_id AND x.period=c.period AND x.period_key=c.period_key
                   WHERE c.guild_id=?
                   GROUP BY c.period,c.period_key,c.user_id""",
                (guild_id,),
            )
            for row in period_totals:
                metric = PERIOD_METRIC[row["period"]]
                period_end = _period_end(row["period"], row["period_key"])
                timeline[metric].append(
                    (period_end, row["user_id"], row["seconds"], row["period_key"])
                )

            days_by_user: dict[int, list[tuple[date, int]]] = defaultdict(list)
            day_totals = await _fetchall(
                connection,
                """SELECT user_id,activity_date,SUM(seconds) AS seconds
                   FROM record_day_contributions WHERE guild_id=?
                   GROUP BY user_id,activity_date ORDER BY activity_date""",
                (guild_id,),
            )
            for row in day_totals:
                days_by_user[row["user_id"]].append(
                    (date.fromisoformat(row["activity_date"]), row["seconds"])
                )
            for user_id, days in days_by_user.items():
                streak = 0
                previous_day = None
                for active_day, seconds in days:
                    if seconds <= 0:
                        continue
                    streak = streak + 1 if previous_day and active_day == previous_day + timedelta(days=1) else 1
                    previous_day = active_day
                    end = datetime.combine(active_day + timedelta(days=1), time.min, PARIS).astimezone(timezone.utc)
                    timeline["consecutive_days"].append((end, user_id, streak, active_day.isoformat()))

            community = _community_timeline(intervals)
            for metric, events in timeline.items():
                for entry in _timeline_history(metric, events, names):
                    await connection.execute(
                        """INSERT INTO record_history
                           (guild_id,metric,previous_holder_key,new_holder_key,
                            previous_user_id,new_user_id,previous_name,new_name,
                            previous_value,new_value,changed_at,period_key)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (guild_id, *entry),
                    )
            for metric, previous_value, new_value, changed_at in community["changes"]:
                await connection.execute(
                    """INSERT INTO record_history
                       (guild_id,metric,previous_holder_key,new_holder_key,
                        previous_user_id,new_user_id,previous_name,new_name,
                        previous_value,new_value,changed_at,period_key)
                       VALUES (?,?,?,?,NULL,NULL,NULL,NULL,?,?,?,NULL)""",
                    (
                        guild_id, metric, "community", "community",
                        previous_value, new_value, changed_at.isoformat(),
                    ),
                )

            best_values: dict[tuple[str, int], tuple[int, str | None, str | None]] = {}
            for metric, events in timeline.items():
                for changed_at, user_id, value, period_key in events:
                    if metric in {"peak_concurrent_members", "peak_channel_members"}:
                        continue
                    key = (metric, user_id)
                    old_value = best_values.get(key, (0, None, None))[0]
                    if value > old_value:
                        best_values[key] = (value, changed_at.isoformat(), period_key)

            stats_by_id = {row["user_id"]: row for row in stats_rows if row["user_id"] not in bot_ids}
            metric_columns = {
                "total_seconds": "total_seconds",
                "session_count": "session_count",
                "camera_seconds": "camera_seconds",
                "stream_seconds": "stream_seconds",
            }
            user_ids = set(stats_by_id) | set(active_durations)
            for user_id in user_ids:
                row = stats_by_id.get(user_id)
                active = active_durations.get(user_id, {})
                values = {
                    "total_seconds": (row["total_seconds"] if row else 0) + active.get("total_seconds", 0),
                    "session_count": (row["session_count"] if row else 0) + int(user_id in active_durations),
                    "camera_seconds": (row["camera_seconds"] if row else 0) + active.get("camera_seconds", 0),
                    "stream_seconds": (row["stream_seconds"] if row else 0) + active.get("stream_seconds", 0),
                    "longest_session_seconds": max(
                        row["longest_session"] if row else 0,
                        active.get("total_seconds", 0),
                        longest_sessions.get(user_id, (0, ""))[0],
                    ),
                }
                longest_at = longest_sessions.get(user_id, (0, None))[1]
                snapshot_name, avatar_url = identities.get(
                    user_id, self._member_snapshot(guild_id, user_id)
                )
                for metric, column in metric_columns.items():
                    achieved = best_values.get((metric, user_id), (0, None, None))
                    value = max(values[metric], achieved[0])
                    if value:
                        best_values[(metric, user_id)] = (
                            value,
                            achieved[1] if value == achieved[0] else None,
                            achieved[2] if value == achieved[0] else None,
                        )
                best_values[("longest_session_seconds", user_id)] = (
                    values["longest_session_seconds"],
                    longest_at if values["longest_session_seconds"] == longest_sessions.get(user_id, (0, ""))[0] else None,
                    None,
                )

            pb_rows = []
            for (metric, user_id), (value, achieved_at, period_key) in best_values.items():
                if metric in {"peak_concurrent_members", "peak_channel_members"} or value <= 0:
                    continue
                name, avatar_url = identities.get(
                    user_id, self._member_snapshot(guild_id, user_id)
                )
                pb_rows.append(
                    (guild_id, metric, user_id, value, achieved_at, period_key, name, avatar_url)
                )
            if pb_rows:
                await connection.executemany(
                    """INSERT OR REPLACE INTO record_personal_bests
                       (guild_id,metric,user_id,value,achieved_at,period_key,display_name,avatar_url)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    pb_rows,
                )
            for metric in METRIC_BY_KEY:
                if metric in {"peak_concurrent_members", "peak_channel_members"}:
                    continue
                best = await _fetchone(
                    connection,
                    "SELECT MAX(value) AS value FROM record_personal_bests WHERE guild_id=? AND metric=?",
                    (guild_id, metric),
                )
                if not best or not best["value"]:
                    continue
                holders = await _fetchall(
                    connection,
                    """SELECT user_id,value,achieved_at,display_name,avatar_url
                       FROM record_personal_bests WHERE guild_id=? AND metric=? AND value=?""",
                    (guild_id, metric, best["value"]),
                )
                for holder in holders:
                    await connection.execute(
                        """INSERT INTO record_holders
                           (guild_id,metric,holder_key,user_id,value,obtained_at,display_name,avatar_url)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            guild_id, metric, f"user:{holder['user_id']}", holder["user_id"],
                            holder["value"], holder["achieved_at"], holder["display_name"],
                            holder["avatar_url"],
                        ),
                    )

            for metric in ("peak_concurrent_members", "peak_channel_members"):
                snapshots = community["snapshots"][metric]
                value = community["values"][metric]
                if value <= 0 or not snapshots:
                    continue
                first_time, _ = snapshots[0]
                await connection.execute(
                    """INSERT INTO record_holders
                       (guild_id,metric,holder_key,user_id,value,obtained_at,display_name,avatar_url)
                       VALUES (?,?,?,NULL,?,?,NULL,NULL)""",
                    (guild_id, metric, "community", value, first_time.isoformat()),
                )
                union_members = set().union(*(members for _, members in snapshots))
                if union_members:
                    await connection.executemany(
                        """INSERT OR IGNORE INTO record_community_members
                           (guild_id,metric,holder_key,user_id) VALUES (?,?,?,?)""",
                        [(guild_id, metric, "community", user_id) for user_id in union_members],
                    )

            await connection.execute(
                "INSERT INTO record_seed_state(guild_id,seeded_at) VALUES (?,?)",
                (guild_id, now.isoformat()),
            )

    async def _queue_announcement(
        self,
        connection,
        guild_id: int,
        metric: str,
        previous_value: int,
        new_value: int,
        previous_user_id: int | None,
        new_user_id: int | None,
        previous_name: str | None,
        new_name: str | None,
        avatar_url: str | None,
        changed_at: datetime,
    ) -> None:
        definition = METRIC_BY_KEY[metric]
        await connection.execute(
            "INSERT OR IGNORE INTO record_announcement_config(guild_id) VALUES (?)",
            (guild_id,),
        )
        config = await _fetchone(
            connection,
            f"SELECT channel_id,{definition.category}_enabled AS enabled "
            "FROM record_announcement_config WHERE guild_id=?",
            (guild_id,),
        )
        if not config or not config["channel_id"] or not config["enabled"]:
            return
        not_before = (changed_at + ANNOUNCEMENT_DELAY).isoformat()
        await connection.execute(
            """INSERT INTO record_pending_announcements
               (guild_id,metric,category,previous_value,new_value,previous_user_id,
                new_user_id,previous_name,new_name,new_avatar_url,changed_at,not_before)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(guild_id,metric) DO UPDATE SET
                 new_value=excluded.new_value,
                 new_user_id=excluded.new_user_id,
                 new_name=excluded.new_name,
                 new_avatar_url=excluded.new_avatar_url,
                 changed_at=excluded.changed_at,
                 not_before=excluded.not_before""",
            (
                guild_id, metric, definition.category, previous_value, new_value,
                previous_user_id, new_user_id, previous_name, new_name,
                avatar_url, changed_at.isoformat(), not_before,
            ),
        )

    async def _record_metric(
        self,
        connection,
        guild_id: int,
        metric: str,
        user_id: int,
        value: int,
        changed_at: datetime | None,
        *,
        period_key: str | None = None,
        announce: bool = True,
        display_name: str | None = None,
        avatar_url: str | None = None,
    ) -> None:
        if value <= 0:
            return
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id) if guild else None
        if member and member.bot:
            return
        saved = await _fetchone(
            connection,
            """SELECT display_name,avatar_url FROM record_personal_bests
               WHERE guild_id=? AND metric=? AND user_id=?""",
            (guild_id, metric, user_id),
        )
        name, avatar = self._member_snapshot(
            guild_id, user_id, display_name or (saved["display_name"] if saved else None)
        )
        avatar = avatar_url or (avatar if avatar else saved["avatar_url"] if saved else None)
        await connection.execute(
            """INSERT INTO record_personal_bests
               (guild_id,metric,user_id,value,achieved_at,period_key,display_name,avatar_url)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(guild_id,metric,user_id) DO UPDATE SET
                 value=MAX(record_personal_bests.value,excluded.value),
                 achieved_at=CASE WHEN excluded.value>record_personal_bests.value
                                  THEN excluded.achieved_at
                                  ELSE record_personal_bests.achieved_at END,
                 period_key=CASE WHEN excluded.value>record_personal_bests.value
                                 THEN excluded.period_key
                                 ELSE record_personal_bests.period_key END,
                 display_name=excluded.display_name,
                 avatar_url=COALESCE(excluded.avatar_url,record_personal_bests.avatar_url)""",
            (
                guild_id, metric, user_id, value,
                changed_at.isoformat() if changed_at else None,
                period_key, name, avatar,
            ),
        )

        current = await _fetchall(
            connection,
            """SELECT holder_key,user_id,value,obtained_at,display_name,avatar_url
               FROM record_holders WHERE guild_id=? AND metric=? ORDER BY holder_key""",
            (guild_id, metric),
        )
        record_value = max((row["value"] for row in current), default=0)
        current_user_ids = {
            row["user_id"] for row in current if row["user_id"] is not None
        }
        if value < record_value or (value == record_value and user_id in current_user_ids):
            if value == record_value and user_id in current_user_ids:
                await connection.execute(
                    """UPDATE record_holders SET value=?,display_name=?,avatar_url=?
                       WHERE guild_id=? AND metric=? AND holder_key=?""",
                    (value, name, avatar, guild_id, metric, f"user:{user_id}"),
                )
            return

        new_holder = value > record_value
        sole_self_improvement = (
            new_holder and current_user_ids == {user_id} and len(current) == 1
        )
        if sole_self_improvement:
            achieved_at = (
                changed_at.isoformat()
                if changed_at is not None
                and metric in {
                    "longest_session_seconds",
                    "longest_camera_session_seconds",
                    "longest_stream_session_seconds",
                    "daily_seconds",
                    "weekly_seconds",
                    "monthly_seconds",
                }
                else None
            )
            await connection.execute(
                """UPDATE record_holders
                   SET value=?,obtained_at=COALESCE(?,obtained_at),
                       display_name=?,avatar_url=?
                   WHERE guild_id=? AND metric=? AND holder_key=?""",
                (value, achieved_at, name, avatar, guild_id, metric, f"user:{user_id}"),
            )
            return
        if new_holder:
            await connection.execute(
                "DELETE FROM record_holders WHERE guild_id=? AND metric=?",
                (guild_id, metric),
            )
            await connection.execute(
                "DELETE FROM record_community_members WHERE guild_id=? AND metric=?",
                (guild_id, metric),
            )
        holder_key = f"user:{user_id}"
        obtained_at = changed_at.isoformat() if changed_at else None
        await connection.execute(
            """INSERT INTO record_holders
               (guild_id,metric,holder_key,user_id,value,obtained_at,display_name,avatar_url)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(guild_id,metric,holder_key) DO UPDATE SET
                 value=excluded.value,
                 display_name=excluded.display_name,
                 avatar_url=COALESCE(excluded.avatar_url,record_holders.avatar_url)""",
            (guild_id, metric, holder_key, user_id, value, obtained_at, name, avatar),
        )

        if changed_at is not None:
            if not current:
                history_rows = [(None, None, None, user_id, 0, value)]
            elif new_holder:
                history_rows = [
                    (
                        row["holder_key"], row["user_id"], row["display_name"],
                        user_id, row["value"], value,
                    )
                    for row in current
                    if row["user_id"] != user_id
                ]
            else:
                old = next((row for row in current if row["user_id"] is not None), current[0])
                history_rows = [
                    (
                        old["holder_key"], old["user_id"], old["display_name"],
                        user_id, record_value, value,
                    )
                ]
            for old_key, old_id, old_name, new_id, old_value, new_value in history_rows:
                await connection.execute(
                    """INSERT INTO record_history
                       (guild_id,metric,previous_holder_key,new_holder_key,
                        previous_user_id,new_user_id,previous_name,new_name,
                        previous_value,new_value,changed_at,period_key)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        guild_id, metric, old_key, holder_key, old_id, new_id,
                        old_name, name, old_value, new_value, changed_at.isoformat(),
                        period_key,
                    ),
                )
        if announce and changed_at is not None and new_holder and history_rows:
            old = next(
                (row for row in current if row["user_id"] != user_id),
                current[0] if current else None,
            )
            await self._queue_announcement(
                connection,
                guild_id,
                metric,
                record_value,
                value,
                old["user_id"] if old else None,
                user_id,
                old["display_name"] if old else None,
                name,
                avatar,
                changed_at,
            )

    async def _write_contributions(
        self,
        connection,
        guild_id: int,
        user_id: int,
        session_key: str,
        joined: datetime,
        left: datetime,
    ) -> None:
        periods, days = _session_contributions(user_id, session_key, joined, left)
        if periods:
            await connection.executemany(
                """INSERT INTO record_period_contributions
                   (guild_id,period,period_key,user_id,session_key,seconds)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(guild_id,period,period_key,user_id,session_key)
                   DO UPDATE SET seconds=excluded.seconds""",
                [(guild_id, *row) for row in periods],
            )
        if days:
            await connection.executemany(
                """INSERT INTO record_day_contributions
                   (guild_id,user_id,activity_date,session_key,seconds)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(guild_id,user_id,activity_date,session_key)
                   DO UPDATE SET seconds=excluded.seconds""",
                [(guild_id, *row) for row in days],
            )

    async def _update_streak(
        self,
        connection,
        guild_id: int,
        user_id: int,
        changed_at: datetime,
        *,
        announce: bool = True,
    ) -> None:
        rows = await _fetchall(
            connection,
            """SELECT activity_date,SUM(seconds) AS seconds
               FROM record_day_contributions WHERE guild_id=? AND user_id=?
               GROUP BY activity_date ORDER BY activity_date""",
            (guild_id, user_id),
        )
        best = 0
        streak = 0
        previous: date | None = None
        achieved_day: date | None = None
        for row in rows:
            active_day = date.fromisoformat(row["activity_date"])
            if row["seconds"] <= 0:
                continue
            streak = streak + 1 if previous and active_day == previous + timedelta(days=1) else 1
            previous = active_day
            if streak > best:
                best = streak
                achieved_day = active_day
        if best and achieved_day:
            record_at = datetime.combine(
                achieved_day + timedelta(days=1), time.min, PARIS
            ).astimezone(timezone.utc)
            await self._record_metric(
                connection,
                guild_id,
                "consecutive_days",
                user_id,
                best,
                record_at,
                period_key=achieved_day.isoformat(),
                announce=announce,
            )

    async def _finalize_periods(
        self,
        connection,
        guild_id: int,
        now: datetime,
        *,
        announce: bool = True,
    ) -> None:
        periods = await _fetchall(
            connection,
            """SELECT DISTINCT c.period,c.period_key
               FROM record_period_contributions c
               LEFT JOIN record_period_closures x
                 ON x.guild_id=c.guild_id AND x.period=c.period AND x.period_key=c.period_key
               WHERE c.guild_id=? AND x.period_key IS NULL""",
            (guild_id,),
        )
        for entry in periods:
            period, key = entry["period"], entry["period_key"]
            closed_at = _period_end(period, key)
            if closed_at > now:
                continue
            values = await _fetchall(
                connection,
                """SELECT user_id,SUM(seconds) AS seconds
                   FROM record_period_contributions
                   WHERE guild_id=? AND period=? AND period_key=?
                   GROUP BY user_id""",
                (guild_id, period, key),
            )
            metric = PERIOD_METRIC[period]
            for row in values:
                if row["seconds"] <= 0:
                    continue
                await self._record_metric(
                    connection,
                    guild_id,
                    metric,
                    row["user_id"],
                    row["seconds"],
                    closed_at,
                    period_key=key,
                    announce=announce,
                )
            await connection.execute(
                """INSERT OR IGNORE INTO record_period_closures
                   (guild_id,period,period_key,closed_at) VALUES (?,?,?,?)""",
                (guild_id, period, key, closed_at.isoformat()),
            )

    async def session_finished(
        self,
        guild_id: int,
        user_id: int,
        joined_at: str,
        left_at: str,
        *,
        camera_segment: int,
        stream_segment: int,
        announce: bool = True,
    ) -> None:
        joined, left = _parse(joined_at), _parse(left_at)
        source_key = f"{user_id}:{joined_at}"
        async with self.bot.db.transaction() as connection:
            await self._write_contributions(
                connection, guild_id, user_id, source_key, joined, left
            )
            stats = await _fetchone(
                connection,
                """SELECT total_seconds,session_count,longest_session,camera_seconds,stream_seconds,display_name
                   FROM member_stats WHERE guild_id=? AND user_id=?""",
                (guild_id, user_id),
            )
            if stats:
                display_name, avatar_url = self._member_snapshot(
                    guild_id, user_id, stats["display_name"]
                )
                metrics = (
                    ("total_seconds", stats["total_seconds"], left),
                    ("session_count", stats["session_count"], left),
                    ("longest_session_seconds", stats["longest_session"], left),
                    ("camera_seconds", stats["camera_seconds"], left),
                    ("stream_seconds", stats["stream_seconds"], left),
                    ("longest_camera_session_seconds", camera_segment, left),
                    ("longest_stream_session_seconds", stream_segment, left),
                )
                for metric, value, timestamp in metrics:
                    await self._record_metric(
                        connection,
                        guild_id,
                        metric,
                        user_id,
                        value,
                        timestamp,
                        announce=announce,
                        display_name=display_name,
                        avatar_url=avatar_url,
                    )
            await self._update_streak(
                connection, guild_id, user_id, left, announce=announce
            )
            await self._finalize_periods(
                connection, guild_id, left, announce=announce
            )

    async def feature_finished(
        self,
        guild_id: int,
        user_id: int,
        *,
        camera_segment: int = 0,
        stream_segment: int = 0,
        ended_at: datetime | None = None,
        announce: bool = True,
    ) -> None:
        ended_at = ended_at or _now()
        async with self.bot.db.transaction() as connection:
            stats = await _fetchone(
                connection,
                """SELECT camera_seconds,stream_seconds,display_name
                   FROM member_stats WHERE guild_id=? AND user_id=?""",
                (guild_id, user_id),
            )
            if not stats:
                return
            display_name, avatar_url = self._member_snapshot(
                guild_id, user_id, stats["display_name"]
            )
            for metric, value in (
                ("camera_seconds", stats["camera_seconds"]),
                ("stream_seconds", stats["stream_seconds"]),
                ("longest_camera_session_seconds", camera_segment),
                ("longest_stream_session_seconds", stream_segment),
            ):
                await self._record_metric(
                    connection, guild_id, metric, user_id, value, ended_at,
                    announce=announce, display_name=display_name, avatar_url=avatar_url,
                )

    async def manual_stats_changed(self, guild_id: int, user_id: int) -> None:
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id) if guild else None
        if member and member.bot:
            return
        async with self.bot.db.transaction() as connection:
            stats = await _fetchone(
                connection,
                """SELECT total_seconds,session_count,longest_session,
                          camera_seconds,stream_seconds,display_name
                   FROM member_stats WHERE guild_id=? AND user_id=?""",
                (guild_id, user_id),
            )
            if not stats:
                return
            display_name, avatar_url = self._member_snapshot(
                guild_id, user_id, stats["display_name"]
            )
            for metric, value in (
                ("total_seconds", stats["total_seconds"]),
                ("session_count", stats["session_count"]),
                ("longest_session_seconds", stats["longest_session"]),
                ("camera_seconds", stats["camera_seconds"]),
                ("stream_seconds", stats["stream_seconds"]),
            ):
                await self._record_metric(
                    connection,
                    guild_id,
                    metric,
                    user_id,
                    value,
                    None,
                    announce=False,
                    display_name=display_name,
                    avatar_url=avatar_url,
                )

    async def _community_peak(
        self,
        connection,
        guild_id: int,
        metric: str,
        value: int,
        member_ids: set[int],
        changed_at: datetime | None,
        *,
        announce: bool = True,
        trigger_user_id: int | None = None,
    ) -> None:
        if value <= 0:
            return
        current = await _fetchone(
            connection,
            "SELECT value,obtained_at FROM record_holders WHERE guild_id=? AND metric=? AND holder_key='community'",
            (guild_id, metric),
        )
        previous_value = current["value"] if current else 0
        if value < previous_value:
            return
        if value == previous_value:
            if member_ids:
                await connection.executemany(
                    """INSERT OR IGNORE INTO record_community_members
                       (guild_id,metric,holder_key,user_id) VALUES (?,?,?,?)""",
                    [(guild_id, metric, "community", uid) for uid in member_ids],
                )
            return

        await connection.execute(
            "DELETE FROM record_holders WHERE guild_id=? AND metric=?",
            (guild_id, metric),
        )
        await connection.execute(
            "DELETE FROM record_community_members WHERE guild_id=? AND metric=?",
            (guild_id, metric),
        )
        await connection.execute(
            """INSERT INTO record_holders
               (guild_id,metric,holder_key,user_id,value,obtained_at)
               VALUES (?,?, 'community',NULL,?,?)""",
            (guild_id, metric, value, changed_at.isoformat() if changed_at else None),
        )
        if member_ids:
            await connection.executemany(
                """INSERT OR IGNORE INTO record_community_members
                   (guild_id,metric,holder_key,user_id) VALUES (?,?,?,?)""",
                [(guild_id, metric, "community", uid) for uid in member_ids],
            )
        if changed_at is not None:
            await connection.execute(
                """INSERT INTO record_history
                   (guild_id,metric,previous_holder_key,new_holder_key,
                    previous_value,new_value,changed_at)
                   VALUES (?,?, 'community','community',?,?,?)""",
                (guild_id, metric, previous_value, value, changed_at.isoformat()),
            )
        if announce and changed_at is not None:
            member_name, avatar_url = self._member_snapshot(
                guild_id, trigger_user_id, None
            ) if trigger_user_id is not None else (None, None)
            await self._queue_announcement(
                connection,
                guild_id,
                metric,
                previous_value,
                value,
                None,
                trigger_user_id,
                None,
                member_name,
                avatar_url,
                changed_at,
            )

    async def refresh_community(
        self,
        guild_id: int,
        *,
        announce: bool = True,
        changed_at: datetime | None = None,
    ) -> None:
        rows = await self.bot.db.fetchall(
            "SELECT user_id,channel_id,joined_at FROM active_sessions WHERE guild_id=?",
            (guild_id,),
        )
        if not rows:
            return
        all_members = {row["user_id"] for row in rows}
        by_channel: dict[int, set[int]] = defaultdict(set)
        for row in rows:
            if row["channel_id"] is not None:
                by_channel[row["channel_id"]].add(row["user_id"])
        channel_id, channel_members = max(
            by_channel.items(), key=lambda item: len(item[1]), default=(None, set())
        )
        latest_member = max(rows, key=lambda row: row["joined_at"])["user_id"]
        event_time = changed_at or _now()
        async with self.bot.db.transaction() as connection:
            await self._community_peak(
                connection,
                guild_id,
                "peak_concurrent_members",
                len(all_members),
                all_members,
                event_time,
                announce=announce,
                trigger_user_id=latest_member,
            )
            await self._community_peak(
                connection,
                guild_id,
                "peak_channel_members",
                len(channel_members),
                channel_members,
                event_time,
                announce=announce,
                trigger_user_id=latest_member,
            )

    async def sync_guild(
        self,
        guild,
        *,
        announce: bool = True,
    ) -> None:
        await self.initialize_guild(guild)
        now = _now()
        async with self.bot.db.transaction() as connection:
            active_rows = await _fetchall(
                connection,
                """SELECT user_id,joined_at,camera_since,stream_since
                   FROM active_sessions WHERE guild_id=?""",
                (guild.id,),
            )
            for row in active_rows:
                joined = _parse(row["joined_at"])
                source_key = f"{row['user_id']}:{row['joined_at']}"
                await self._write_contributions(
                    connection, guild.id, row["user_id"], source_key, joined, now
                )
                await self._update_streak(
                    connection, guild.id, row["user_id"], now, announce=announce
                )
                stats = await _fetchone(
                    connection,
                    """SELECT total_seconds,camera_seconds,stream_seconds,display_name
                       FROM member_stats WHERE guild_id=? AND user_id=?""",
                    (guild.id, row["user_id"]),
                )
                if stats:
                    live_values = (
                        (
                            "total_seconds",
                            stats["total_seconds"]
                            + max(0, int((now - joined).total_seconds())),
                        ),
                        (
                            "camera_seconds",
                            stats["camera_seconds"]
                            + (
                                max(0, int((now - _parse(row["camera_since"])).total_seconds()))
                                if row["camera_since"] else 0
                            ),
                        ),
                        (
                            "stream_seconds",
                            stats["stream_seconds"]
                            + (
                                max(0, int((now - _parse(row["stream_since"])).total_seconds()))
                                if row["stream_since"] else 0
                            ),
                        ),
                    )
                    display_name, avatar_url = self._member_snapshot(
                        guild.id, row["user_id"], stats["display_name"]
                    )
                    for metric, value in live_values:
                        await self._record_metric(
                            connection,
                            guild.id,
                            metric,
                            row["user_id"],
                            value,
                            now,
                            announce=announce,
                            display_name=display_name,
                            avatar_url=avatar_url,
                        )
            await self._finalize_periods(
                connection, guild.id, now, announce=announce
            )
        await self.refresh_community(
            guild.id, announce=announce, changed_at=now
        )

    async def get_board(self, guild_id: int) -> dict:
        holder_rows = await self.bot.db.fetchall(
            """SELECT metric,holder_key,user_id,value,obtained_at,display_name,avatar_url
               FROM record_holders WHERE guild_id=? ORDER BY display_name,holder_key""",
            (guild_id,),
        )
        community_rows = await self.bot.db.fetchall(
            """SELECT c.metric,c.user_id,s.display_name
               FROM record_community_members c
               LEFT JOIN member_stats s
                 ON s.guild_id=c.guild_id AND s.user_id=c.user_id
               WHERE c.guild_id=? ORDER BY c.metric,c.user_id""",
            (guild_id,),
        )
        holders_by_metric: dict[str, list] = defaultdict(list)
        community_by_metric: dict[str, list] = defaultdict(list)
        for row in holder_rows:
            holders_by_metric[row["metric"]].append(row)
        for row in community_rows:
            community_by_metric[row["metric"]].append(row)
        records: dict[str, list] = {}
        for metric in METRICS:
            holders = holders_by_metric[metric.key]
            community_members = community_by_metric[metric.key]
            records[metric.key] = {
                "metric": metric,
                "holders": holders,
                "community_members": community_members,
            }
        established = sum(bool(entry["holders"]) for entry in records.values())
        holder_ids = {
            row["user_id"]
            for entry in records.values()
            for row in entry["holders"]
            if row["user_id"] is not None
        }
        holder_ids.update(
            row["user_id"]
            for entry in records.values()
            for row in entry["community_members"]
        )
        return {
            "records": records,
            "established": established,
            "holders": len(holder_ids),
        }

    async def get_personal(self, guild_id: int, user_id: int) -> dict:
        personal = await self.bot.db.fetchall(
            """SELECT metric,value,achieved_at,period_key,display_name
               FROM record_personal_bests WHERE guild_id=? AND user_id=?""",
            (guild_id, user_id),
        )
        personal_by_metric = {row["metric"]: row for row in personal}
        current = await self.bot.db.fetchall(
            """SELECT metric,value,user_id FROM record_holders WHERE guild_id=?""",
            (guild_id,),
        )
        current_by_metric: dict[str, int] = {}
        held_metrics = set()
        for row in current:
            current_by_metric[row["metric"]] = max(
                current_by_metric.get(row["metric"], 0), row["value"]
            )
            if row["user_id"] == user_id:
                held_metrics.add(row["metric"])
        history_rows = await self.bot.db.fetchall(
            "SELECT metric,new_user_id FROM record_history WHERE guild_id=? AND new_user_id=?",
            (guild_id, user_id),
        )
        past_wins = sum(1 for row in history_rows if row["metric"] not in held_metrics)
        return {
            "personal": personal_by_metric,
            "current": current_by_metric,
            "held": held_metrics,
            "past_wins": past_wins,
        }

    async def get_history(self, guild_id: int, page: int, page_size: int = 5):
        total = await self.bot.db.fetchone(
            "SELECT COUNT(*) AS count FROM record_history WHERE guild_id=?",
            (guild_id,),
        )
        rows = await self.bot.db.fetchall(
            """SELECT metric,previous_user_id,new_user_id,previous_name,new_name,
                      previous_value,new_value,changed_at,period_key
               FROM record_history WHERE guild_id=? ORDER BY id DESC LIMIT ? OFFSET ?""",
            (guild_id, page_size, page * page_size),
        )
        return rows, total["count"] if total else 0

    async def set_channel(self, guild_id: int, channel_id: int) -> None:
        await self.bot.db.execute(
            """INSERT INTO record_announcement_config(guild_id,channel_id)
               VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id""",
            (guild_id, channel_id),
        )

    async def toggle_category(self, guild_id: int, category: str) -> None:
        if category not in {"general", "activity", "temporal", "community"}:
            raise ValueError(f"Catégorie de record inconnue: {category}")
        await self.ensure_config(guild_id)
        await self.bot.db.execute(
            f"UPDATE record_announcement_config SET {category}_enabled=1-{category}_enabled WHERE guild_id=?",
            (guild_id,),
        )

    async def announcement_config(self, guild_id: int):
        await self.ensure_config(guild_id)
        return await self.bot.db.fetchone(
            "SELECT * FROM record_announcement_config WHERE guild_id=?",
            (guild_id,),
        )

    async def flush_announcements(self) -> None:
        now = _now().isoformat()
        async with self.bot.db.transaction() as connection:
            pending = await _fetchall(
                connection,
                """SELECT p.*,c.channel_id,c.general_enabled,c.activity_enabled,
                          c.temporal_enabled,c.community_enabled
                   FROM record_pending_announcements p
                   JOIN record_announcement_config c ON c.guild_id=p.guild_id
                   WHERE p.not_before<=?""",
                (now,),
            )

        import discord

        from views.records_view import RecordAnnouncementView

        for row in pending:
            if not row["channel_id"] or not row[f"{row['category']}_enabled"]:
                await self.bot.db.execute(
                    """DELETE FROM record_pending_announcements
                       WHERE guild_id=? AND metric=? AND changed_at=?""",
                    (row["guild_id"], row["metric"], row["changed_at"]),
                )
                continue
            guild = self.bot.get_guild(row["guild_id"])
            channel = guild.get_channel(row["channel_id"]) if guild else None
            if not isinstance(channel, discord.TextChannel):
                log.error(
                    "Salon d'annonce de records introuvable pour le serveur %s.",
                    row["guild_id"],
                )
                continue
            try:
                view = RecordAnnouncementView(row)
                await channel.send(
                    view=view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                await self.bot.db.execute(
                    """DELETE FROM record_pending_announcements
                       WHERE guild_id=? AND metric=? AND changed_at=?""",
                    (row["guild_id"], row["metric"], row["changed_at"]),
                )
            except discord.HTTPException:
                log.exception(
                    "Échec de l'annonce du record %s sur le serveur %s.",
                    row["metric"],
                    row["guild_id"],
                )



