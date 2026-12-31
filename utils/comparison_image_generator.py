import asyncio
from dataclasses import dataclass
from io import BytesIO

import discord
from PIL import Image, ImageDraw, ImageFont

from services.comparison_stats import ComparisonStats
from services.profile_stats import ActivityPoint
from ui.theme import THEME
from utils.image_generator import fetch_avatar, font_for_text, format_card_duration


SCALE = THEME.comparison_render_scale
WIDTH = THEME.comparison_width
HEIGHT = THEME.comparison_height


@dataclass(frozen=True)
class ComparisonPerson:
    member: discord.Member | discord.User
    stats: ComparisonStats
    activity: tuple[ActivityPoint, ...] = ()


def _px(value: float) -> int:
    return int(round(value * SCALE))


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    bounds = draw.textbbox((0, 0), text, font=font, anchor="lt")
    return bounds[2] - bounds[0]


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: float,
    size: int,
    weight: int,
    minimum_size: int = 12,
) -> tuple[str, ImageFont.ImageFont]:
    selected = text
    for current_size in range(size, minimum_size - 1, -1):
        selected_font = font_for_text(selected, current_size, weight)
        if _text_width(draw, selected, selected_font) <= _px(max_width):
            return selected, selected_font
    selected_font = font_for_text(selected, minimum_size, weight)
    while selected and _text_width(draw, selected + "...", selected_font) > _px(max_width):
        selected = selected[:-1]
    return selected + "...", selected_font


def _text(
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
            draw, value, max_width, size, weight, minimum_size
        )
    width = _text_width(draw, value, selected_font)
    if align == "right":
        x -= width / SCALE
    elif align == "center":
        x -= width / (2 * SCALE)
    draw.text((_px(x), _px(y)), value, font=selected_font, fill=color, anchor="lt")


def _panel(
    draw: ImageDraw.ImageDraw,
    bounds: tuple[float, float, float, float],
    radius: int = 20,
    fill: tuple[int, int, int] | None = None,
) -> None:
    draw.rounded_rectangle(
        tuple(_px(value) for value in bounds),
        radius=_px(radius),
        fill=fill,
        outline=THEME.card_border,
        width=_px(1),
    )


def _line(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    color: tuple[int, int, int],
    width: float = 1,
) -> None:
    draw.line(
        [(_px(x), _px(y)) for x, y in points],
        fill=color,
        width=_px(width),
        joint="curve",
    )


def _draw_avatar(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    person: ComparisonPerson,
    avatar: Image.Image | None,
    x: int,
    y: int,
    size: int = 112,
) -> None:
    if avatar is not None:
        avatar = avatar.resize((_px(size), _px(size)), Image.Resampling.LANCZOS)
        mask = Image.new("L", avatar.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, avatar.width - 1, avatar.height - 1), fill=255)
        image.paste(avatar, (_px(x), _px(y)), mask)
    else:
        draw.ellipse(
            (_px(x), _px(y), _px(x + size), _px(y + size)),
            fill=THEME.card_surface_secondary,
        )
        name = getattr(person.member, "display_name", person.member.name)
        initials = "".join(part[0] for part in name.split()[:2]).upper() or "?"
        _text(
            draw, x + size / 2, y + 34, initials, 30,
            THEME.card_text_secondary, 600, max_width=size - 20, align="center",
        )
    draw.ellipse(
        (_px(x - 2), _px(y - 2), _px(x + size + 2), _px(y + size + 2)),
        outline=THEME.card_border,
        width=_px(2),
    )


def _draw_waves(draw: ImageDraw.ImageDraw) -> None:
    import math

    for wave in range(5):
        points = []
        for x in range(620, 981, 3):
            phase = (x - 620) / 24 + wave * 0.6
            y = 164 + math.sin(phase) * (7 + wave) + math.sin(phase * 1.7) * 3
            points.append((x, y))
        _line(
            draw,
            points,
            THEME.card_border if wave % 2 == 0 else THEME.card_surface_secondary,
            0.8,
        )


