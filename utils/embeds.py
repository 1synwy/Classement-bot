import discord

from config import THEME


def themed_embed(title: str, description: str | None = None, color: int | None = None) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=description,
        color=color or THEME.primary,
    )
