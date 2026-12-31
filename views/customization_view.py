import asyncio
import io
import logging

import discord

from services.customization import (
    CustomizationError,
    CustomizationService,
    PreparedImage,
    download_https_image,
    prepare_image,
    validate_username,
)
from ui.components import container
from ui.theme import THEME


log = logging.getLogger(__name__)


async def _authorize(
    service: CustomizationService,
    owner_id: int,
    interaction: discord.Interaction,
) -> bool:
    if interaction.user.id != owner_id:
        await interaction.response.send_message(
            "Ce panneau est réservé à la personne qui l'a ouvert.",
            ephemeral=True,
        )
        return False
    try:
        is_owner = await service.is_owner(interaction.user)
    except CustomizationError as error:
        await interaction.response.send_message(str(error), ephemeral=True)
        return False
    if not is_owner:
        await interaction.response.send_message(
            "Seul le propriétaire du bot peut personnaliser son profil.",
            ephemeral=True,
        )
        return False
    return True


async def _send_error(
    interaction: discord.Interaction, message: str
) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        log.exception("Impossible d'envoyer une erreur de personnalisation.")


def _escape_text(value: str) -> str:
    return discord.utils.escape_markdown(value, as_needed=False).replace("`", "\\`")


class OwnerLayoutView(discord.ui.LayoutView):
    def __init__(
        self,
        service: CustomizationService,
        owner_id: int,
        *,
        timeout: float = 300,
    ):
        super().__init__(timeout=timeout)
        self.service = service
        self.owner_id = owner_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _authorize(self.service, self.owner_id, interaction)

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.NotFound:
                pass
            except discord.HTTPException:
                log.exception("Impossible de désactiver le panneau expiré.")
        self.clear_sensitive_data()

    def clear_sensitive_data(self) -> None:
        return

    async def _edit_message(
        self,
        interaction: discord.Interaction,
        view: "OwnerLayoutView",
        *,
        attachments: list[discord.File] | None = None,
    ) -> None:
        try:
            await interaction.response.edit_message(
                view=view,
                attachments=attachments,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            view.message = interaction.message
            self.stop()
        except discord.NotFound:
            await _send_error(interaction, "Ce panneau n'est plus disponible.")
        except discord.HTTPException:
            log.exception("Impossible d'actualiser le panneau de personnalisation.")
            await _send_error(
                interaction, "Le panneau n'a pas pu être actualisé."
            )


class CustomizationButton(discord.ui.Button):
    def __init__(
        self,
        parent: OwnerLayoutView,
        action: str,
        label: str,
    ):
        super().__init__(
            label=label,
            style=discord.ButtonStyle.secondary,
            custom_id=f"customization:{action}",
        )
        self.parent_view = parent
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.parent_view
        if isinstance(view, CustomizationView):
            if self.action == "avatar":
                await view.open_image_menu(interaction, "avatar")
            elif self.action == "banner":
                await view.open_image_menu(interaction, "banner")
            elif self.action == "rename":
                await interaction.response.send_modal(RenameModal(view))
            elif self.action == "refresh":
                await view.refresh(interaction)
            elif self.action == "close":
                await view.close(interaction)
        elif isinstance(view, ImageMenuView):
            if self.action == "upload":
                await interaction.response.send_modal(
                    ImageUploadModal(view, view.kind)
                )
            elif self.action == "url":
                await interaction.response.send_modal(
                    ImageURLModal(view, view.kind)
                )
            elif self.action == "remove":
                await view.preview_removal(interaction)
            elif self.action == "back":
                await view.back(interaction)
        elif isinstance(view, ProfilePreviewView):
            if self.action == "apply":
                await view.apply(interaction)
            elif self.action == "cancel":
                await view.cancel(interaction)
        elif isinstance(view, RenameConfirmationView):
            if self.action == "confirm":
                await view.apply(interaction)
            elif self.action == "cancel":
                await view.cancel(interaction)


class CustomizationView(OwnerLayoutView):
    def __init__(
        self, service: CustomizationService, owner_id: int
    ):
        super().__init__(service, owner_id)
        self._build()

    def _build(self) -> None:
        user = self.service.current_user
        if user is None:
            raise CustomizationError("Le profil du bot n'est pas disponible.")
        panel = container()
        if user.banner is not None:
            panel.add_item(
                discord.ui.MediaGallery(
                    discord.MediaGalleryItem(user.banner.url)
                )
            )
        panel.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    "## Personnalisation\n"
                    "-# Gérez l'identité et l'apparence de votre bot."
                ),
                accessory=discord.ui.Thumbnail(user.display_avatar.url),
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.TextDisplay(
                f"**Nom du bot**\n`{_escape_text(user.name)}`\n\n"
                f"**Identifiant**\n`{user.id}`\n\n"
                f"**Photo de profil**\n"
                f"{'Définie' if user.avatar is not None else 'Non définie'}\n\n"
                f"**Bannière**\n"
                f"{'Définie' if user.banner is not None else 'Non définie'}"
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "avatar", "Photo de profil"),
                CustomizationButton(self, "banner", "Bannière"),
                CustomizationButton(self, "rename", "Renommer"),
            )
        )
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "refresh", "Actualiser"),
                CustomizationButton(self, "close", "Fermer"),
            )
        )
        panel.add_item(
            discord.ui.TextDisplay(
                "-# Toute modification du profil global sera visible "
                "sur l'ensemble des serveurs du bot."
            )
        )
        self.add_item(panel)

    async def open_image_menu(
        self, interaction: discord.Interaction, kind: str
    ) -> None:
        view = ImageMenuView(self.service, self.owner_id, self, kind)
        await self._edit_message(interaction, view, attachments=[])

    async def refresh(self, interaction: discord.Interaction) -> None:
        try:
            view = CustomizationView(self.service, self.owner_id)
        except CustomizationError as error:
            await _send_error(interaction, str(error))
            return
        await self._edit_message(interaction, view, attachments=[])

    async def close(self, interaction: discord.Interaction) -> None:
        try:
            await interaction.response.defer()
            await interaction.message.delete()
            self.stop()
        except discord.NotFound:
            self.stop()
        except discord.HTTPException:
            log.exception("Impossible de fermer le panneau de personnalisation.")
            await _send_error(interaction, "Le panneau n'a pas pu être fermé.")

    async def refresh_message(self) -> bool:
        if self.message is None:
            return False
        try:
            view = CustomizationView(self.service, self.owner_id)
            message = await self.message.edit(view=view, attachments=[])
            view.message = message
            self.stop()
            return True
        except discord.NotFound:
            return False
        except discord.HTTPException:
            log.exception("Le profil a changé, mais le panneau n'a pas été actualisé.")
            return False


