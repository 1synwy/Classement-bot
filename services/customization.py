import asyncio
import ipaddress
import logging
import socket
import warnings
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urljoin, urlsplit, urlunsplit

import aiohttp
import discord
from PIL import Image, ImageOps, UnidentifiedImageError


log = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 7 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 16_000_000
MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 3
IMAGE_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=5)
SUPPORTED_IMAGE_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
IMAGE_EXTENSIONS = {
    "JPEG": "jpg",
    "PNG": "png",
    "GIF": "gif",
    "WEBP": "webp",
}


class _UnsetType:
    pass


_UNSET = _UnsetType()


class CustomizationError(Exception):
    pass


class OwnerVerificationError(CustomizationError):
    pass


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    format: str
    width: int
    height: int

    @property
    def filename(self) -> str:
        return f"bot-profile.{IMAGE_EXTENSIONS[self.format]}"


class PublicResolver(aiohttp.abc.AbstractResolver):
    def __init__(self):
        self._resolver = aiohttp.resolver.DefaultResolver()

    async def resolve(
        self, host: str, port: int = 0, family: int = socket.AF_INET
    ) -> list[dict]:
        records = await self._resolver.resolve(host, port, family)
        if not records or any(
            not ipaddress.ip_address(record["host"]).is_global
            for record in records
        ):
            raise OSError("Non-public address rejected.")
        return records

    async def close(self) -> None:
        await self._resolver.close()


