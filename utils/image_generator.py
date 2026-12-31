import math
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import discord
from PIL import Image, ImageDraw, ImageFont

from services.profile_stats import ProfileStats
from ui.theme import THEME


BASE_DIR = Path(__file__).resolve().parent.parent
SCALE = THEME.profile_render_scale
WIDTH = THEME.profile_width
HEIGHT = THEME.profile_height
MARGIN = THEME.profile_margin
FONT_PATH = BASE_DIR / "assets" / "fonts" / "Inter[opsz,wght].ttf"
CJK_FONT_PATHS = {
    "japanese": (
        Path("C:/Windows/Fonts/YuGothM.ttc"),
        Path("C:/Windows/Fonts/msgothic.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ),
    "korean": (
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ),
    "chinese": (
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simsun.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ),
}
CJK_BOLD_FONT_PATHS = {
    "japanese": (Path("C:/Windows/Fonts/YuGothB.ttc"),),
    "korean": (Path("C:/Windows/Fonts/malgunbd.ttf"),),
    "chinese": (Path("C:/Windows/Fonts/msyhbd.ttc"),),
}
FALLBACK_FONTS = (
    (Path("C:/Windows/Fonts/segoeui.ttf"), 400),
    (Path("C:/Windows/Fonts/segoeuib.ttf"), 700),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), 400),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), 700),
)
_AVATAR_CACHE: OrderedDict[str, bytes] = OrderedDict()
_AVATAR_CACHE_LIMIT = 64


def px(value: float) -> int:
    return int(round(value * SCALE))


def _text_script(value: str) -> str | None:
    if any("\uac00" <= char <= "\ud7af" or "\u1100" <= char <= "\u11ff" for char in value):
        return "korean"
    if any(
        "\u3040" <= char <= "\u30ff"
        or "\u31f0" <= char <= "\u31ff"
        or "\uff66" <= char <= "\uff9f"
        for char in value
    ):
        return "japanese"
    if any("\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff" for char in value):
        return "chinese"
    return None


@lru_cache(maxsize=128)
def font(size: int, weight: int = 400, script: str | None = None) -> ImageFont.FreeTypeFont:
    if script:
        paths = (
            CJK_BOLD_FONT_PATHS.get(script, ()) + CJK_FONT_PATHS.get(script, ())
            if weight >= 600
            else CJK_FONT_PATHS.get(script, ())
        )
        for path in paths:
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), px(size))
                except OSError:
                    continue
    if FONT_PATH.is_file():
        loaded = ImageFont.truetype(str(FONT_PATH), px(size))
        loaded.set_variation_by_axes([min(32, max(14, size)), weight])
        return loaded
    for path, supported_weight in FALLBACK_FONTS:
        if path.is_file() and (weight < 600 or supported_weight >= 600):
            try:
                return ImageFont.truetype(str(path), px(size))
            except OSError:
                continue
    return ImageFont.load_default(size=px(size))