def _draw_profile_header(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    left: ComparisonPerson,
    right: ComparisonPerson,
    left_avatar: Image.Image | None,
    right_avatar: Image.Image | None,
    score: tuple[int, int],
) -> None:
    _panel(draw, (88, 92, 588, 288), fill=THEME.card_surface)
    _panel(draw, (1012, 92, 1512, 288), fill=THEME.card_surface)
    _draw_waves(draw)
    _draw_avatar(image, draw, left, left_avatar, 116, 122)
    _draw_avatar(image, draw, right, right_avatar, 1372, 122)

    left_name = getattr(left.member, "display_name", left.member.name)
    right_name = getattr(right.member, "display_name", right.member.name)
    left_username = f"@{left.member.name}"
    right_username = f"@{right.member.name}"
    _text(draw, 252, 121, left_name, 34, THEME.card_text, 600, max_width=310, minimum_size=19)
    _text(draw, 252, 166, left_username, 20, THEME.card_text_secondary, 400, max_width=310)
    _text(draw, 1348, 121, right_name, 34, THEME.card_text, 600, max_width=310, align="right", minimum_size=19)
    _text(draw, 1348, 166, right_username, 20, THEME.card_text_secondary, 400, max_width=310, align="right")

    left_voice = bool(getattr(getattr(left.member, "voice", None), "channel", None))
    right_voice = bool(getattr(getattr(right.member, "voice", None), "channel", None))
    if left_voice:
        draw.ellipse((_px(252), _px(204), _px(260), _px(212)), fill=THEME.card_text)
        _text(draw, 270, 198, "En vocal", 16, THEME.card_text_secondary, 500)
    if right_voice:
        _text(draw, 1330, 198, "En vocal", 16, THEME.card_text_secondary, 500, align="right")
        draw.ellipse((_px(1338), _px(204), _px(1346), _px(212)), fill=THEME.card_text)

    _panel(draw, (252, 236, 372, 272), radius=14, fill=THEME.card_surface_secondary)
    _panel(draw, (1228, 236, 1348, 272), radius=14, fill=THEME.card_surface_secondary)
    _text(
        draw, 312, 245,
        f"#{left.stats.global_rank}" if left.stats.global_rank else "Non classé",
        14, THEME.card_text, 500, max_width=108, align="center",
    )
    _text(
        draw, 1288, 245,
        f"#{right.stats.global_rank}" if right.stats.global_rank else "Non classé",
        14, THEME.card_text, 500, max_width=108, align="center",
    )

    draw.ellipse(
        (_px(744), _px(104), _px(856), _px(216)),
        fill=THEME.card_surface_secondary,
        outline=THEME.card_border,
        width=_px(1),
    )
    _text(draw, 800, 137, "VS", 34, THEME.card_text, 700, align="center")
    _text(draw, 800, 218, f"{score[0]} : {score[1]}", 28, THEME.card_text, 600, align="center")
    _text(
        draw, 800, 254, "Catégories remportées", 17,
        THEME.card_text_muted, 400, max_width=210, align="center",
    )


def _metrics(
    left: ComparisonStats,
    right: ComparisonStats,
    period: str,
) -> list[tuple[str, int, int, bool]]:
    if period == "all":
        return [
            ("Temps vocal total", left.total_seconds, right.total_seconds, True),
            ("Aujourd'hui", left.today_seconds, right.today_seconds, True),
            ("Cette semaine", left.week_seconds, right.week_seconds, True),
            ("Ce mois-ci", left.month_seconds, right.month_seconds, True),
            ("Sessions", left.session_count, right.session_count, False),
            ("Plus longue session", left.longest_session_seconds, right.longest_session_seconds, True),
            ("Durée moyenne", left.average_session_seconds, right.average_session_seconds, True),
            ("Temps caméra", left.camera_seconds, right.camera_seconds, True),
            ("Temps stream", left.stream_seconds, right.stream_seconds, True),
        ]
    labels = {
        "day": "Temps vocal aujourd'hui",
        "week": "Temps vocal cette semaine",
        "month": "Temps vocal ce mois-ci",
    }
    return [
        (labels[period], left.selected_seconds, right.selected_seconds, True),
        ("Sessions sur la période", left.selected_sessions, right.selected_sessions, False),
        ("Durée maximale", left.selected_longest_seconds, right.selected_longest_seconds, True),
        ("Durée moyenne", left.selected_average_seconds, right.selected_average_seconds, True),
    ]


