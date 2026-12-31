from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services.periods import period_key
from services.ranking import RANK_PERIODS, rankings


PARIS = ZoneInfo("Europe/Paris")


@dataclass(frozen=True)
class RankedMember:
    user_id: int
    seconds: int
    position: int


@dataclass(frozen=True)
class PeriodRank:
    period: str
    period_key: str
    position: int | None
    participants: int
    seconds: int
    position_change: int | None


@dataclass(frozen=True)
class RankSnapshot:
    date: str
    position: int


@dataclass(frozen=True)
class RankData:
    periods: dict[str, PeriodRank]
    selected_rows: tuple[RankedMember, ...]
    selected_position: int | None
    selected_seconds: int
    competitors: tuple[RankedMember, ...]
    evolution: dict[str, tuple[RankSnapshot, ...]]


async def load_rank_data(
    db,
    guild_id: int,
    user_id: int,
    selected_period: str,
    now: datetime | None = None,
) -> RankData:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local_today = now.astimezone(PARIS).date()
    history_start = datetime.combine(
        local_today - timedelta(days=6), datetime.min.time(), PARIS
    ).astimezone(timezone.utc)
    current = await rankings(db, guild_id, RANK_PERIODS, now)

    history_rows = await db.fetchall(
        """WITH ranked AS (
               SELECT period,period_key,snapshot_at,user_id,seconds,
                      ROW_NUMBER() OVER (
                          PARTITION BY period,period_key,snapshot_at
                          ORDER BY seconds DESC,user_id ASC
                      ) AS position
               FROM leaderboard_snapshot
               WHERE guild_id=? AND snapshot_at>=? AND snapshot_at<=?
           )
           SELECT period,period_key,snapshot_at,position
           FROM ranked WHERE user_id=? ORDER BY snapshot_at""",
        (
            guild_id,
            history_start.isoformat(),
            now.isoformat(),
            user_id,
        ),
    )
    history_by_period: dict[str, list] = {period: [] for period in RANK_PERIODS}
    for row in history_rows:
        if row["period"] in history_by_period:
            history_by_period[row["period"]].append(row)

    period_stats = {}
    for period in RANK_PERIODS:
        rows = current[period]
        current_position = next(
            (
                index
                for index, (ranked_user, _) in enumerate(rows, start=1)
                if ranked_user == user_id
            ),
            None,
        )
        seconds = next(
            (value for ranked_user, value in rows if ranked_user == user_id),
            0,
        )
        key = period_key(period, now)
        snapshots = [
            row for row in history_by_period[period]
            if row["period_key"] == key
        ]
        previous_position = int(snapshots[-1]["position"]) if snapshots else None
        change = (
            previous_position - current_position
            if previous_position is not None and current_position is not None
            else None
        )
        period_stats[period] = PeriodRank(
            period=period,
            period_key=key,
            position=current_position,
            participants=len(rows),
            seconds=seconds,
            position_change=change,
        )

    selected_rank = period_stats[selected_period]
    rows = current[selected_period]
    selected_index = selected_rank.position - 1 if selected_rank.position else None
    if selected_index is None:
        competitors = ()
    else:
        start = max(0, min(selected_index - 2, len(rows) - 5))
        end = min(len(rows), start + 5)
        competitors = tuple(
            RankedMember(user_id=ranked_user, seconds=seconds, position=index)
            for index, (ranked_user, seconds) in enumerate(
                rows[start:end], start=start + 1
            )
        )
    goal_positions = set(range(1, min(len(rows), 10) + 1))
    if selected_rank.position:
        goal_positions.add(
            2 if selected_rank.position == 1 and len(rows) > 1
            else selected_rank.position - 1
        )
    selected_rows = tuple(
        RankedMember(user_id=ranked_user, seconds=seconds, position=index)
        for index, (ranked_user, seconds) in enumerate(rows, start=1)
        if index in goal_positions
    )

    evolution = {}
    for period in RANK_PERIODS:
        key = period_key(period, now)
        points = [
            RankSnapshot(
                date=datetime.fromisoformat(row["snapshot_at"])
                .astimezone(PARIS)
                .date()
                .isoformat(),
                position=int(row["position"]),
            )
            for row in history_by_period[period]
            if row["period_key"] == key
        ]
        current_rank = period_stats[period]
        if current_rank.position is not None:
            today = local_today.isoformat()
            current_point = RankSnapshot(today, current_rank.position)
            if points and points[-1].date == today:
                points[-1] = current_point
            else:
                points.append(current_point)
        evolution[period] = tuple(points)
    return RankData(
        periods=period_stats,
        selected_rows=selected_rows,
        selected_position=selected_rank.position,
        selected_seconds=selected_rank.seconds,
        competitors=competitors,
        evolution=evolution,
    )