def font_for_text(value: str, size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    return font(size, weight, _text_script(value))


def format_card_duration(seconds: int | float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m" + (f" {secs}s" if secs else "")
    return f"{secs}s" if secs else "0 min"


def _text_width(draw: ImageDraw.ImageDraw, value: str, selected_font: ImageFont.ImageFont) -> int:
    box = draw.textbbox((0, 0), value, font=selected_font, anchor="lt")
    return box[2] - box[0]


def _fit_text(
    draw: ImageDraw.ImageDraw,
    value: str,
    max_width: int,
    size: int,
    weight: int,
    minimum_size: int = 12,
) -> tuple[str, ImageFont.ImageFont]:
    selected = value
    for current_size in range(size, minimum_size - 1, -1):
        selected_font = font_for_text(selected, current_size, weight)
        if _text_width(draw, selected, selected_font) <= px(max_width):
            return selected, selected_font

    selected_font = font_for_text(selected, minimum_size, weight)
    suffix = "..."
    while selected and _text_width(draw, selected + suffix, selected_font) > px(max_width):
        selected = selected[:-1]
    return selected + suffix, selected_font


def _draw_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    value: str,
    size: int,
    color: tuple[int, int, int],
    weight: int = 400,
    max_width: float | None = None,
    align: str = "left",
    minimum_size: int = 12,
) -> None:
    selected_font = font_for_text(value, size, weight)
    if max_width is not None:
        value, selected_font = _fit_text(
            draw, value, px(max_width) / SCALE, size, weight, minimum_size
        )
    width = _text_width(draw, value, selected_font)
    if align == "right":
        x -= width / SCALE
    elif align == "center":
        x -= width / (2 * SCALE)
    draw.text((px(x), px(y)), value, font=selected_font, fill=color, anchor="lt")


def _rounded_card(
    draw: ImageDraw.ImageDraw,
    bounds: tuple[float, float, float, float],
    radius: int,
    fill: tuple[int, int, int],
) -> None:
    scaled = tuple(px(value) for value in bounds)
    draw.rounded_rectangle(
        scaled,
        radius=px(radius),
        fill=fill,
        outline=THEME.card_border,
        width=px(1),
    )


def _line(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    color: tuple[int, int, int],
    width: float = 1,
) -> None:
    draw.line([(px(x), px(y)) for x, y in points], fill=color, width=px(width), joint="curve")


def _draw_wave_header(draw: ImageDraw.ImageDraw) -> None:
    left, right = 630, 1350
    for wave in range(5):
        points = []
        for x in range(left, right + 1, 3):
            phase = (x - left) / 58 + wave * 0.62
            secondary = math.sin((x - left) / 21 + wave) * 4
            y = 144 + math.sin(phase) * (8 + wave * 1.2) + secondary
            points.append((x, y))
        color = THEME.card_border if wave % 2 == 0 else THEME.card_surface_secondary
        _line(draw, points, color, 0.8)


def _draw_icon(
    draw: ImageDraw.ImageDraw,
    name: str,
    x: float,
    y: float,
    size: float,
    color: tuple[int, int, int] | None = None,
) -> None:
    color = color or THEME.card_text_secondary
    stroke = 1.6
    left, top, right, bottom = x, y, x + size, y + size

    def ellipse(box, outline=color, width=stroke):
        draw.ellipse(tuple(px(value) for value in box), outline=outline, width=px(width))

    def rect(box, radius=2):
        draw.rounded_rectangle(
            tuple(px(value) for value in box),
            radius=px(radius),
            outline=color,
            width=px(stroke),
        )

    def line(points):
        _line(draw, points, color, stroke)

    if name in {"clock", "average"}:
        ellipse((left + 2, top + 2, right - 2, bottom - 2))
        line([(x + size * 0.5, y + size * 0.23), (x + size * 0.5, y + size * 0.5)])
        line([(x + size * 0.5, y + size * 0.5), (x + size * 0.72, y + size * 0.62)])
        if name == "average":
            line([(x + size * 0.2, y + size * 0.04), (x + size * 0.8, y + size * 0.04)])
    elif name in {"calendar", "month"}:
        rect((left + 2, top + 4, right - 2, bottom - 2), 3)
        line([(left + 2, top + 9), (right - 2, top + 9)])
        line([(left + 7, top + 1), (left + 7, top + 7)])
        line([(right - 7, top + 1), (right - 7, top + 7)])
        if name == "month":
            ellipse((left + 7, top + 14, left + 9, top + 16), width=1)
            ellipse((left + 14, top + 14, left + 16, top + 16), width=1)
            ellipse((left + 21, top + 14, left + 23, top + 16), width=1)
    elif name == "week":
        for index, height in enumerate((8, 14, 10, 19)):
            bx = left + 3 + index * 6
            draw.rounded_rectangle(
                (px(bx), px(bottom - 3 - height), px(bx + 3), px(bottom - 3)),
                radius=px(1.5),
                fill=color,
            )
    elif name == "camera":
        rect((left + 2, top + 6, right - 2, bottom - 3), 3)
        line([(left + 6, top + 6), (left + 9, top + 3), (left + 15, top + 3), (left + 18, top + 6)])
        ellipse((left + 9, top + 9, left + 17, top + 17), width=1.4)
    elif name == "stream":
        line([(left + 4, top + 3), (left + 4, bottom - 3), (right - 3, bottom - 3)])
        draw.polygon(
            [(px(left + 9), px(top + 7)), (px(left + 9), px(top + 19)), (px(right - 5), px(top + 13))],
            outline=color,
        )
    elif name == "sessions":
        for row in range(3):
            cy = top + 4 + row * 7
            ellipse((left + 2, cy, left + 6, cy + 4), width=1.2)
            line([(left + 10, cy + 2), (right - 2, cy + 2)])
    elif name == "record":
        ellipse((left + 3, top + 2, right - 3, bottom - 6))
        line([(left + 7, bottom - 7), (left + 5, bottom - 1), (left + 12, bottom - 4)])
        line([(right - 7, bottom - 7), (right - 5, bottom - 1), (right - 12, bottom - 4)])


async def fetch_avatar(member: discord.Member | discord.User | None) -> Image.Image | None:
    avatar = getattr(member, "display_avatar", None) if member else None
    if avatar is None:
        return None
    try:
        asset = avatar.with_size(256)
        cache_key = str(asset)
        data = _AVATAR_CACHE.get(cache_key)
        if data is None:
            data = await asset.read()
            _AVATAR_CACHE[cache_key] = data
            _AVATAR_CACHE.move_to_end(cache_key)
            while len(_AVATAR_CACHE) > _AVATAR_CACHE_LIMIT:
                _AVATAR_CACHE.popitem(last=False)
        else:
            _AVATAR_CACHE.move_to_end(cache_key)
        return Image.open(BytesIO(data)).convert("RGBA")
    except (discord.HTTPException, OSError, ValueError):
        return None


def _draw_avatar(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    avatar: Image.Image | None,
    member_name: str,
) -> None:
    x, y, diameter = 88, 92, 112
    if avatar is not None:
        avatar = avatar.resize((px(diameter), px(diameter)), Image.Resampling.LANCZOS)
        mask = Image.new("L", avatar.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, avatar.width - 1, avatar.height - 1), fill=255)
        image.paste(avatar, (px(x), px(y)), mask)
    else:
        draw.ellipse(
            (px(x), px(y), px(x + diameter), px(y + diameter)),
            fill=THEME.card_surface_secondary,
        )
        initials = "".join(part[0] for part in member_name.split()[:2]).upper() or "?"
        _draw_text(
            draw, x + diameter / 2, y + 37, initials, 30,
            THEME.card_text_secondary, 600, max_width=80, align="center",
        )
    draw.ellipse(
        (px(x - 2), px(y - 2), px(x + diameter + 2), px(y + diameter + 2)),
        outline=THEME.card_border,
        width=px(2),
    )