def comparison_score(
    left: ComparisonStats,
    right: ComparisonStats,
    period: str = "all",
) -> tuple[int, int]:
    metrics = _metrics(left, right, period)
    return (
        sum(first > second for _, first, second, _ in metrics),
        sum(second > first for _, first, second, _ in metrics),
    )


def bar_proportions(left: int, right: int) -> tuple[float, float]:
    total = left + right
    if total <= 0:
        return 0.0, 0.0
    return left / total, right / total


def bar_segment_widths(
    left: int,
    right: int,
    width: float,
    gap: float = 8,
) -> tuple[float, float, float]:
    left_ratio, right_ratio = bar_proportions(left, right)
    actual_gap = gap if left_ratio and right_ratio else 0.0
    usable_width = width - actual_gap
    return usable_width * left_ratio, usable_width * right_ratio, actual_gap


def _format_value(value: int, duration: bool) -> str:
    return format_card_duration(value) if duration else f"{value:,}".replace(",", " ")


def _format_exact_duration(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m" + (f" {secs}s" if secs else "")
    if minutes:
        return f"{minutes}m" + (f" {secs}s" if secs else "")
    return f"{secs}s" if secs else "0 min"


def _draw_stat_table(
    draw: ImageDraw.ImageDraw,
    left: ComparisonStats,
    right: ComparisonStats,
    period: str,
) -> tuple[int, int, int]:
    metrics = _metrics(left, right, period)
    score_left, score_right = comparison_score(left, right, period)

    row_height = 68
    section_bottom = 366 + len(metrics) * row_height + 12
    _panel(draw, (88, 320, 1512, section_bottom), fill=THEME.card_surface)
    title = {
        "all": "Comparaison générale",
        "day": "Comparaison : aujourd'hui",
        "week": "Comparaison : cette semaine",
        "month": "Comparaison : ce mois-ci",
    }[period]
    _text(draw, 116, 338, title, 25, THEME.card_text, 600)

    row_start = 366
    bar_left, bar_right = 128, 1472
    bar_width, bar_gap, bar_height = bar_right - bar_left, 8, 10
    for index, (label, first, second, is_duration) in enumerate(metrics):
        y = row_start + index * row_height
        winner_left = first > second
        winner_right = second > first
        left_color = THEME.card_text if winner_left else THEME.card_text_secondary
        right_color = THEME.card_text if winner_right else THEME.card_text_secondary
        left_weight = 600 if winner_left else 400
        right_weight = 600 if winner_right else 400
        _text(
            draw, 128, y + 2, _format_value(first, is_duration),
            26, left_color, left_weight, max_width=340,
        )
        _text(
            draw, 800, y + 2, label, 24, THEME.card_text_secondary,
            500, max_width=400, align="center",
        )
        _text(
            draw, 1472, y + 2, _format_value(second, is_duration),
            26, right_color, right_weight, max_width=340, align="right",
        )

        bar_y = y + 44
        track = (bar_left, bar_y, bar_right, bar_y + bar_height)
        draw.rounded_rectangle(
            tuple(_px(value) for value in track),
            radius=_px(bar_height / 2),
            fill=THEME.card_border,
        )
        first_width, second_width, actual_gap = bar_segment_widths(
            first, second, bar_width, bar_gap
        )
        if first_width or second_width:
            if first_width > 0:
                draw.rounded_rectangle(
                    (_px(bar_left), _px(bar_y), _px(bar_left + first_width), _px(bar_y + bar_height)),
                    radius=_px(bar_height / 2),
                    fill=THEME.card_text if winner_left else THEME.card_text_muted if winner_right else THEME.card_text_secondary,
                )
            if second_width > 0:
                second_start = bar_left + first_width + actual_gap
                draw.rounded_rectangle(
                    (_px(second_start), _px(bar_y), _px(bar_right), _px(bar_y + bar_height)),
                    radius=_px(bar_height / 2),
                    fill=THEME.card_text if winner_right else THEME.card_text_muted if winner_left else THEME.card_text_secondary,
                )

        if index < len(metrics) - 1:
            _line(draw, [(116, y + 64), (1484, y + 64)], THEME.card_border, 0.6)
    return score_left, score_right, section_bottom


def _draw_summary(
    draw: ImageDraw.ImageDraw,
    left: ComparisonPerson,
    right: ComparisonPerson,
    period: str,
    top: int,
) -> None:
    _panel(draw, (88, top, 1512, top + 72), fill=THEME.card_surface_secondary)
    if period == "all":
        left_seconds, right_seconds = left.stats.total_seconds, right.stats.total_seconds
        empty = "Aucune activité vocale enregistrée pour ces deux membres."
    else:
        left_seconds = left.stats.selected_seconds
        right_seconds = right.stats.selected_seconds
        empty = "Aucun temps vocal enregistré sur cette période."
    if left_seconds == 0 and right_seconds == 0:
        summary = empty
    elif left_seconds == right_seconds:
        summary = "Les deux membres possèdent le même temps vocal."
    else:
        leader = left.member if left_seconds > right_seconds else right.member
        display_name = getattr(leader, "display_name", leader.name)
        difference = abs(left_seconds - right_seconds)
        summary = f"{display_name} possède {_format_exact_duration(difference)} d'avance en vocal."
    _text(
        draw, 800, top + 22, summary, 26, THEME.card_text, 500,
        max_width=1360, align="center",
    )


def _base_image(width: int, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (_px(width), _px(height)), THEME.card_background)
    noise = Image.effect_noise((width, height), 12).resize(
        image.size, Image.Resampling.NEAREST
    ).convert("RGB")
    surface = Image.new("RGB", image.size, THEME.card_surface)
    texture = Image.blend(surface, noise, 0.018)
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (_px(56), _px(56), _px(width - 56), _px(height - 56)),
        radius=_px(28),
        fill=255,
    )
    image.paste(texture, (0, 0), mask)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (_px(56), _px(56), _px(width - 56), _px(height - 56)),
        radius=_px(28),
        outline=THEME.card_border,
        width=_px(1),
    )
    return image, draw