def validate_image(data: bytes) -> PreparedImage:
    if not data:
        raise CustomizationError("Le fichier image est vide.")
    if len(data) > MAX_IMAGE_BYTES:
        raise CustomizationError("L'image dépasse la limite de 7 Mio.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                image_format = image.format
                width, height = image.size
                frames = getattr(image, "n_frames", 1)
                image.verify()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as error:
        raise CustomizationError("Le fichier n'est pas une image valide.") from error

    if image_format not in SUPPORTED_IMAGE_FORMATS:
        raise CustomizationError(
            "Formats acceptés : PNG, JPEG, GIF et WEBP."
        )
    if (
        width < 1
        or height < 1
        or width > MAX_IMAGE_DIMENSION
        or height > MAX_IMAGE_DIMENSION
        or width * height > MAX_IMAGE_PIXELS
    ):
        raise CustomizationError(
            "Les dimensions maximales sont 4096 x 4096 pixels "
            "(16 mégapixels)."
        )
    if frames < 1:
        raise CustomizationError("L'image ne contient aucune image exploitable.")
    return PreparedImage(data, image_format, width, height)


def prepare_image(data: bytes, kind: str) -> PreparedImage:
    prepared = validate_image(data)
    if kind != "banner" or prepared.width / prepared.height == 3:
        return prepared

    try:
        with Image.open(BytesIO(data)) as image:
            if getattr(image, "n_frames", 1) > 1:
                return prepared
            image = ImageOps.exif_transpose(image)
            width, height = image.size
            target_ratio = 3.0
            if width / height > target_ratio:
                crop_width = max(1, round(height * target_ratio))
                left = (width - crop_width) // 2
                image = image.crop((left, 0, left + crop_width, height))
            else:
                crop_height = max(1, round(width / target_ratio))
                top = (height - crop_height) // 2
                image = image.crop((0, top, width, top + crop_height))

            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            output = BytesIO()
            image.save(output, format="PNG", optimize=True)
    except (OSError, ValueError) as error:
        raise CustomizationError("L'image de bannière n'a pas pu être préparée.") from error

    return validate_image(output.getvalue())


def _validated_https_url(url: str) -> str:
    if len(url) > MAX_URL_LENGTH:
        raise CustomizationError("L'URL dépasse la longueur autorisée.")
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError as error:
        raise CustomizationError("L'URL est invalide.") from error

    host = parsed.hostname
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise CustomizationError(
            "Utilisez une URL HTTPS publique, sans identifiant ni port personnalisé."
        )

    normalized_host = host.rstrip(".").lower()
    if normalized_host == "localhost" or normalized_host.endswith(
        (".localhost", ".local", ".internal")
    ):
        raise CustomizationError("Les adresses locales ou internes sont interdites.")
    try:
        address = ipaddress.ip_address(normalized_host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise CustomizationError("Les adresses IP privées ou réservées sont interdites.")

    return urlunsplit(
        (
            "https",
            parsed.netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )


async def download_https_image(url: str) -> bytes:
    current_url = _validated_https_url(url)
    connector = aiohttp.TCPConnector(
        resolver=PublicResolver(),
        use_dns_cache=False,
        force_close=True,
    )
    try:
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=IMAGE_TIMEOUT,
            trust_env=False,
        ) as session:
            for redirect_count in range(MAX_REDIRECTS + 1):
                async with session.get(
                    current_url, allow_redirects=False
                ) as response:
                    if response.status in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        if not location or redirect_count == MAX_REDIRECTS:
                            raise CustomizationError(
                                "L'URL redirige trop souvent ou vers une adresse invalide."
                            )
                        current_url = _validated_https_url(
                            urljoin(current_url, location)
                        )
                        continue
                    if response.status != 200:
                        raise CustomizationError(
                            f"Le serveur de l'image a répondu HTTP {response.status}."
                        )

                    content_length = response.content_length
                    if content_length is not None and content_length > MAX_IMAGE_BYTES:
                        raise CustomizationError(
                            "L'image dépasse la limite de 7 Mio."
                        )
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        data.extend(chunk)
                        if len(data) > MAX_IMAGE_BYTES:
                            raise CustomizationError(
                                "L'image dépasse la limite de 7 Mio."
                            )
                    return bytes(data)
    except CustomizationError:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as error:
        raise CustomizationError(
            "L'image n'a pas pu être téléchargée depuis cette URL HTTPS publique."
        ) from error

    raise CustomizationError("Le téléchargement de l'image n'a pas abouti.")


def validate_username(value: str, current_name: str) -> str:
    normalized = " ".join(value.split())
    if not 2 <= len(normalized) <= 32:
        raise CustomizationError("Le nom doit contenir entre 2 et 32 caractères.")
    lowered = normalized.casefold()
    if any(token in lowered for token in ("@", "#", ":", "```", "discord")):
        raise CustomizationError(
            "Ce nom contient un caractère ou un terme interdit par Discord."
        )
    if lowered in {"everyone", "here"}:
        raise CustomizationError("Ce nom n'est pas autorisé par Discord.")
    if normalized == current_name:
        raise CustomizationError("Ce nom est déjà le nom actuel du bot.")
    return normalized


def format_profile_error(error: discord.HTTPException) -> str:
    status = error.status
    headers = getattr(getattr(error, "response", None), "headers", {})
    retry_after = getattr(error, "retry_after", None)
    if retry_after is None:
        header_value = headers.get("Retry-After") if headers else None
        try:
            retry_after = float(header_value) if header_value is not None else None
        except (TypeError, ValueError):
            retry_after = None

    if status == 400:
        return (
            "Discord a refusé cette modification. Vérifiez le nom, le format "
            "et les dimensions de l'image."
        )
    if status == 403:
        return (
            "Discord n'autorise pas cette modification pour ce compte de bot. "
            "Cette option peut ne pas être disponible via l'API."
        )
    if status == 429:
        if retry_after is not None:
            return f"Discord impose une limite. Réessayez dans {retry_after:g} secondes."
        return "Discord impose une limite de fréquence. Réessayez plus tard."
    return f"Discord n'a pas pu modifier le profil (HTTP {status})."


class CustomizationService:
    def __init__(self, bot):
        self.bot = bot
        self.current_user = bot.user
        self._profile_lock = asyncio.Lock()

    async def is_owner(self, user: discord.abc.User) -> bool:
        try:
            return await self.bot.is_owner(user)
        except (discord.HTTPException, discord.RateLimited) as error:
            log.exception("Impossible de vérifier le propriétaire du bot.")
            raise OwnerVerificationError(
                "La propriété du bot n'a pas pu être vérifiée. Réessayez."
            ) from error

    async def edit_profile(
        self,
        requester: discord.abc.User,
        *,
        username: str | None | _UnsetType = _UNSET,
        avatar: bytes | None | _UnsetType = _UNSET,
        banner: bytes | None | _UnsetType = _UNSET,
    ) -> discord.ClientUser:
        if not await self.is_owner(requester):
            raise OwnerVerificationError(
                "Seul le propriétaire du bot peut modifier son profil."
            )
        async with self._profile_lock:
            if not await self.is_owner(requester):
                raise OwnerVerificationError(
                    "Le propriétaire du bot n'a pas pu être vérifié."
                )
            if self.current_user is None:
                raise CustomizationError("Le profil du bot n'est pas disponible.")
            payload: dict[str, str | bytes | None] = {}
            if not isinstance(username, _UnsetType):
                payload["username"] = username
            if not isinstance(avatar, _UnsetType):
                payload["avatar"] = avatar
            if not isinstance(banner, _UnsetType):
                payload["banner"] = banner
            if not payload:
                raise CustomizationError("Aucune modification n'a été demandée.")
            try:
                updated_user = await self.current_user.edit(**payload)
            except discord.RateLimited as error:
                raise CustomizationError(
                    f"Discord impose une limite. Réessayez dans "
                    f"{error.retry_after:g} secondes."
                ) from error
            except discord.HTTPException as error:
                raise CustomizationError(format_profile_error(error)) from error
            except ValueError as error:
                raise CustomizationError(
                    "Discord ne reconnaît pas le format de l'image."
                ) from error
            self.current_user = updated_user
            return updated_user