def _draw_stat_card(
    draw: ImageDraw.ImageDraw,
    x: float,
    title: str,
    value: str,
    icon: str,
) -> None:
    y, width, height = 236, 344, 148
    _rounded_card(draw, (x, y, x + width, y + height), 20, THEME.card_surface_secondary)
    _draw_icon(draw, icon, x + 24, y + 25, 24)
    _draw_text(draw, x + 64, y + 24, title, 17, THEME.card_text_secondary, 500, max_width=width - 88)
    _draw_text(
        draw, x + 24, y + 78, value, 31, THEME.card_text, 600,
        max_width=width - 48, minimum_size=20,
    )


def _draw_activity_card(draw: ImageDraw.ImageDraw, stats: ProfileStats) -> None:
    x, y, width, height = 88, 408, 874, 284
    _rounded_card(draw, (x, y, x + width, y + height), 20, THEME.card_surface)
    _draw_text(draw, x + 28, y + 22, "Activité vocale", 22, THEME.card_text, 600)
    _draw_text(draw, x + 28, y + 54, "7 derniers jours", 14, THEME.card_text_secondary, 400)

    plot_left, plot_right = x + 34, x + width - 34
    plot_top, plot_bottom = y + 100, y + 218
    for fraction in (0, 1 / 3, 2 / 3, 1):
        grid_y = plot_top + (plot_bottom - plot_top) * fraction
        _line(draw, [(plot_left, grid_y), (plot_right, grid_y)], THEME.card_border, 0.7)

    maximum = max((point.seconds for point in stats.activity), default=0)
    if maximum == 0:
        _draw_text(
            draw, (plot_left + plot_right) / 2, plot_top + 42,
            "Aucune activité enregistrée", 17, THEME.card_text_muted, 400,
            max_width=plot_right - plot_left - 40, align="center",
        )
    else:
        slot = (plot_right - plot_left) / 7
        bar_width = 42
        for index, point in enumerate(stats.activity):
            center = plot_left + slot * (index + 0.5)
            bar_height = (plot_bottom - plot_top - 6) * point.seconds / maximum
            if point.seconds:
                bar_height = max(2, bar_height)
                bar_color = THEME.card_progress if point.is_today else THEME.card_text_muted
                draw.rounded_rectangle(
                    (
                        px(center - bar_width / 2),
                        px(plot_bottom - bar_height),
                        px(center + bar_width / 2),
                        px(plot_bottom),
                    ),
                    radius=px(bar_width / 2),
                    fill=bar_color,
                )

    slot = (plot_right - plot_left) / 7
    for index, point in enumerate(stats.activity):
        center = plot_left + slot * (index + 0.5)
        _draw_text(
            draw, center, y + 240, point.label, 15,
            THEME.card_text_secondary if point.is_today else THEME.card_text_muted,
            500, max_width=slot - 4, align="center",
        )


