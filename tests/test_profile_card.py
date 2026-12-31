from types import SimpleNamespace

import pytest
from PIL import Image

from services.profile_stats import ActivityPoint, ProfileStats
from utils.image_generator import format_card_duration, generate_profile_card


def sample_stats(**changes):
    values = {
        "total_seconds": 0,
        "today_seconds": 0,
        "week_seconds": 0,
        "month_seconds": 0,
        "camera_seconds": 0,
        "stream_seconds": 0,
        "session_count": 0,
        "longest_session_seconds": 0,
        "average_session_seconds": 0,
        "activity": tuple(
            ActivityPoint(day, 0, index == 6)
            for index, day in enumerate(("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."))
        ),
        "next_tier_seconds": None,
        "last_tier_seconds": None,
        "position": None,
        "in_voice": False,
    }
    values.update(changes)
    return ProfileStats(**values)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0 min"),
        (272, "4m 32s"),
        (5025, "1h 23m"),
        (462730, "128h 32m"),
        (36_000_000, "10000h 0m"),
    ],
)
def test_card_duration_formatting(seconds, expected):
    assert format_card_duration(seconds) == expected


@pytest.mark.asyncio
async def test_profile_card_generation_dimensions_and_empty_state():
    member = SimpleNamespace(
        display_name="Nouveau membre",
        name="new_member",
        voice=None,
    )
    card = await generate_profile_card(member, sample_stats(next_tier_seconds=3600))
    image = Image.open(card)

    assert image.size == (1600, 900)
    assert image.mode == "RGB"
    assert image.getpixel((0, 0)) == (16, 16, 18)
