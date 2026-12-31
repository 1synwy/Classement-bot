import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.rank_stats import PeriodRank, RankData, RankSnapshot, RankedMember
from utils.rank_image_generator import generate_rank_card


PREVIEW_DIR = ROOT / "preview"
PERIODS = ("day", "week", "month", "all")


def _sample_data(position: int, participants: int, *, seconds: int = 36_000):
    members = tuple(
        RankedMember(1000 + index, max(0, seconds + (position - index) * 1800), index)
        for index in range(1, participants + 1)
    )
    selected = members[position - 1] if position else None
    period_stats = {
        period: PeriodRank(
            period=period,
            period_key="all" if period == "all" else "2026-12-28",
            position=position or None,
            participants=participants,
            seconds=selected.seconds if selected else 0,
            position_change=None,
        )
        for period in PERIODS
    }
    start = max(0, min(position - 3, participants - 5)) if position else 0
    visible = members[start:min(participants, start + 5)] if position else ()
    return RankData(
        periods=period_stats,
        selected_rows=members,
        selected_position=position or None,
        selected_seconds=selected.seconds if selected else 0,
        competitors=visible,
        evolution={
            period: tuple(
                RankSnapshot(f"2026-12-{day:02d}", rank)
                for day, rank in zip((25, 26, 27, 28, 29, 30, 31), (9, 8, 8, 7, 6, 5, 4))
            )
            for period in PERIODS
        },
    )


def _member(stats: RankData, name: str):
    user_id = stats.selected_rows[stats.selected_position - 1].user_id if stats.selected_position else 9999
    return SimpleNamespace(
        id=user_id,
        name="rank_user",
        display_name=name,
        display_avatar=None,
        voice=None,
    )


async def _save(name: str, stats: RankData, display_name: str, page: str = "main"):
    member = _member(stats, display_name)
    people = {
        row.user_id: {
            "name": display_name if row.user_id == member.id else f"Membre {row.position}",
            "member": member,
        }
        for row in stats.competitors
    }
    people[member.id] = {"name": display_name, "member": member}
    image = await generate_rank_card(member, stats, people, "all", view=page)
    (PREVIEW_DIR / name).write_bytes(image.getvalue())


async def main():
    PREVIEW_DIR.mkdir(exist_ok=True)
    first = _sample_data(1, 8)
    middle = _sample_data(6, 11, seconds=36_000_000)
    last = _sample_data(5, 5)
    empty = _sample_data(0, 0)
    objectives = _sample_data(8, 12)

    await _save("rank_first.png", first, "Premier")
    await _save("rank_middle.png", middle, "陳小龍")
    await _save("rank_last.png", last, "Dernier")
    await _save("rank_empty.png", empty, "Sans activité")
    await _save("rank_evolution.png", middle, "陳小龍", "evolution")
    await _save("rank_objectives.png", objectives, "Objectifs", "objectives")


if __name__ == "__main__":
    asyncio.run(main())
