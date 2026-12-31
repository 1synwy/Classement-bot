import asyncio
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


API_BASE_URL = "https://bot-hosting.net/api/v1"
REQUEST_TIMEOUT_SECONDS = 20


class BotHostingError(Exception):
    pass


def _error_for_status(status: int, retry_after: str | None = None) -> str:
    if status == 401:
        return "La clé API Bot-Hosting est invalide ou révoquée."
    if status == 403:
        return "La clé API doit avoir le droit deployments:power."
    if status == 404:
        return "L'identifiant du déploiement Bot-Hosting est introuvable."
    if status == 409:
        return "Le déploiement est occupé. Réessayez dans quelques instants."
    if status == 429:
        if retry_after and retry_after.isdigit():
            return f"Limite API atteinte. Réessayez dans {retry_after} secondes."
        return "Limite API atteinte. Réessayez dans quelques instants."
    if status >= 500:
        return "L'API Bot-Hosting est temporairement indisponible."
    return f"Bot-Hosting a refusé la demande (HTTP {status})."


def _send_restart_request(api_key: str, deployment_id: str) -> None:
    url = f"{API_BASE_URL}/deployments/{quote(deployment_id, safe='')}/power"
    request = Request(
        url,
        data=b'{"action":"restart"}',
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if not 200 <= response.status < 300:
                raise BotHostingError(_error_for_status(response.status))
    except HTTPError as error:
        retry_after = error.headers.get("Retry-After") if error.headers else None
        raise BotHostingError(
            _error_for_status(error.code, retry_after)
        ) from error
    except (TimeoutError, URLError) as error:
        raise BotHostingError(
            "Impossible de joindre l'API Bot-Hosting. "
            "La demande a peut-être été reçue; vérifiez le panel avant de réessayer."
        ) from error


async def restart_deployment(api_key: str, deployment_id: str) -> None:
    await asyncio.to_thread(_send_restart_request, api_key, deployment_id)
