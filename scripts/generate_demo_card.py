import asyncio
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.profile_stats import ActivityPoint, ProfileStats
from utils.image_generator import generate_profile_card


class DemoAvatar:
    def __init__(self, letter: str):
        self.letter = letter

    def with_size(self, size: int):
        return self

    async def read(self) -> bytes:
        image = Image.new("RGB", (256, 256), (32, 32, 36))
        draw = ImageDraw.Draw(image)
        draw.ellipse((18, 18, 238, 238), outline=(70, 70, 76), width=4)
        font_path = ROOT / "assets" / "fonts" / "Inter[opsz,wght].ttf"
        selected_font = ImageFont.truetype(str(font_path), 112)
        selected_font.set_variation_by_axes([24, 600])
        bounds = draw.textbbox((0, 0), self.letter, font=selected_font)
        x = (256 - (bounds[2] - bounds[0])) // 2 - bounds[0]
        y = (256 - (bounds[3] - bounds[1])) // 2 - bounds[1]
        draw.text((x, y), self.letter, font=selected_font, fill=(245, 245, 247))
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()


def _activity(values: tuple[int, ...]) -> tuple[ActivityPoint, ...]:
    labels = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
    return tuple(
        ActivityPoint(label, seconds, index == 6)
        for index, (label, seconds) in enumerate(zip(labels, values))
    )


def _member(name: str, username: str, letter: str):
    return SimpleNamespace(
        display_name=name,
        name=username,
        display_avatar=DemoAvatar(letter),
        voice=None,
    )


async def _save(name: str, member, stats: ProfileStats) -> None:
    output = await generate_profile_card(member, stats)
    path = ROOT / "preview" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(output.getvalue())
    print(f"Generated {path}")


async def main() -> None:
    empty = ProfileStats(
        total_seconds=0,
        today_seconds=0,
        week_seconds=0,
        month_seconds=0,
        camera_seconds=0,
        stream_seconds=0,
        session_count=0,
        longest_session_seconds=0,
        average_session_seconds=0,
        activity=_activity((0, 0, 0, 0, 0, 0, 0)),
        next_tier_seconds=3600,
        last_tier_seconds=1000 * 3600,
        position=None,
        in_voice=False,
    )
    normal = ProfileStats(
        total_seconds=128 * 3600 + 32 * 60 + 10,
        today_seconds=3 * 3600 + 24 * 60,
        week_seconds=24 * 3600 + 12 * 60,
        month_seconds=86 * 3600 + 45 * 60,
        camera_seconds=12 * 3600 + 24 * 60,
        stream_seconds=8 * 3600 + 42 * 60,
        session_count=99,
        longest_session_seconds=6 * 3600 + 32 * 60,
        average_session_seconds=77 * 60,
        activity=_activity((8640, 14400, 0, 20520, 11520, 19800, 12240)),
        next_tier_seconds=150 * 3600,
        last_tier_seconds=1000 * 3600,
        position=12,
        in_voice=True,
    )
    extreme_total = 10_000 * 3600 + 59 * 60 + 12
    extreme = ProfileStats(
        total_seconds=extreme_total,
        today_seconds=18 * 3600 + 20 * 60,
        week_seconds=118 * 3600 + 42 * 60,
        month_seconds=420 * 3600 + 12 * 60,
        camera_seconds=1200 * 3600,
        stream_seconds=845 * 3600,
        session_count=25000,
        longest_session_seconds=72 * 3600 + 18 * 60,
        average_session_seconds=extreme_total // 25000,
        activity=_activity((3600, 14400, 25200, 10800, 28800, 18000, 66000)),
        next_tier_seconds=None,
        last_tier_seconds=1000 * 3600,
        position=None,
        in_voice=False,
    )

    await _save(
        "profile_empty.png",
        _member("Nouveau membre", "new_member", "N"),
        empty,
    )
    await _save(
        "profile_normal.png",
        _member("Nas", "nas", "N"),
        normal,
    )
    await _save(
        "profile_extreme.png",
        _member(
            "Un pseudonyme volontairement très long pour tester les limites",
            "member_with_a_very_long_username_0001",
            "M",
        ),
        extreme,
    )


if __name__ == "__main__":
    asyncio.run(main())
