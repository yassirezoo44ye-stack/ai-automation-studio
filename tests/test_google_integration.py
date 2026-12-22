"""
Google integration and the OAuth connect flow.

Google's APIs are served by httpx.MockTransport and the token exchange is
faked, so no Google account is touched, no email is sent and no event or
file is created.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import base64
import email
import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.integrations import messaging
from app.integrations.google_provider import GOOGLE_SCOPES, GoogleProvider
from app.integrations.oauth import OAuthToken
from app.integrations.registry import IntegrationRegistry
from app.integrations.types import IntegrationCredential, ProviderType
from app.routers import integrations_oauth as flow
from app.tenancy import context as tenancy_context
from app.tenancy.context import OrgContext

ALL_SCOPES = list(GOOGLE_SCOPES.values())


@pytest.fixture(autouse=True)
def google_app(monkeypatch):
    monkeypatch.setenv("GOOGLE_INTEGRATION_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_INTEGRATION_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("FRONTEND_URL", "https://flow.example")
    monkeypatch.delenv("APP_URL", raising=False)


@pytest.fixture
def http(monkeypatch):
    seen: list[httpx.Request] = []
    replies: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply = replies.get(request.url.path)
        status, body = reply if reply else (404, {"error": {"message": "not found"}})
        return httpx.Response(status, json=body)

    monkeypatch.setattr(messaging, "transport", httpx.MockTransport(handler))
    return seen, replies


def _cred(scopes=None, expires_at=None, **secrets):
    base = {"access_token": "ya29.access", "refresh_token": "1//refresh"}
    base.update(secrets)
    return IntegrationCredential(
        "google", str(uuid.uuid4()), ProviderType.OAUTH2, secrets=base,
        metadata={"google_scopes": ALL_SCOPES if scopes is None else scopes},
        expires_at=time.time() + 3600 if expires_at is None else expires_at,
    )


# ── Provider ─────────────────────────────────────────────────────────────────

def test_oauth_config_asks_for_offline_access_and_the_three_scopes():
    cfg = GoogleProvider().oauth_config("https://api.example/cb")
    assert cfg.scopes[:2] == ["openid", "email"] and set(cfg.scopes[2:]) == set(ALL_SCOPES)
    assert cfg.extra_authorize_params["access_type"] == "offline"
    assert "test-client-secret" not in repr(cfg)


def test_not_configured_without_client_settings(monkeypatch):
    for name in ("GOOGLE_INTEGRATION_CLIENT_ID", "GOOGLE_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    assert GoogleProvider().is_configured() is False


async def test_connect_reads_the_profile_only(http):
    seen, replies = http
    replies["/v1/userinfo"] = (200, {"email": "owner@example.com"})
    assert await GoogleProvider().test_connection(_cred()) is True
    assert [r.method for r in seen] == ["GET"]


async def test_email_is_a_dry_run_by_default(http):
    seen, _ = http
    out = await GoogleProvider().send(_cred(), "مرحبا\nسطر ثاني",
                                      data={"kind": "email", "to": "client@example.com", "subject": "Hi"})
    assert seen == [] and out.dry_run and not out.delivered
    assert out.request["json"] == {"to": "client@example.com", "subject": "Hi", "body": "مرحبا\nسطر ثاني"}
    assert "ya29.access" not in json.dumps(out.request)


@pytest.mark.parametrize("to", ["", "not-an-email", "a@b.c, d@e.f", "x@y.com\nBcc: z@w.com"])
async def test_email_needs_exactly_one_valid_address(http, to):
    with pytest.raises(messaging.SendError, match="recipient"):
        await GoogleProvider().send(_cred(), "hi", data={"kind": "email", "to": to})


async def test_confirmed_email_is_sent_through_gmail(http):
    seen, replies = http
    replies["/gmail/v1/users/me/messages/send"] = (200, {"id": "msg1"})
    out = await GoogleProvider().send(_cred(), "Body text", confirm=True,
                                      data={"kind": "email", "to": "client@example.com", "subject": "Line\nBreak"})
    [req] = seen
    raw = json.loads(req.content)["raw"]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw))
    assert msg["To"] == "client@example.com" and msg["Subject"] == "Line Break"
    assert req.headers["authorization"] == "Bearer ya29.access"
    assert out.delivered and out.response["id"] == "msg1"


async def test_event_dry_run_and_confirmed_event_invites_nobody(http):
    seen, replies = http
    data = {"kind": "event", "start": "2026-12-24T10:00:00+04:00", "end": "2026-12-24T11:00:00+04:00"}
    preview = await GoogleProvider().send(_cred(), "Client call\nAgenda", data=data)
    assert preview.dry_run and preview.request["json"]["summary"] == "Client call"
    replies["/calendar/v3/calendars/primary/events"] = (200, {"id": "ev1", "htmlLink": "https://calendar.google.com/x"})
    out = await GoogleProvider().send(_cred(), "Client call", confirm=True, data=data)
    [req] = seen
    body = json.loads(req.content)
    assert req.url.params["sendUpdates"] == "none" and "attendees" not in body
    assert out.response == {"id": "ev1", "link": "https://calendar.google.com/x"}


@pytest.mark.parametrize("start,end,match", [
    ("2026-12-24T10:00:00+04:00", "2026-12-24T09:00:00+04:00", "end after"),
    ("2026-12-24T10:00:00", "2026-12-24T11:00:00", "time zone"),
    ("tomorrow", "2026-12-24T11:00:00+04:00", "valid"),
])
async def test_bad_event_times_are_rejected(http, start, end, match):
    with pytest.raises(messaging.SendError, match=match):
        await GoogleProvider().send(_cred(), "x", data={"kind": "event", "start": start, "end": end})


async def test_confirmed_file_is_uploaded_to_drive(http):
    seen, replies = http
    replies["/upload/drive/v3/files"] = (200, {"id": "f1", "webViewLink": "https://drive.google.com/f1"})
    out = await GoogleProvider().send(_cred(), "ملاحظات الاجتماع", confirm=True,
                                      data={"kind": "file", "name": "notes.txt"})
    [req] = seen
    assert req.url.params["uploadType"] == "multipart"
    assert "ملاحظات الاجتماع".encode() in req.content and b'"name": "notes.txt"' in req.content
    assert out.response["link"] == "https://drive.google.com/f1"


@pytest.mark.parametrize("name", ["", "../secret", "a/b.txt"])
async def test_bad_file_names_are_rejected(http, name):
    with pytest.raises(messaging.SendError, match="name"):
        await GoogleProvider().send(_cred(), "x", data={"kind": "file", "name": name})


async def test_unknown_kind_is_rejected(http):
    with pytest.raises(messaging.SendError, match="email, event or file"):
        await GoogleProvider().send(_cred(), "x", data={"kind": "sms"})


async def test_confirmed_action_needs_the_google_scope(http):
    seen, _ = http
    with pytest.raises(messaging.SendError, match="did not grant"):
        await GoogleProvider().send(_cred(scopes=[GOOGLE_SCOPES["drive_file"]]), "x", confirm=True,
                                    data={"kind": "email", "to": "a@example.com"})
    assert seen == []


async def test_expired_token_is_refreshed_before_sending(http, monkeypatch):
    seen, replies = http
    replies["/gmail/v1/users/me/messages/send"] = (200, {"id": "m"})

    async def fake_refresh(_config, *, refresh_token):
        assert refresh_token == "1//refresh"
        return OAuthToken(access_token="ya29.new", refresh_token="1//refresh", expires_at=time.time() + 3600)

    import app.integrations.google_provider as gp
    monkeypatch.setattr(gp, "refresh_access_token", fake_refresh)
    cred = _cred(expires_at=time.time() - 10)
    out = await GoogleProvider().send(cred, "x", confirm=True, data={"kind": "email", "to": "a@example.com"})
    assert seen[0].headers["authorization"] == "Bearer ya29.new"
    assert out.refreshed is True and cred.secrets["access_token"] == "ya29.new"


async def test_expired_without_refresh_token_asks_to_reconnect(http):
    cred = _cred(expires_at=time.time() - 10, refresh_token="")
    with pytest.raises(messaging.SendError, match="reconnect"):
        await GoogleProvider().send(cred, "x", confirm=True, data={"kind": "email", "to": "a@example.com"})


async def test_google_refusal_is_reported(http):
    _, replies = http
    replies["/gmail/v1/users/me/messages/send"] = (403, {"error": {"message": "Insufficient Permission"}})
    with pytest.raises(messaging.SendError, match="Insufficient Permission"):
        await GoogleProvider().send(_cred(), "x", confirm=True, data={"kind": "email", "to": "a@example.com"})


# ── Public paths ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path,public", [
    ("POST", "/api/integrations/oauth/google/authorize", True),
    ("GET", "/api/integrations/oauth/google/callback", True),
    ("GET", "/api/integrations/oauth/google/authorize", False),
    ("POST", f"/api/orgs/{uuid.uuid4()}/integrations/github/webhook", True),
    ("GET", f"/api/orgs/{uuid.uuid4()}/integrations/github/webhook", False),
    ("POST", f"/api/orgs/{uuid.uuid4()}/integrations/google/oauth/start", False),
    ("POST", f"/api/orgs/{uuid.uuid4()}/integrations/google/connect", False),
    ("POST", "/api/orgs/not-a-uuid/integrations/x/webhook", False),
])
def test_only_the_oauth_handoff_and_webhooks_skip_sign_in(method, path, public):
    assert flow.is_public_integration_request(method, path) is public


# ── OAuth flow over HTTP ─────────────────────────────────────────────────────

class FakeStore:
    def __init__(self):
        self.data: dict[str, dict] = {}

    async def set_json(self, key, value, ttl):
        self.data[key] = value

    async def get_json_and_delete(self, key):
        return self.data.pop(key, None)


class FakeService:
    def __init__(self):
        self.calls: list[dict] = []

    async def connect(self, **kwargs):
        self.calls.append(kwargs)
        return {"status": "connected"}


@pytest.fixture
def app_client(monkeypatch):
    store, service = FakeStore(), FakeService()
    registry = IntegrationRegistry()
    registry.register(GoogleProvider())

    async def fake_store():
        return store

    async def fake_exchange(config, *, code, code_verifier=None):
        assert code == "auth-code" and config.redirect_uri.endswith("/api/integrations/oauth/google/callback")
        return OAuthToken(access_token="ya29.a", refresh_token="1//r", expires_at=123.0,
                          raw={"scope": " ".join(["openid", *ALL_SCOPES])})

    async def fake_email(self, token):
        return "owner@example.com"

    monkeypatch.setattr(flow, "_store", fake_store)
    monkeypatch.setattr(flow, "get_integration_registry", lambda: registry)
    monkeypatch.setattr(flow, "get_integration_service", lambda: service)
    monkeypatch.setattr(flow, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(GoogleProvider, "account_email", fake_email)

    app = FastAPI()
    app.include_router(flow.start_router)
    app.include_router(flow.router)
    org_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    # The caller is a signed-in owner who holds integrations:manage.
    app.dependency_overrides[tenancy_context.org_context] = lambda: OrgContext(
        org_id, user_id, "owner@example.com", "owner")

    class _Tenancy:
        async def has_permission(self, org, user, *, resource, action):
            return (resource, action) == ("integrations", "manage")

    monkeypatch.setattr(tenancy_context, "get_tenancy_service", lambda: _Tenancy())
    return TestClient(app), store, service, org_id, user_id


def _start(client, org_id):
    res = client.post(f"/api/orgs/{org_id}/integrations/google/oauth/start")
    assert res.status_code == 200, res.text
    return res.json()


def _authorize(client, ticket, origin="https://flow.example"):
    return client.post("/api/integrations/oauth/google/authorize", data={"ticket": ticket},
                       headers={"origin": origin}, follow_redirects=False)


def test_full_flow_connects_the_account(app_client):
    client, store, service, org_id, user_id = app_client
    started = _start(client, org_id)
    assert started["auth_url"].endswith("/api/integrations/oauth/google/authorize")
    res = _authorize(client, started["ticket"])
    assert res.status_code == 303
    target = urlsplit(res.headers["location"])
    params = parse_qs(target.query)
    assert target.netloc == "accounts.google.com" and params["access_type"] == ["offline"]
    set_cookie = res.headers["set-cookie"]
    assert "HttpOnly" in set_cookie and "Path=/api/integrations/oauth" in set_cookie
    nonce = set_cookie.split(";", 1)[0].split("=", 1)[1]
    assert nonce
    cb = client.get("/api/integrations/oauth/google/callback",
                    params={"code": "auth-code", "state": params["state"][0]},
                    headers={"cookie": f"{flow.BIND_COOKIE}={nonce}"}, follow_redirects=False)
    assert cb.status_code == 303 and cb.headers["location"].startswith("https://flow.example/integrations?oauth=connected")
    [call] = service.calls
    assert call["organization_id"] == org_id and call["user_id"] == user_id
    assert call["secrets"] == {"access_token": "ya29.a", "refresh_token": "1//r"}
    assert set(call["metadata"]["google_scopes"]) >= set(ALL_SCOPES)
    assert call["expires_at"] == 123.0 and "gmail_send" in call["granted_scopes"]
    assert store.data == {}                       # state and ticket are single-use


def test_authorize_refuses_other_origins(app_client):
    client, _, _, org_id, _ = app_client
    started = _start(client, org_id)
    assert _authorize(client, started["ticket"], origin="https://evil.example").status_code == 403


def test_ticket_works_once(app_client):
    client, _, _, org_id, _ = app_client
    started = _start(client, org_id)
    assert _authorize(client, started["ticket"]).status_code == 303
    assert _authorize(client, started["ticket"]).status_code == 400


def test_callback_without_the_binding_cookie_connects_nothing(app_client):
    client, _, service, org_id, _ = app_client
    res = _authorize(client, _start(client, org_id)["ticket"])
    state = parse_qs(urlsplit(res.headers["location"]).query)["state"][0]
    cb = client.get("/api/integrations/oauth/google/callback", params={"code": "auth-code", "state": state},
                    headers={"cookie": f"{flow.BIND_COOKIE}=attacker-nonce"}, follow_redirects=False)
    assert "oauth=failed" in cb.headers["location"] and service.calls == []


def test_cancelled_consent_returns_to_flow(app_client):
    client, _, service, _, _ = app_client
    cb = client.get("/api/integrations/oauth/google/callback", params={"error": "access_denied"},
                    follow_redirects=False)
    assert "oauth=cancelled" in cb.headers["location"] and service.calls == []


def test_start_is_refused_when_google_is_not_configured(app_client, monkeypatch):
    client, _, _, org_id, _ = app_client
    monkeypatch.delenv("GOOGLE_INTEGRATION_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    assert client.post(f"/api/orgs/{org_id}/integrations/google/oauth/start").status_code == 503


def test_callback_does_not_echo_unknown_provider_text(app_client):
    client, store, service, org_id, user_id = app_client
    cb = client.get("/api/integrations/oauth/google%26oauth%3Dconnected/callback",
                    params={"code": "x", "state": "y"}, follow_redirects=False)
    assert cb.status_code == 303
    target = urlsplit(cb.headers["location"])
    assert target.netloc == "flow.example" and target.path == "/integrations"
    assert parse_qs(target.query) == {"oauth": ["failed"]}
    assert service.calls == []


def test_urls_use_the_public_app_url_behind_a_proxy(app_client, monkeypatch):
    # Render terminates TLS, so the app may see http://; Google needs the https APP_URL.
    monkeypatch.setenv("APP_URL", "https://api.flow.example/")
    client, store, service, org_id, user_id = app_client
    started = _start(client, org_id)
    assert started["auth_url"] == "https://api.flow.example/api/integrations/oauth/google/authorize"
    res = _authorize(client, started["ticket"])
    assert res.status_code == 303
    params = parse_qs(urlsplit(res.headers["location"]).query)
    assert params["redirect_uri"] == ["https://api.flow.example/api/integrations/oauth/google/callback"]


def test_urls_ignore_a_non_https_app_url(app_client, monkeypatch):
    monkeypatch.setenv("APP_URL", "http://localhost:8000")
    client, store, service, org_id, user_id = app_client
    started = _start(client, org_id)
    assert started["auth_url"] == "http://testserver/api/integrations/oauth/google/authorize"
