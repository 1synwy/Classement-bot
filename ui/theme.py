from dataclasses import dataclass
from pathlib import Path

import discord


@dataclass(frozen=True)
class UITheme:
    separator_spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small
    banner_path: Path = Path(__file__).resolve().parent.parent / "assets" / "banners" / "help.png"
    profile_width: int = 1600
    profile_height: int = 900
    profile_render_scale: int = 2
    profile_margin: int = 56
    profile_button_style: discord.ButtonStyle = discord.ButtonStyle.secondary
    comparison_width: int = 1600
    comparison_height: int = 1180
    comparison_render_scale: int = 2
    card_background: tuple[int, int, int] = (0x10, 0x10, 0x12)
    card_surface: tuple[int, int, int] = (0x19, 0x19, 0x1C)
    card_surface_secondary: tuple[int, int, int] = (0x20, 0x20, 0x24)
    card_border: tuple[int, int, int] = (0x29, 0x29, 0x2E)
    card_text: tuple[int, int, int] = (0xFF, 0xFF, 0xFF)
    card_text_secondary: tuple[int, int, int] = (0x96, 0x96, 0x9F)
    card_text_muted: tuple[int, int, int] = (0x72, 0x72, 0x7C)
    card_progress: tuple[int, int, int] = (0xFF, 0xFF, 0xFF)


THEME = UITheme()


def separator() -> discord.ui.Separator:
    return discord.ui.Separator(spacing=THEME.separator_spacing)


def footer(text: str) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(f"-# {text}")
