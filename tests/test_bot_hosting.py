import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from cogs.administration import AdministrationCog
from services import bot_hosting
from services.bot_hosting import BotHostingError, _send_restart_request


def test_restart_request_uses_power_scope_and_restart_action(monkeypatch):
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.method
        captured["headers"] = request.header_items()
        captured["body"] = json.loads(request.data)
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(bot_hosting, "urlopen", fake_urlopen)

    _send_restart_request("secret-key", "deploy id/one")

    assert captured["url"].endswith("/deployments/deploy%20id%2Fone/power")
    assert captured["method"] == "POST"
    assert dict(captured["headers"])["Authorization"] == "Bearer secret-key"
    assert captured["body"] == {"action": "restart"}
    assert captured["timeout"] > 0


def test_restart_request_reports_insufficient_scope_without_leaking_key(monkeypatch):
    headers = {"Content-Type": "application/json"}

    def fake_urlopen(_request, **_kwargs):
        raise HTTPError(
            "https://bot-hosting.net/api/v1/deployments/123/power",
            403,
            "Forbidden",
            headers,
            None,
        )

    monkeypatch.setattr(bot_hosting, "urlopen", fake_urlopen)

    with pytest.raises(BotHostingError, match="deployments:power") as error:
        _send_restart_request("secret-key", "123")

    assert "secret-key" not in str(error.value)


@pytest.mark.asyncio
async def test_update_command_requires_hosting_configuration(monkeypatch):
    monkeypatch.delenv("BH_API_KEY", raising=False)
    monkeypatch.delenv("BH_DEPLOYMENT_ID", raising=False)
    sent_messages = []

    class FakeContext:
        async def send(self, content):
            sent_messages.append(content)

    await AdministrationCog.update_hosted_bot.callback(
        SimpleNamespace(), FakeContext()
    )

    assert len(sent_messages) == 1
    assert "BH_API_KEY" in sent_messages[0]
    assert "BH_DEPLOYMENT_ID" in sent_messages[0]


@pytest.mark.asyncio
async def test_update_command_reports_accepted_restart(monkeypatch):
    monkeypatch.setenv("BH_API_KEY", "test-key")
    monkeypatch.setenv("BH_DEPLOYMENT_ID", "123")
    restart_calls = []

    async def fake_restart(api_key, deployment_id):
        restart_calls.append((api_key, deployment_id))

    monkeypatch.setattr(
        "cogs.administration.restart_deployment", fake_restart
    )

    class FakeMessage:
        def __init__(self, content):
            self.content = content

        async def edit(self, *, content):
            self.content = content

    class FakeContext:
        async def send(self, content):
            self.message = FakeMessage(content)
            return self.message

    ctx = FakeContext()
    await AdministrationCog.update_hosted_bot.callback(
        SimpleNamespace(), ctx
    )

    assert restart_calls == [("test-key", "123")]
    assert "Demande acceptée" in ctx.message.content
    assert "Pull automatically at every restart" in ctx.message.content
