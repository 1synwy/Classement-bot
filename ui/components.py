from pathlib import Path

import discord


def text(content: str) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(content)


def banner(path: Path) -> discord.ui.MediaGallery | None:
    if not path.is_file():
        return None
    return discord.ui.MediaGallery(
        discord.MediaGalleryItem(f"attachment://{path.name}")
    )


def container() -> discord.ui.Container:
    return discord.ui.Container()