def _render_comparison(
    left: ComparisonPerson,
    right: ComparisonPerson,
    left_avatar: Image.Image | None,
    right_avatar: Image.Image | None,
    period: str,
) -> BytesIO:
    height = HEIGHT if period == "all" else 820
    image, draw = _base_image(WIDTH, height)
    score_left, score_right, section_bottom = _draw_stat_table(
        draw, left.stats, right.stats, period
    )
    score = (score_left, score_right)
    _draw_profile_header(image, draw, left, right, left_avatar, right_avatar, score)
    summary_top = section_bottom + 30
    _draw_summary(draw, left, right, period, summary_top)
    final = image.resize((WIDTH, height), Image.Resampling.LANCZOS)
    output = BytesIO()
    final.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


def _dashed_line(
    draw: ImageDraw.ImageDraw,
    start: tuple[float, float],
    end: tuple[float, float],
    color: tuple[int, int, int],
    dash: float = 10,
    gap: float = 7,
) -> None:
    import math

    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if not length:
        return
    ux, uy = dx / length, dy / length
    distance = 0.0
    while distance < length:
        end_distance = min(length, distance + dash)
        _line(
            draw,
            [
                (start[0] + ux * distance, start[1] + uy * distance),
                (start[0] + ux * end_distance, start[1] + uy * end_distance),
            ],
            color,
            2,
        )
        distance += dash + gap


