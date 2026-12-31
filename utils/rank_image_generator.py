from datetime import date
from io import BytesIO
from math import ceil
import math
import asyncio

from PIL import Image, ImageDraw

from ui.theme import THEME
from utils.image_generator import (
    _draw_text as _shared_draw_text,
    _line as _shared_line,
    _rounded_card as _shared_rounded_card,
    fetch_avatar,
    px as _base_px,
)


WIDTH, HEIGHT, IMAGE_SCALE = 1600, 1100, 0.75
PERIOD_LABELS = {
    "day": "Aujourd'hui",
    "week": "Cette semaine",
    "month": "Ce mois",
    "all": "Global",
}
WEEKDAYS = ("Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim")


def px(value: float) -> int:
    return _base_px(value * IMAGE_SCALE)


def _draw_text(
    draw,
    x,
    y,
    value,
    size,
    color,
    weight=400,
    max_width=None,
    align="left",
    minimum_size=12,
):
    return _shared_draw_text(
        draw,
        x * IMAGE_SCALE,
        y * IMAGE_SCALE,
        value,
        round(size * 1.2),
        color,
        weight,
        max_width * IMAGE_SCALE if max_width is not None else None,
        align,
        round(minimum_size * 1.2),
    )


def _rounded_card(draw, bounds, radius, fill):
    scaled_bounds = tuple(value * IMAGE_SCALE for value in bounds)
    return _shared_rounded_card(
        draw, scaled_bounds, round(radius * IMAGE_SCALE), fill
    )


def _line(draw, points, color, width=1):
    scaled_points = [
        (x * IMAGE_SCALE, y * IMAGE_SCALE) for x, y in points
    ]
    return _shared_line(draw, scaled_points, color, width * IMAGE_SCALE)


def _avatar(image: Image.Image, draw: ImageDraw.ImageDraw, avatar, x, y, size):
    bounds = (px(x), px(y), px(x + size), px(y + size))
    if avatar is not None:
        avatar = avatar.resize((bounds[2] - bounds[0], bounds[3] - bounds[1]), Image.Resampling.LANCZOS)
        mask = Image.new("L", avatar.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, avatar.width - 1, avatar.height - 1), fill=255)
        image.paste(avatar, bounds[:2], mask)
    else:
        draw.ellipse(bounds, fill=THEME.card_surface_secondary)
    draw.ellipse(bounds, outline=THEME.card_border, width=px(2))