class ImageMenuView(OwnerLayoutView):
    def __init__(
        self,
        service: CustomizationService,
        owner_id: int,
        parent: CustomizationView,
        kind: str,
    ):
        super().__init__(service, owner_id)
        self.parent_view = parent
        self.kind = kind
        self._build()

    @property
    def image_asset(self) -> discord.Asset | None:
        user = self.service.current_user
        if user is None:
            return None
        return user.avatar if self.kind == "avatar" else user.banner

    def _build(self) -> None:
        title = "Photo de profil" if self.kind == "avatar" else "Bannière"
        description = (
            "Modifiez la photo de profil actuelle du bot."
            if self.kind == "avatar"
            else "Personnalisez la bannière du profil du bot."
        )
        panel = container()
        panel.add_item(
            discord.ui.TextDisplay(f"## {title}\n-# {description}")
        )
        asset = self.image_asset
        if asset is not None:
            panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
            panel.add_item(
                discord.ui.MediaGallery(discord.MediaGalleryItem(asset.url))
            )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "upload", "Importer une image"),
                CustomizationButton(self, "url", "Utiliser une URL"),
            )
        )
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "remove", "Supprimer"),
                CustomizationButton(self, "back", "Retour"),
            )
        )
        self.add_item(panel)

    async def preview_removal(
        self, interaction: discord.Interaction
    ) -> None:
        asset = self.image_asset
        if asset is None:
            await interaction.response.send_message(
                "Aucune image n'est définie pour cet élément.",
                ephemeral=True,
            )
            return
        view = ProfilePreviewView(
            self.service,
            self.owner_id,
            self.parent_view,
            self.kind,
            current_url=asset.url,
            remove_image=True,
        )
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        view.message = await interaction.original_response()

    async def back(self, interaction: discord.Interaction) -> None:
        try:
            view = CustomizationView(self.service, self.owner_id)
        except CustomizationError as error:
            await _send_error(interaction, str(error))
            return
        await self._edit_message(interaction, view, attachments=[])