def _draw_activity(
    draw: ImageDraw.ImageDraw,
    left: ComparisonPerson,
    right: ComparisonPerson,
) -> None:
    _panel(draw, (88, 320, 1512, 790), fill=THEME.card_surface)
    plot_left, plot_right = 206, 1472
    plot_top, plot_bottom = 430, 700
    values_left = [point.seconds for point in left.activity]
    values_right = [point.seconds for point in right.activity]
    maximum = max(values_left + values_right, default=0)
    for fraction in (0, 1 / 3, 2 / 3, 1):
        y = plot_bottom - (plot_bottom - plot_top) * fraction
        _line(draw, [(plot_left, y), (plot_right, y)], THEME.card_border, 0.8)
        _text(
            draw, 184, y - 8, format_card_duration(int(maximum * fraction)),
            12, THEME.card_text_muted, 400, align="right",
        )

    _text(draw, 116, 344, "Activité comparative", 28, THEME.card_text, 600)
    _text(draw, 116, 378, "7 derniers jours", 20, THEME.card_text_secondary, 400)
    _line(draw, [(940, 379), (974, 379)], THEME.card_text, 2)
    left_name = getattr(left.member, "display_name", left.member.name)
    right_name = getattr(right.member, "display_name", right.member.name)
    _text(draw, 986, 369, left_name, 18, THEME.card_text_secondary, 500, max_width=220)
    _dashed_line(draw, (1228, 379), (1262, 379), THEME.card_text_muted, 8, 5)
    _text(draw, 1274, 369, right_name, 18, THEME.card_text_secondary, 500, max_width=220)

    if maximum == 0:
        _text(
            draw, 839, 550, "Aucune activité enregistrée",
            24, THEME.card_text_muted, 400, max_width=500, align="center",
        )
    else:
        slot = (plot_right - plot_left) / 6
        left_points, right_points = [], []
        for index in range(7):
            x = plot_left + slot * index
            left_points.append((x, plot_bottom - values_left[index] / maximum * (plot_bottom - plot_top)))
            right_points.append((x, plot_bottom - values_right[index] / maximum * (plot_bottom - plot_top)))
        _line(draw, left_points, THEME.card_text, 2)
        for first, second in zip(right_points, right_points[1:]):
            _dashed_line(draw, first, second, THEME.card_text_muted)
        for x, y in left_points:
            draw.ellipse(
                (_px(x - 5), _px(y - 5), _px(x + 5), _px(y + 5)),
                fill=THEME.card_text,
            )
        for x, y in right_points:
            draw.ellipse(
                (_px(x - 5), _px(y - 5), _px(x + 5), _px(y + 5)),
                fill=THEME.card_text_muted,
            )

    labels = left.activity if left.activity else right.activity
    if labels:
        for index, point in enumerate(labels):
            x = plot_left + (plot_right - plot_left) / 6 * index
            _text(
                draw, x, 730, point.label, 19, THEME.card_text_secondary,
                400, max_width=100, align="center",
            )


def _render_activity(
    left: ComparisonPerson,
    right: ComparisonPerson,
    left_avatar: Image.Image | None,
    right_avatar: Image.Image | None,
) -> BytesIO:
    image, draw = _base_image(WIDTH, 900)
    _draw_profile_header(image, draw, left, right, left_avatar, right_avatar, (0, 0))
    _draw_activity(draw, left, right)
    final = image.resize((WIDTH, 900), Image.Resampling.LANCZOS)
    output = BytesIO()
    final.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


async def generate_comparison_image(
    left: ComparisonPerson,
    right: ComparisonPerson,
    period: str,
    activity: bool = False,
) -> BytesIO:
    left_avatar, right_avatar = await asyncio.gather(
        fetch_avatar(left.member),
        fetch_avatar(right.member),
    )
    if activity:
        return await asyncio.to_thread(
            _render_activity, left, right, left_avatar, right_avatar
        )
    return await asyncio.to_thread(
        _render_comparison, left, right, left_avatar, right_avatar, period
    )