def _duration_compact(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        hours_label = f"{hours:,}".replace(",", " ")
        return f"{hours_label}h" + (f" {minutes}m" if minutes else "")
    if minutes:
        return f"{minutes}m" + (f" {secs}s" if secs else "")
    return f"{secs}s" if secs else "0 min"


def _duration_exact(seconds: int) -> str:
    hours, remainder = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _draw_main(image, draw, member, stats, competitor_people, period, is_self):
    x, y = 56, 56
    _rounded_card(draw, (x, y, 1544, 266), 24, THEME.card_surface)
    for index in range(6):
        points = []
        for px_value in range(660, 1505, 8):
            wave_y = 104 + index * 20 + (px_value - 660) * 0.02
            wave_y += 8 * math.sin(px_value / 61 + index * 0.45)
            points.append((px_value, wave_y))
        _line(draw, points, THEME.card_border, 1)

    avatar = competitor_people.get(member.id, {}).get("avatar")
    _avatar(image, draw, avatar, 88, 98, 112)
    _draw_text(draw, 232, 98, member.display_name, 36, THEME.card_text, 700, max_width=580)
    username = f"@{getattr(member, 'name', member.display_name)}"
    _draw_text(draw, 232, 150, username, 20, THEME.card_text_secondary, 400, max_width=560)
    voice_status = "Actuellement en vocal" if getattr(member, "voice", None) and member.voice.channel else "Profil vocal"
    _draw_text(draw, 232, 196, voice_status, 16, THEME.card_text_muted, 400)

    selected = stats.periods[period]
    if selected.position is None:
        position_text = "Non classé"
        rank_detail = "Aucune activité enregistrée"
    else:
        position_text = f"#{selected.position}"
        top_percent = max(1, ceil(selected.position / max(1, selected.participants) * 100))
        rank_detail = f"{selected.participants} membres  ·  Top {top_percent} %"
    _draw_text(draw, 1460, 84, position_text, 64, THEME.card_text, 700, max_width=430, align="right")
    _draw_text(draw, 1460, 174, rank_detail, 19, THEME.card_text_secondary, 400, max_width=450, align="right")

    cards = ("day", "week", "month", "all")
    card_y, card_w, gap, card_h = 294, 354, 24, 166
    for index, key in enumerate(cards):
        card_x = 56 + index * (card_w + gap)
        selected_card = key == period
        _rounded_card(
            draw,
            (card_x, card_y, card_x + card_w, card_y + card_h),
            20,
            THEME.card_surface_secondary if selected_card else THEME.card_surface,
        )
        if selected_card:
            draw.rounded_rectangle(
                (px(card_x), px(card_y), px(card_x + card_w), px(card_y + card_h)),
                radius=px(20),
                outline=THEME.card_text_muted,
                width=px(1),
            )
        entry = stats.periods[key]
        _draw_text(draw, card_x + 24, card_y + 20, PERIOD_LABELS[key], 18, THEME.card_text_secondary, 500)
        value = f"#{entry.position}" if entry.position is not None else "Non classé"
        _draw_text(
            draw, card_x + 24, card_y + 54, value,
            38 if entry.position is not None else 31,
            THEME.card_text, 700, max_width=card_w - 48,
        )
        detail_y = card_y + (112 if entry.position is None else 104)
        _draw_text(
            draw, card_x + 24, detail_y,
            f"sur {entry.participants} membres" if entry.position is not None else "Aucune activité",
            15, THEME.card_text_muted, 400,
        )
        _draw_text(
            draw, card_x + card_w - 24, detail_y,
            _duration_compact(entry.seconds), 17, THEME.card_text, 500, align="right",
        )
        if entry.position_change is not None:
            change = entry.position_change
            if change == 0:
                _draw_text(
                    draw, card_x + 24, card_y + 136, "Position stable", 14,
                    THEME.card_text_secondary, 500,
                )
            else:
                change_text = f"+{change} places" if change > 0 else f"{change} places"
                _draw_text(
                    draw, card_x + 44, card_y + 136, change_text, 14,
                    THEME.card_text_secondary, 500,
                )
                arrow_x, arrow_y = px(card_x + 26), px(card_y + 145)
                arrow_direction = 1 if change > 0 else -1
                draw.line(
                    (arrow_x, arrow_y + px(5 * arrow_direction), arrow_x, arrow_y - px(5 * arrow_direction)),
                    fill=THEME.card_text_secondary,
                    width=px(1.5),
                )
                draw.line(
                    (arrow_x, arrow_y - px(5 * arrow_direction), arrow_x - px(4), arrow_y - px(1 * arrow_direction)),
                    fill=THEME.card_text_secondary,
                    width=px(1.5),
                )
                draw.line(
                    (arrow_x, arrow_y - px(5 * arrow_direction), arrow_x + px(4), arrow_y - px(1 * arrow_direction)),
                    fill=THEME.card_text_secondary,
                    width=px(1.5),
                )

    _rounded_card(draw, (56, 484, 1544, 816), 20, THEME.card_surface)
    _draw_text(draw, 84, 508, "Autour de vous", 24, THEME.card_text, 600)
    if not stats.competitors:
        _draw_text(draw, 84, 590, "Aucun membre classé pour le moment.", 18, THEME.card_text_muted)
    else:
        row_y, row_height = 552, 48
        for item in stats.competitors:
            row = competitor_people[item.user_id]
            selected_row = item.user_id == member.id
            if selected_row:
                draw.rounded_rectangle(
                    (px(78), px(row_y - 6), px(1522), px(row_y + 40)),
                    radius=px(10),
                    fill=THEME.card_surface_secondary,
                    outline=THEME.card_border,
                    width=px(1),
                )
            _draw_text(draw, 96, row_y, f"#{item.position}", 17, THEME.card_text_secondary, 500)
            _avatar(image, draw, row.get("avatar"), 166, row_y - 2, 34)
            _draw_text(
                draw, 218, row_y + 1, row.get("name", "Membre indisponible"), 17,
                THEME.card_text if selected_row else THEME.card_text_secondary,
                600 if selected_row else 400, max_width=380,
            )
            if selected_row and is_self:
                _draw_text(draw, 620, row_y + 3, "Vous", 13, THEME.card_text_muted, 500)
            _draw_text(draw, 1230, row_y + 1, _duration_compact(item.seconds), 17, THEME.card_text, 500, align="right")
            diff = item.seconds - selected.seconds
            if selected_row:
                gap_text = "Même score"
            elif diff > 0:
                gap_text = f"{_duration_exact(diff)} d'avance"
            else:
                gap_text = f"{_duration_exact(abs(diff))} de retard"
            _draw_text(draw, 1468, row_y + 2, gap_text, 14, THEME.card_text_muted, 400, align="right")
            row_y += row_height
    _draw_goal(draw, stats, competitor_people, period)


def _draw_goal(draw, stats, competitor_people, period):
    x, y, width, height = 56, 844, 1488, 200
    _rounded_card(draw, (x, y, x + width, y + height), 20, THEME.card_surface)
    selected = stats.periods[period]
    position = selected.position
    rows = stats.selected_rows
    rows_by_position = {row.position: row for row in rows}
    if position is None:
        title = "Prochain objectif"
        description = "Rejoignez un salon vocal pour obtenir votre première position."
        progress = 0.0
        percent = "N/A"
    elif position == 1:
        title = "Vous êtes actuellement premier"
        second = rows_by_position.get(2)
        description = (
            f"Avance sur le deuxième : {_duration_exact(selected.seconds - second.seconds)}."
            if second
            else "Le classement ne compte qu'un seul membre."
        )
        progress, percent = 1.0, "100 %"
    else:
        target = rows_by_position[position - 1]
        remaining = max(0, target.seconds - selected.seconds + 1)
        title = f"Prochain objectif · #{target.position}"
        description = (
            f"Il vous manque {_duration_exact(remaining)} pour dépasser "
            f"{competitor_people.get(target.user_id, {}).get('name', 'ce membre')}."
        )
        target_seconds = target.seconds + 1
        progress = min(1.0, selected.seconds / target_seconds) if target_seconds else 0.0
        percent = f"{min(99, int(progress * 100))} %"
    _draw_text(draw, x + 28, y + 24, title, 22, THEME.card_text, 600, max_width=1000)
    _draw_text(draw, x + 28, y + 64, description, 17, THEME.card_text_secondary, 400, max_width=1320)
    bar_left, bar_right, bar_top, bar_bottom = x + 28, x + width - 132, y + 116, y + 130
    draw.rounded_rectangle(
        (px(bar_left), px(bar_top), px(bar_right), px(bar_bottom)),
        radius=px(7), fill=THEME.card_border,
    )
    if progress > 0:
        fill_right = bar_left + (bar_right - bar_left) * progress
        draw.rounded_rectangle(
            (px(bar_left), px(bar_top), px(fill_right), px(bar_bottom)),
            radius=px(7), fill=THEME.card_progress,
        )
    _draw_text(draw, x + width - 28, y + 112, percent, 16, THEME.card_text_secondary, 500, align="right")
    _draw_text(draw, x + 28, y + 150, "Écart calculé à partir des statistiques actuelles", 14, THEME.card_text_muted)


def _draw_objectives(draw, stats, period):
    _rounded_card(draw, (56, 56, 1544, 1044), 24, THEME.card_surface)
    _draw_text(draw, 88, 88, "Objectifs", 34, THEME.card_text, 700)
    _draw_text(draw, 88, 176, f"Classement · {PERIOD_LABELS[period]}", 18, THEME.card_text_secondary)
    selected = stats.periods[period]
    if selected.position is None:
        _draw_text(draw, 88, 250, "Aucun objectif disponible sans activité classée.", 20, THEME.card_text_muted)
        return
    rows = stats.selected_rows
    rows_by_position = {row.position: row for row in rows}
    own = selected.seconds
    goals = [("Prochaine position", selected.position - 1)] if selected.position > 1 else []
    if selected.participants >= 10:
        goals.append(("Top 10", 10))
    if selected.participants >= 5:
        goals.append(("Top 5", 5))
    if selected.participants >= 3:
        goals.append(("Podium", 3))
    if selected.participants >= 2:
        goals.append(("Première place", 1))
    y = 220
    for label, target_position in goals:
        reached = selected.position <= target_position
        target = rows_by_position.get(target_position) if not reached else None
        seconds_needed = max(0, target.seconds - own + 1) if target else 0
        value = "Atteint" if reached else _duration_exact(seconds_needed)
        _rounded_card(draw, (88, y, 1512, y + 116), 16, THEME.card_surface_secondary)
        _draw_text(draw, 120, y + 22, label, 20, THEME.card_text, 600)
        _draw_text(draw, 120, y + 60, f"Objectif : #{target_position}", 15, THEME.card_text_muted, max_width=800)
        _draw_text(draw, 1470, y + 38, value, 22, THEME.card_text, 600, align="right")
        y += 136
    if y == 220:
        _draw_text(draw, 88, 250, "Tous les objectifs sont atteints.", 20, THEME.card_text_secondary)


def _draw_evolution(draw, stats, period):
    _rounded_card(draw, (56, 56, 1544, 1044), 24, THEME.card_surface)
    _draw_text(draw, 88, 88, "Évolution", 34, THEME.card_text, 700)
    _draw_text(draw, 88, 176, f"Historique réel des positions · {PERIOD_LABELS[period]}", 18, THEME.card_text_secondary)
    points = stats.evolution[period]
    if len(points) < 2:
        _draw_text(
            draw, 800, 510,
            "Votre évolution sera disponible après plusieurs jours d'activité.",
            22, THEME.card_text_muted, 400, max_width=1200, align="center",
        )
        return
    left, right, top, bottom = 160, 1440, 250, 760
    point_dates = [date.fromisoformat(point.date) for point in points]
    positions = [point.position for point in points]
    best, worst = min(positions), max(positions)
    for index in range(5):
        y = top + (bottom - top) * index / 4
        _line(draw, [(left, y), (right, y)], THEME.card_border, 1)
        value = best if best == worst else round(best + (worst - best) * index / 4)
        _draw_text(draw, left - 24, y - 8, f"#{value}", 14, THEME.card_text_muted, align="right")
    plotted = []
    day_span = max(1, (point_dates[-1] - point_dates[0]).days)
    for point, point_date in zip(points, point_dates):
        x = left + (right - left) * (point_date - point_dates[0]).days / day_span
        ratio = 0.5 if best == worst else (point.position - best) / (worst - best)
        y = top + (bottom - top) * ratio
        plotted.append((x, y))
    _line(draw, plotted, THEME.card_progress, 3)
    for point_date, (x, y) in zip(point_dates, plotted):
        draw.ellipse((px(x - 6), px(y - 6), px(x + 6), px(y + 6)), fill=THEME.card_progress)
        label = WEEKDAYS[point_date.weekday()]
        _draw_text(draw, x, bottom + 22, label, 15, THEME.card_text_secondary, 500, align="center")
    improvement = points[0].position - points[-1].position
    improvement_word = "place" if abs(improvement) == 1 else "places"
    daily_changes = [
        previous.position - current.position
        for previous, current, previous_date, current_date in zip(
            points, points[1:], point_dates, point_dates[1:]
        )
        if (current_date - previous_date).days == 1
    ]
    if daily_changes:
        best_daily = max(daily_changes)
        place_word = "place" if abs(best_daily) == 1 else "places"
        daily = f"{best_daily:+d} {place_word}"
    else:
        daily = "N/A"
    current = stats.periods[period].position
    metrics = (
        ("Meilleure position", f"#{best}"),
        ("Position actuelle", f"#{current}" if current else "Non classé"),
        ("Évolution", f"{improvement:+d} {improvement_word}"),
        ("Meilleure progression journalière", daily),
    )
    for index, (label, value) in enumerate(metrics):
        x = 100 + index * 365
        _draw_text(draw, x, 850, label, 15, THEME.card_text_muted, 400, max_width=320)
        _draw_text(draw, x, 882, value, 22, THEME.card_text, 600, max_width=320)


def _render_rank_card(member, stats, people, period, view, is_self):
    image = Image.new("RGB", (px(WIDTH), px(HEIGHT)), THEME.card_background)
    draw = ImageDraw.Draw(image)
    if view == "main":
        _draw_main(image, draw, member, stats, people, period, is_self)
    elif view == "objectives":
        _draw_objectives(draw, stats, period)
    else:
        _draw_evolution(draw, stats, period)
    image = image.resize(
        (round(WIDTH * IMAGE_SCALE), round(HEIGHT * IMAGE_SCALE)),
        Image.Resampling.LANCZOS,
    )
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


async def generate_rank_card(member, stats, people, period, view="main", is_self=True) -> BytesIO:
    if view == "main":
        member_avatar = await fetch_avatar(member)
        if member_avatar is not None:
            people.setdefault(member.id, {})["avatar"] = member_avatar
        for user_id in {row.user_id for row in stats.competitors}:
            if user_id in people and "avatar" not in people[user_id]:
                people[user_id]["avatar"] = await fetch_avatar(people[user_id].get("member"))
    return await asyncio.to_thread(
        _render_rank_card, member, stats, people, period, view, is_self
    )
