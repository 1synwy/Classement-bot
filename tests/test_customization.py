import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from PIL import Image

from services.customization import (
    CustomizationError,
    CustomizationService,
    OwnerVerificationError,
    _validated_https_url,
    prepare_image,
    validate_username,
)
from ui.help_view import HelpCategorySelect, HelpLayout
from views.customization_view import (
    CustomizationView,
    ImageMenuView,
    ImageUploadModal,
)


def make_image(image_format: str = "PNG", size: tuple[int, int] = (120, 60)) -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", size, (32, 32, 32, 255)).save(buffer, format=image_format)
    return buffer.getvalue()


class FakeProfile:
    def __init__(
        self,
        name: str = "Bot",
        avatar: object | None = None,
        banner: object | None = None,
    ):
        self.id = 123
        self.name = name
        self.avatar = avatar
        self.banner = banner
        self.display_avatar = avatar or SimpleNamespace(
            url="https://cdn.discordapp.com/default.png"
        )
        self.edit_payload: dict[str, object] | None = None

    async def edit(self, **changes: object) -> "FakeProfile":
        self.edit_payload = changes
        return FakeProfile(
            name=changes.get("username", self.name),
            avatar=changes.get("avatar", self.avatar),
            banner=changes.get("banner", self.banner),
        )


class FakeBot:
    def __init__(self, *, is_owner: bool = True):
        self.user = FakeProfile(
            avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatar.png")
        )
        self._is_owner = is_owner

    async def is_owner(self, user: object) -> bool:
        return user is not None and self._is_owner


@pytest.mark.parametrize(
    "url",
    (
        "http://example.com/image.png",
        "https://127.0.0.1/image.png",
        "https://[::1]/image.png",
        "https://user:password@example.com/image.png",
        "https://example.com:8443/image.png",
        "https://image.local/image.png",
    ),
)
def test_image_url_rejects_non_public_or_non_https_urls(url: str) -> None:
    with pytest.raises(CustomizationError):
        _validated_https_url(url)


def test_banner_is_cropped_without_distorting_and_keeps_animation() -> None:
    banner = prepare_image(make_image(size=(120, 60)), "banner")
    assert banner.width / banner.height == pytest.approx(3, abs=0.04)

    frames = BytesIO()
    Image.new("RGB", (120, 60), "black").save(
        frames,
        format="GIF",
        save_all=True,
        append_images=[Image.new("RGB", (120, 60), "white")],
        duration=100,
        loop=0,
    )
    animated_data = frames.getvalue()
    assert prepare_image(animated_data, "banner").data == animated_data


def test_username_validation_normalizes_and_rejects_disallowed_values() -> None:
    assert validate_username("  Nouveau   nom  ", "Bot") == "Nouveau nom"
    for value in ("x", "Discord Bot", "same"):
        with pytest.raises(CustomizationError):
            validate_username(value, "same" if value == "same" else "Bot")


@pytest.mark.asyncio
async def test_profile_edit_checks_owner_and_keeps_updated_profile() -> None:
    bot = FakeBot()
    service = CustomizationService(bot)
    requester = SimpleNamespace(id=123)

    updated = await service.edit_profile(requester, username="Nouveau bot")

    assert updated.name == "Nouveau bot"
    assert service.current_user is updated
    assert bot.user.edit_payload == {"username": "Nouveau bot"}

    service = CustomizationService(FakeBot(is_owner=False))
    with pytest.raises(OwnerVerificationError):
        await service.edit_profile(requester, username="Interdit")


@pytest.mark.asyncio
async def test_customization_view_requires_panel_author_and_bot_owner() -> None:
    bot = FakeBot(is_owner=False)
    service = CustomizationService(bot)
    view = CustomizationView(service, owner_id=42)
    interaction = SimpleNamespace(
        user=SimpleNamespace(id=42),
        response=SimpleNamespace(send_message=AsyncMock()),
    )

    assert not await view.interaction_check(interaction)
    assert interaction.response.send_message.await_args.args == (
        "Seul le propriétaire du bot peut personnaliser son profil.",
    )
    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True

    interaction.user.id = 7
    assert not await view.interaction_check(interaction)
    assert interaction.response.send_message.await_args.args == (
        "Ce panneau est réservé à la personne qui l'a ouvert.",
    )


def test_customization_layout_uses_secondary_buttons_and_file_upload_label() -> None:
    bot = FakeBot()
    service = CustomizationService(bot)
    view = CustomizationView(service, owner_id=123)
    buttons = [
        child
        for child in view.walk_children()
        if isinstance(child, discord.ui.Button)
    ]
    assert buttons
    assert all(button.style is discord.ButtonStyle.secondary for button in buttons)

    parent = ImageMenuView(service, 123, view, "avatar")
    modal = ImageUploadModal(parent, "avatar")
    serialized_modal = modal.to_components()
    assert serialized_modal[0]["type"] == 18
    assert serialized_modal[0]["component"]["type"] == 19

    serialized_view = json.dumps(view.to_components(), ensure_ascii=False)
    assert "\u2014" not in serialized_view


def test_help_admin_category_is_available_to_owner_only() -> None:
    member_view = HelpLayout(
        SimpleNamespace(),
        owner_id=1,
        is_admin=False,
        is_owner=False,
    )
    owner_view = HelpLayout(
        SimpleNamespace(),
        owner_id=1,
        is_admin=False,
        is_owner=True,
    )

    def category_values(view: HelpLayout) -> set[str]:
        select = next(
            child
            for child in view.walk_children()
            if isinstance(child, HelpCategorySelect)
        )
        return {option.value for option in select.options}

    assert "administration" not in category_values(member_view)
    assert "administration" in category_values(owner_view)


@pytest.mark.asyncio
async def test_rate_limit_error_includes_retry_delay() -> None:
    bot = FakeBot()
    bot.user.edit = _rate_limited_edit
    service = CustomizationService(bot)

    with pytest.raises(CustomizationError, match="12 secondes") as error:
        await service.edit_profile(SimpleNamespace(id=123), username="New bot")

    assert "Discord impose une limite" in str(error.value)


async def _rate_limited_edit(**_changes: object) -> FakeProfile:
    assert _changes == {"username": "New bot"}
    raise discord.RateLimited(12)