class ImageUploadModal(discord.ui.Modal):
    def __init__(self, parent: ImageMenuView, kind: str):
        super().__init__(title="Importer une image", timeout=300)
        self.parent_view = parent
        self.kind = kind
        self.upload = discord.ui.FileUpload(
            custom_id="customization:image",
            required=True,
            min_values=1,
            max_values=1,
        )
        self.add_item(
            discord.ui.Label(text="Sélectionnez une image", component=self.upload)
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _authorize(
            self.parent_view.service,
            self.parent_view.owner_id,
            interaction,
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.interaction_check(interaction):
            return
        if len(self.upload.values) != 1:
            await interaction.response.send_message(
                "Sélectionnez exactement une image.", ephemeral=True
            )
            return
        attachment = self.upload.values[0]
        if attachment.size > 7 * 1024 * 1024:
            await interaction.response.send_message(
                "L'image dépasse la limite de 7 Mio.", ephemeral=True
            )
            return
        try:
            image_bytes = await attachment.read()
            prepared = await asyncio.to_thread(
                prepare_image, image_bytes, self.kind
            )
        except (discord.HTTPException, CustomizationError) as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        await _send_preview(interaction, self.parent_view, self.kind, prepared)

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        log.exception("Erreur lors de l'import de l'image.", exc_info=error)
        await _send_error(
            interaction, "L'image n'a pas pu être importée."
        )


class ImageURLModal(discord.ui.Modal):
    def __init__(self, parent: ImageMenuView, kind: str):
        super().__init__(title="Utiliser une URL", timeout=300)
        self.parent_view = parent
        self.kind = kind
        self.url = discord.ui.TextInput(
            label="URL HTTPS directe",
            placeholder="https://exemple.com/image.png",
            required=True,
            max_length=2048,
        )
        self.add_item(self.url)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _authorize(
            self.parent_view.service,
            self.parent_view.owner_id,
            interaction,
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            image_bytes = await download_https_image(str(self.url.value))
            prepared = await asyncio.to_thread(
                prepare_image, image_bytes, self.kind
            )
        except CustomizationError as error:
            await interaction.edit_original_response(
                content=None,
                embeds=[],
                view=StatusView(
                    self.parent_view.service,
                    self.parent_view.owner_id,
                    str(error),
                ),
                attachments=[],
            )
            return
        await _send_preview(interaction, self.parent_view, self.kind, prepared)

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        log.exception("Erreur lors du téléchargement de l'image.", exc_info=error)
        await _send_error(
            interaction, "L'image n'a pas pu être téléchargée."
        )


async def _send_preview(
    interaction: discord.Interaction,
    parent: CustomizationView,
    kind: str,
    image: PreparedImage,
) -> None:
    current_user = parent.service.current_user
    asset = (
        current_user.avatar
        if kind == "avatar"
        else current_user.banner
    ) if current_user is not None else None
    view = ProfilePreviewView(
        parent.service,
        parent.owner_id,
        parent,
        kind,
        image=image,
        current_url=asset.url if asset is not None else None,
    )
    try:
        image_file = discord.File(
            io.BytesIO(image.data), filename=image.filename
        )
        if interaction.response.is_done():
            view.message = await interaction.edit_original_response(
                content=None,
                embeds=[],
                view=view,
                attachments=[image_file],
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await interaction.response.send_message(
                view=view,
                file=image_file,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            view.message = await interaction.original_response()
    except discord.HTTPException:
        log.exception("Impossible d'afficher l'aperçu de l'image.")
        await _send_error(interaction, "L'aperçu de l'image n'a pas pu être affiché.")


class ProfilePreviewView(OwnerLayoutView):
    def __init__(
        self,
        service: CustomizationService,
        owner_id: int,
        parent: CustomizationView,
        kind: str,
        *,
        image: PreparedImage | None = None,
        current_url: str | None = None,
        remove_image: bool = False,
    ):
        super().__init__(service, owner_id)
        self.parent_view = parent
        self.kind = kind
        self.image = image
        self.current_url = current_url
        self.remove_image = remove_image
        self._build()

    def _build(self) -> None:
        label = "photo de profil" if self.kind == "avatar" else "bannière"
        panel = container()
        panel.add_item(
            discord.ui.TextDisplay(
                "## Aperçu des modifications\n"
                f"-# Vérifiez la {label} avant de l'appliquer."
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(discord.ui.TextDisplay("**Apparence actuelle**"))
        if self.current_url:
            panel.add_item(
                discord.ui.MediaGallery(
                    discord.MediaGalleryItem(self.current_url)
                )
            )
        else:
            panel.add_item(discord.ui.TextDisplay("Aucune image définie."))
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(discord.ui.TextDisplay("**Nouvelle apparence**"))
        if self.remove_image:
            panel.add_item(discord.ui.TextDisplay("L'image sera supprimée."))
        elif self.image is not None:
            panel.add_item(
                discord.ui.MediaGallery(
                    discord.MediaGalleryItem(
                        f"attachment://{self.image.filename}"
                    )
                )
            )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "apply", "Appliquer"),
                CustomizationButton(self, "cancel", "Annuler"),
            )
        )
        self.add_item(panel)

    async def apply(self, interaction: discord.Interaction) -> None:
        image = self.image
        if not self.remove_image and image is None:
            await interaction.response.send_message(
                "Aucune image valide n'est prête à être appliquée.",
                ephemeral=True,
            )
            return
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            if self.kind == "avatar":
                await self.service.edit_profile(
                    interaction.user,
                    avatar=None if self.remove_image else image.data,
                )
            else:
                await self.service.edit_profile(
                    interaction.user,
                    banner=None if self.remove_image else image.data,
                )
        except CustomizationError as error:
            await interaction.edit_original_response(
                content=None,
                embeds=[],
                view=StatusView(self.service, self.owner_id, str(error)),
                attachments=[],
            )
            self.clear_sensitive_data()
            return

        panel_updated = await self.parent_view.refresh_message()
        message = "La modification du profil du bot a été appliquée."
        if not panel_updated:
            message += " Le panneau principal n'a pas pu être actualisé."
        await interaction.edit_original_response(
            content=None,
            embeds=[],
            view=StatusView(self.service, self.owner_id, message),
            attachments=[],
        )
        self.clear_sensitive_data()

    async def cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            view=StatusView(
                self.service, self.owner_id, "Modification annulée."
            ),
            attachments=[],
        )
        self.clear_sensitive_data()

    def clear_sensitive_data(self) -> None:
        self.image = None
        self.current_url = None


class RenameModal(discord.ui.Modal):
    def __init__(self, parent: CustomizationView):
        super().__init__(title="Modifier le nom du bot", timeout=300)
        self.parent_view = parent
        current_user = parent.service.current_user
        self.name = discord.ui.TextInput(
            label="Nouveau nom",
            default=current_user.name if current_user else "",
            required=True,
            min_length=2,
            max_length=32,
        )
        self.add_item(self.name)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _authorize(
            self.parent_view.service,
            self.parent_view.owner_id,
            interaction,
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.interaction_check(interaction):
            return
        user = self.parent_view.service.current_user
        if user is None:
            await interaction.response.send_message(
                "Le profil du bot n'est pas disponible.", ephemeral=True
            )
            return
        try:
            new_name = validate_username(str(self.name.value), user.name)
        except CustomizationError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        view = RenameConfirmationView(
            self.parent_view.service,
            self.parent_view.owner_id,
            self.parent_view,
            user.name,
            new_name,
        )
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        view.message = await interaction.original_response()

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        log.exception("Erreur dans le formulaire de renommage.", exc_info=error)
        await _send_error(interaction, "Le nom du bot n'a pas pu être vérifié.")


class RenameConfirmationView(OwnerLayoutView):
    def __init__(
        self,
        service: CustomizationService,
        owner_id: int,
        parent: CustomizationView,
        old_name: str,
        new_name: str,
    ):
        super().__init__(service, owner_id)
        self.parent_view = parent
        self.new_name = new_name
        panel = container()
        panel.add_item(discord.ui.TextDisplay("## Confirmation"))
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.TextDisplay(
                f"**Nom actuel**\n`{_escape_text(old_name)}`\n\n"
                f"**Nouveau nom**\n`{_escape_text(new_name)}`"
            )
        )
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.ActionRow(
                CustomizationButton(self, "confirm", "Confirmer"),
                CustomizationButton(self, "cancel", "Annuler"),
            )
        )
        self.add_item(panel)

    async def apply(self, interaction: discord.Interaction) -> None:
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.service.edit_profile(
                interaction.user, username=self.new_name
            )
        except CustomizationError as error:
            await interaction.edit_original_response(
                view=StatusView(self.service, self.owner_id, str(error)),
                attachments=[],
            )
            return
        panel_updated = await self.parent_view.refresh_message()
        message = "Le nom global du bot a été modifié."
        if not panel_updated:
            message += " Le panneau principal n'a pas pu être actualisé."
        await interaction.edit_original_response(
            content=None,
            embeds=[],
            view=StatusView(self.service, self.owner_id, message),
            attachments=[],
        )

    async def cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            view=StatusView(
                self.service, self.owner_id, "Modification annulée."
            ),
            attachments=[],
        )


class StatusView(OwnerLayoutView):
    def __init__(
        self,
        service: CustomizationService,
        owner_id: int,
        message: str,
    ):
        super().__init__(service, owner_id)
        panel = container()
        panel.add_item(discord.ui.TextDisplay(message))
        panel.add_item(discord.ui.Separator(spacing=THEME.separator_spacing))
        panel.add_item(
            discord.ui.TextDisplay("-# Le profil global du bot est géré par Discord.")
        )
        self.add_item(panel)