def _draw_activity_details(draw: ImageDraw.ImageDraw, stats: ProfileStats) -> None:
    x, y, width, height = 978, 408, 534, 284
    _rounded_card(draw, (x, y, x + width, y + height), 20, THEME.card_surface)
    _draw_text(draw, x + 28, y + 22, "Détails de l'activité", 22, THEME.card_text, 600)
    average = format_card_duration(stats.average_session_seconds)
    rows = (
        ("camera", "Caméra", format_card_duration(stats.camera_seconds)),
        ("stream", "Stream", format_card_duration(stats.stream_seconds)),
        ("sessions", "Sessions", f"{stats.session_count:,}".replace(",", " ")),
        ("record", "Record personnel", format_card_duration(stats.longest_session_seconds)),
        ("average", "Durée moyenne", average),
    )
    first_y = y + 70
    row_height = 39
    for index, (icon, label, value) in enumerate(rows):
        row_y = first_y + index * row_height
        _draw_icon(draw, icon, x + 28, row_y + 2, 18)
        _draw_text(
            draw, x + 58, row_y + 1, label, 16, THEME.card_text_secondary, 400,
            max_width=190,
        )
        _draw_text(
            draw, x + width - 28, row_y + 1, value, 17, THEME.card_text, 500,
            max_width=width - 300, align="right", minimum_size=12,
        )
        if index < len(rows) - 1:
            _line(
                draw,
                [(x + 58, row_y + 30), (x + width - 28, row_y + 30)],
                THEME.card_border,
                0.7,
            )


