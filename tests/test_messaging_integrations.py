"""
Telegram and n8n integrations: connect checks, inbound verification, and
outbound sends that are dry runs unless confirmed.

Every HTTP call is served by httpx.MockTransport and DNS is faked, so no
real message is sent and no real workflow runs.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.core import ssrf_guard
from app.integrations import messaging
from app.integrations.n8n_provider import N8nProvider, sign
from app.integrations.service import IntegrationError, IntegrationService
from app.integrations.telegram_provider import TelegramProvider
from app.integrations.types import IntegrationCredential, ProviderType, WebhookEvent

TOKEN = "123456:ABCdefGhIJKlmnoPQRstuvWXyz0123456789"
N8N_URL = "https://n8n.example.com/webhook/flow"
SECRET = "s3cret-s3cret-s3cret"


@pytest.fixture
def http(monkeypatch):
    """MockTransport for messaging; DNS answers public for example.com."""
    seen: list[httpx.Request] = []
    replies: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply = replies.get(request.url.path.rsplit("/", 1)[-1]) or replies.get("*")
        if isinstance(reply, Exception):
            raise reply
        status, body = reply if reply else (200, {"ok": True, "result": {}})
        return httpx.Response(status, json=body)

    def fake_dns(host, *_a, **_k):
        ip = "10.0.0.5" if host.startswith("internal") else "93.184.216.34"
        return [(2, 1, 6, "", (ip, 0))]

    monkeypatch.setattr(messaging, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", fake_dns)
    return seen, replies


def _tg(**secrets):
    base = {"bot_token": TOKEN, "chat_id": "-100123"}
    base.update(secrets)
    return IntegrationCredential("telegram", str(uuid.uuid4()), ProviderType.API_KEY, secrets=base)


def _n8n(**secrets):
    base = {"webhook_url": N8N_URL, "webhook_secret": SECRET}
    base.update(secrets)
    return IntegrationCredential("n8n", str(uuid.uuid4()), ProviderType.CUSTOM, secrets=base)


def _event(provider, headers, body: bytes):
    return WebhookEvent(id="e1", provider_id=provider, organization_id="o", headers=headers, body=body)


# ── Telegram ─────────────────────────────────────────────────────────────────

async def test_telegram_connect_checks_the_bot_with_getme(http):
    seen, replies = http
    replies["getMe"] = (200, {"ok": True, "result": {"username": "flow_bot"}})
    assert await TelegramProvider().test_connection(_tg()) is True
    assert seen[0].method == "GET" and seen[0].url.path.endswith("/getMe")


async def test_telegram_connect_fails_on_bad_token(http):
    _, replies = http
    replies["getMe"] = (401, {"ok": False, "description": "Unauthorized"})
    assert await TelegramProvider().test_connection(_tg()) is False


async def test_telegram_connect_without_token_makes_no_request(http):
    seen, _ = http
    assert await TelegramProvider().test_connection(_tg(bot_token="")) is False and seen == []


async def test_telegram_connect_survives_network_errors(http):
    _, replies = http
    replies["getMe"] = httpx.ConnectError("down")
    assert await TelegramProvider().test_connection(_tg()) is False


async def test_telegram_send_is_a_dry_run_by_default(http):
    seen, _ = http
    result = await TelegramProvider().send(_tg(), "مرحبا من Flow")
    assert seen == []
    assert result.dry_run and not result.delivered
    assert result.request["json"] == {"chat_id": "-100123", "text": "مرحبا من Flow"}
    assert TOKEN not in json.dumps(result.request) and result.request["url"].endswith("/sendMessage")


async def test_telegram_confirmed_send_posts_once(http):
    seen, replies = http
    replies["sendMessage"] = (200, {"ok": True, "result": {"message_id": 42}})
    result = await TelegramProvider().send(_tg(), "hi", confirm=True)
    assert len(seen) == 1 and seen[0].method == "POST"
    assert json.loads(seen[0].content) == {"chat_id": "-100123", "text": "hi"}
    assert result.delivered and result.response == {"message_id": 42}
    assert TOKEN not in json.dumps(result.as_dict())


async def test_telegram_refusal_is_reported(http):
    _, replies = http
    replies["sendMessage"] = (400, {"ok": False, "description": "chat not found"})
    with pytest.raises(messaging.SendError, match="chat not found"):
        await TelegramProvider().send(_tg(), "hi", confirm=True)


async def test_telegram_needs_a_chat_and_text(http):
    with pytest.raises(messaging.SendError, match="chat_id"):
        await TelegramProvider().send(_tg(chat_id=""), "hi")
    with pytest.raises(messaging.SendError, match="empty"):
        await TelegramProvider().send(_tg(), "   ")
    with pytest.raises(messaging.SendError, match="longer"):
        await TelegramProvider().send(_tg(), "x" * 5000)


def test_telegram_webhook_requires_the_secret_token():
    p = TelegramProvider()
    good = _event("telegram", {"x-telegram-bot-api-secret-token": "abc"}, b"{}")
    bad = _event("telegram", {"x-telegram-bot-api-secret-token": "nope"}, b"{}")
    assert p.verify_webhook_signature(good, "abc") is True
    assert p.verify_webhook_signature(bad, "abc") is False
    assert p.verify_webhook_signature(good, "") is False


async def test_telegram_webhook_tolerates_bad_json():
    await TelegramProvider().handle_webhook(_tg(), _event("telegram", {}, b"not json"))


def test_telegram_send_scope_is_marked_sensitive():
    scopes = {s.id: s.sensitive for s in TelegramProvider().scopes()}
    assert scopes == {"send": True, "receive": False}


def test_credential_repr_never_shows_the_token():
    assert TOKEN not in repr(_tg())


# ── n8n ──────────────────────────────────────────────────────────────────────

async def test_n8n_connect_validates_without_calling_the_workflow(http):
    seen, _ = http
    assert await N8nProvider().test_connection(_n8n()) is True
    assert seen == []


@pytest.mark.parametrize("url", [
    "http://n8n.example.com/webhook/flow",          # not https
    "https://internal.n8n.local/webhook/flow",      # private address
    "https://127.0.0.1/webhook/flow",               # loopback
    "https://169.254.169.254/latest/meta-data",     # cloud metadata
])
async def test_n8n_rejects_unsafe_urls(http, url):
    assert await N8nProvider().test_connection(_n8n(webhook_url=url)) is False


async def test_n8n_requires_a_long_secret(http):
    assert await N8nProvider().test_connection(_n8n(webhook_secret="short")) is False


async def test_n8n_send_is_a_dry_run_by_default(http):
    seen, _ = http
    result = await N8nProvider().send(_n8n(), "lead from form", data={"name": "Sara"})
    assert seen == [] and result.dry_run and not result.delivered
    assert result.request["json"]["data"] == {"name": "Sara"}
    assert SECRET not in json.dumps(result.request)


async def test_n8n_confirmed_send_is_signed(http):
    seen, replies = http
    replies["*"] = (200, {"received": True})
    result = await N8nProvider().send(_n8n(), "hello", confirm=True)
    [req] = seen
    assert req.headers["x-flow-signature"] == sign(SECRET, req.content)
    assert json.loads(req.content)["event"] == "flow.message"
    assert result.delivered and result.response == {"status": 200}


async def test_n8n_error_status_is_reported(http):
    _, replies = http
    replies["*"] = (500, {})
    with pytest.raises(messaging.SendError, match="HTTP 500"):
        await N8nProvider().send(_n8n(), "hello", confirm=True)


async def test_n8n_send_rechecks_the_url(http):
    seen, _ = http
    with pytest.raises(messaging.SendError, match="not allowed"):
        await N8nProvider().send(_n8n(webhook_url="https://internal.box/x"), "hi", confirm=True)
    assert seen == []


def test_n8n_callback_signature_is_verified():
    p = N8nProvider()
    body = b'{"event":"done"}'
    good = _event("n8n", {"x-flow-signature": sign(SECRET, body)}, body)
    tampered = _event("n8n", {"x-flow-signature": sign(SECRET, body)}, b'{"event":"evil"}')
    assert p.verify_webhook_signature(good, SECRET) is True
    assert p.verify_webhook_signature(tampered, SECRET) is False
    assert p.verify_webhook_signature(good, "") is False


# ── Service: permission, connection and audit ────────────────────────────────

def _service(row, monkeypatch, credential):
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(return_value=row)
    conn.execute = AsyncMock(return_value="INSERT 0 1")
    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    from app.integrations import credential_store, registry
    reg = registry.IntegrationRegistry()
    reg.register(TelegramProvider())
    reg.register(N8nProvider())
    monkeypatch.setattr(registry, "get_integration_registry", lambda: reg)
    store = MagicMock()
    store.load = AsyncMock(return_value=credential)
    monkeypatch.setattr(credential_store, "get_credential_store", lambda _pool: store)
    return IntegrationService(pool), conn


async def test_service_dry_run_writes_no_audit_row(http, monkeypatch):
    svc, conn = _service({"granted_scopes": []}, monkeypatch, _tg())
    out = await svc.send(provider_id="telegram", organization_id=str(uuid.uuid4()),
                         user_id=str(uuid.uuid4()), text="hi")
    assert out["dry_run"] is True and conn.execute.await_count == 0


async def test_service_confirmed_send_needs_the_send_scope(http, monkeypatch):
    svc, _ = _service({"granted_scopes": ["receive"]}, monkeypatch, _tg())
    with pytest.raises(IntegrationError, match="without permission to send"):
        await svc.send(provider_id="telegram", organization_id=str(uuid.uuid4()),
                       user_id=str(uuid.uuid4()), text="hi", confirm=True)


async def test_service_confirmed_send_is_audited(http, monkeypatch):
    _, replies = http
    replies["sendMessage"] = (200, {"ok": True, "result": {"message_id": 7}})
    svc, conn = _service({"granted_scopes": ["send"]}, monkeypatch, _tg())
    out = await svc.send(provider_id="telegram", organization_id=str(uuid.uuid4()),
                         user_id=str(uuid.uuid4()), text="hi", confirm=True)
    assert out["delivered"] is True
    assert "integration.message_sent" in conn.execute.await_args.args[0]


async def test_service_refuses_when_not_connected(http, monkeypatch):
    svc, _ = _service(None, monkeypatch, _n8n())
    with pytest.raises(IntegrationError, match="not connected"):
        await svc.send(provider_id="n8n", organization_id=str(uuid.uuid4()),
                       user_id=str(uuid.uuid4()), text="hi")


async def test_service_turns_send_errors_into_integration_errors(http, monkeypatch):
    svc, _ = _service({"granted_scopes": ["send"]}, monkeypatch, _tg(chat_id=""))
    with pytest.raises(IntegrationError, match="chat_id"):
        await svc.send(provider_id="telegram", organization_id=str(uuid.uuid4()),
                       user_id=str(uuid.uuid4()), text="hi")
