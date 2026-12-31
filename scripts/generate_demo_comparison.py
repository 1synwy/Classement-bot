import asyncio
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.comparison_stats import ComparisonStats
from services.profile_stats import ActivityPoint
from utils.comparison_image_generator import (
    ComparisonPerson,
    generate_comparison_image,
)


class DemoAvatar:
    def __init__(self, letter: str):
        self.letter = letter

    def with_size(self, size: int):
        return self

    async def read(self) -> bytes:
        image = Image.new("RGB", (256, 256), (32, 32, 36))
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(
            str(ROOT / "assets" / "fonts" / "Inter[opsz,wght].ttf"), 112
        )
        font.set_variation_by_axes([24, 600])
        bounds = draw.textbbox((0, 0), self.letter, font=font)
        x = (256 - (bounds[2] - bounds[0])) // 2 - bounds[0]
        y = (256 - (bounds[3] - bounds[1])) // 2 - bounds[1]
        draw.text((x, y), self.letter, font=font, fill=(245, 245, 247))
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()


def _stats(
    total: int = 0,
    today: int = 0,
    week: int = 0,
    month: int = 0,
    sessions: int = 0,
    longest: int = 0,
    average: int = 0,
    camera: int = 0,
    stream: int = 0,
    rank: int | None = None,
    activity: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0),
) -> ComparisonStats:
    points = tuple(
        ActivityPoint(label, seconds, index == 6)
        for index, (label, seconds) in enumerate(
            zip(("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."), activity)
        )
    )
    return ComparisonStats(
        total_seconds=total,
        today_seconds=today,
        week_seconds=week,
        month_seconds=month,
        session_count=sessions,
        longest_session_seconds=longest,
        average_session_seconds=average,
        camera_seconds=camera,
        stream_seconds=stream,
        global_rank=rank,
        selected_seconds=total,
        selected_sessions=sessions,
        selected_longest_seconds=longest,
        selected_average_seconds=average,
        activity=points,
    )


def _person(user_id: int, name: str, username: str, letter: str, stats: ComparisonStats):
    member = SimpleNamespace(
        id=user_id,
        name=username,
        display_name=name,
        display_avatar=DemoAvatar(letter),
        voice=None,
    )
    return ComparisonPerson(member, stats, stats.activity)


async def _save(name: str, left: ComparisonPerson, right: ComparisonPerson, activity=False):
    image = await generate_comparison_image(left, right, "all", activity=activity)
    path = ROOT / "preview" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(image.getvalue())
    print(f"Generated {path}")


async def main() -> None:
    await _save(
        "compare_normal.png",
        _person(1, "Nas", "nas", "N", _stats(
            total=128 * 3600 + 32 * 60, today=3 * 3600 + 24 * 60,
            week=24 * 3600 + 12 * 60, month=86 * 3600 + 45 * 60,
            sessions=84, longest=6 * 3600 + 32 * 60, average=90 * 60,
            camera=12 * 3600 + 24 * 60, stream=8 * 3600 + 42 * 60,
            rank=12, activity=(7200, 14400, 3600, 18000, 7200, 21600, 12240),
        )),
        _person(2, "Mika", "mika", "M", _stats(
            total=96 * 3600 + 14 * 60, today=2 * 3600 + 18 * 60,
            week=18 * 3600 + 32 * 60, month=62 * 3600,
            sessions=62, longest=5 * 3600 + 15 * 60, average=88 * 60,
            camera=8 * 3600, stream=4 * 3600 + 20 * 60,
            rank=18, activity=(3600, 10800, 7200, 14400, 3600, 18000, 7200),
        )),
    )
    await _save(
        "compare_equal.png",
        _person(3, "Égalité", "egalite", "E", _stats(
            total=7200, today=1800, week=7200, month=7200,
            sessions=4, longest=3600, average=1800, rank=1,
            activity=(900, 1800, 0, 1200, 2400, 1800, 900),
        )),
        _person(4, "Égalité deux", "egalite_two", "E", _stats(
            total=7200, today=1800, week=7200, month=7200,
            sessions=4, longest=3600, average=1800, rank=2,
            activity=(900, 1800, 0, 1200, 2400, 1800, 900),
        )),
    )
    await _save(
        "compare_empty.png",
        _person(5, "Nouveau membre", "new_user", "N", _stats()),
        _person(6, "Membre récent", "recent_user", "R", _stats()),
    )
    huge = 14_208 * 3600 + 15 * 60
    await _save(
        "compare_extreme.png",
        _person(7, "とても長い表示名を持つユーザーによる統計表示を確認するための長い名前", "cjk_user", "C", _stats(
            total=huge, today=20 * 3600, week=130 * 3600,
            month=490 * 3600, sessions=24_000, longest=95 * 3600,
            average=huge // 24_000, camera=1900 * 3600,
            stream=1400 * 3600, rank=None,
            activity=(3600, 0, 28800, 3600, 21600, 36000, 0),
        )),
        _person(8, "Nouveau", "new_user_2", "N", _stats(
            total=300, today=300, week=300, month=300,
            sessions=1, longest=300, average=300, rank=900,
            activity=(0, 0, 0, 0, 300, 0, 0),
        )),
    )
    await _save(
        "compare_activity.png",
        _person(9, "Nas", "nas", "N", _stats(
            total=128 * 3600, sessions=84, rank=12,
            activity=(7200, 14400, 3600, 18000, 7200, 21600, 12240),
        )),
        _person(10, "Mika", "mika", "M", _stats(
            total=96 * 3600, sessions=62, rank=18,
            activity=(3600, 10800, 7200, 14400, 3600, 18000, 7200),
        )),
        activity=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
