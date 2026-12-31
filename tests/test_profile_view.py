from io import BytesIO
from types import SimpleNamespace

import discord

from views.profile_view import IMAGE_FILENAME, ProfileView


def test_profile_message_is_v2_with_only_secondary_actions():
    image = discord.File(BytesIO(b"png"), filename=IMAGE_FILENAME)
    view = ProfileView(SimpleNamespace(), 1, 2, 3, image)
    payload = view.to_components()[0]

    assert payload["type"] == discord.ComponentType.container.value
    assert payload["accent_color"] is None
    gallery, action_row = payload["components"]
    assert gallery["type"] == discord.ComponentType.media_gallery.value
    assert gallery["items"][0]["media"]["url"] == f"attachment://{IMAGE_FILENAME}"
    assert [button["label"] for button in action_row["components"]] == [
        "Actualiser", "Historique", "Classement"
    ]
    assert all(
        button["style"] == discord.ButtonStyle.secondary.value
        for button in action_row["components"]
    )
    image.close()