def _draw_progress(draw: ImageDraw.ImageDraw, stats: ProfileStats) -> None:
    x, y, width, height = 88, 716, 1424, 96
    _rounded_card(draw, (x, y, x + width, y + height), 20, THEME.card_surface)
    left = x + 28
    right = x + width - 28
    total = stats.total_seconds
    if stats.next_tier_seconds is not None:
        target = stats.next_tier_seconds
        percent = min(100, max(0, round(total / target * 100))) if target else 0
        title = f"Prochain palier : {format_card_duration(target)}"
        left_detail = f"{format_card_duration(total)} sur {format_card_duration(target)}"
        right_detail = f"{format_card_duration(max(0, target - total))} restantes"
        progress = min(1.0, max(0.0, total / target)) if target else 0
    elif stats.last_tier_seconds is not None:
        target = stats.last_tier_seconds
        percent = 100
        title = "Dernier palier atteint"
        left_detail = f"{format_card_duration(total)} au total"
        right_detail = "Tous les paliers sont atteints"
        progress = 1.0
    else:
        percent = None
        title = "Aucun palier configuré"
        left_detail = f"{format_card_duration(total)} au total"
        right_detail = "Ajoutez un palier pour suivre la progression"
        progress = 0.0

    _draw_text(draw, left, y + 14, title, 17, THEME.card_text, 500, max_width=850)
    _draw_text(
        draw, right, y + 14, f"{percent}%" if percent is not None else "N/A",
        17, THEME.card_text_secondary, 500, max_width=100, align="right",
    )
    bar_left, bar_right = left, right
    bar_top, bar_height = y + 42, 14
    draw.rounded_rectangle(
        (px(bar_left), px(bar_top), px(bar_right), px(bar_top + bar_height)),
        radius=px(bar_height / 2),
        fill=THEME.card_border,
    )
    if progress > 0:
        fill_right = bar_left + (bar_right - bar_left) * progress
        draw.rounded_rectangle(
            (px(bar_left), px(bar_top), px(fill_right), px(bar_top + bar_height)),
            radius=px(bar_height / 2),
            fill=THEME.card_progress,
        )
    _draw_text(draw, left, y + 66, left_detail, 15, THEME.card_text_secondary, 400, max_width=650)
    _draw_text(
        draw, right, y + 66, right_detail, 15, THEME.card_text_muted, 400,
        max_width=500, align="right",
    )


async def generate_profile_card(member, stats: ProfileStats) -> BytesIO:
    image = Image.new("RGB", (px(WIDTH), px(HEIGHT)), THEME.card_background)
    noise = Image.effect_noise((WIDTH, HEIGHT), 12).resize(
        image.size, Image.Resampling.NEAREST
    ).convert("RGB")
    surface = Image.new("RGB", image.size, THEME.card_surface)
    surface_texture = Image.blend(surface, noise, 0.018)
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (px(MARGIN), px(MARGIN), px(WIDTH - MARGIN), px(HEIGHT - MARGIN)),
        radius=px(28),
        fill=255,
    )
    image.paste(surface_texture, (0, 0), mask)
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (px(MARGIN), px(MARGIN), px(WIDTH - MARGIN), px(HEIGHT - MARGIN)),
        radius=px(28),
        outline=THEME.card_border,
        width=px(1),
    )
    _draw_wave_header(draw)
    avatar = await fetch_avatar(member)
    display_name = getattr(member, "display_name", "Membre")
    username = getattr(member, "name", "utilisateur")
    _draw_avatar(image, draw, avatar, display_name)
    _draw_text(
        draw, 228, 102, display_name, 32, THEME.card_text, 700,
        max_width=1050, minimum_size=18,
    )
    _draw_text(draw, 230, 146, f"@{username}", 16, THEME.card_text_secondary, 400, max_width=700)
    if stats.in_voice:
        draw.ellipse((px(230), px(178), px(238), px(186)), fill=THEME.card_text)
        _draw_text(draw, 248, 173, "En vocal", 13, THEME.card_text_secondary, 500)

    badge_left, badge_top, badge_width, badge_height = 1378, 116, 134, 48
    _rounded_card(
        draw,
        (badge_left, badge_top, badge_left + badge_width, badge_top + badge_height),
        16,
        THEME.card_surface_secondary,
    )
    position_text = f"#{stats.position}" if stats.position is not None else "Non classé"
    _draw_text(
        draw, badge_left + badge_width / 2, badge_top + 13,
        position_text, 16, THEME.card_text, 600,
        max_width=badge_width - 20, align="center",
    )

    cards = (
        ("Temps total", format_card_duration(stats.total_seconds), "clock"),
        ("Aujourd'hui", format_card_duration(stats.today_seconds), "calendar"),
        ("Cette semaine", format_card_duration(stats.week_seconds), "week"),
        ("Ce mois", format_card_duration(stats.month_seconds), "month"),
    )
    for index, (title, value, icon) in enumerate(cards):
        _draw_stat_card(draw, 88 + index * 360, title, value, icon)

    _draw_activity_card(draw, stats)
    _draw_activity_details(draw, stats)
    _draw_progress(draw, stats)

    final_image = image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    output = BytesIO()
    final_image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output
