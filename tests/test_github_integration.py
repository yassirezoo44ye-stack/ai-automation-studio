"""
GitHub integration: read-only connect check, signed webhooks, and issue
creation that is a dry run unless confirmed.

All HTTP is served by httpx.MockTransport, so no repository is read and no
issue is opened for real.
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

from app.integrations import messaging
from app.integrations.github_provider import GitHubProvider, sign, split_issue
from app.integrations.service import IntegrationError, IntegrationService
from app.integrations.types import IntegrationCredential, ProviderType, WebhookEvent

TOKEN = "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"
SECRET = "hook-secret-0123456789"


@pytest.fixture
def http(monkeypatch):
    seen: list[httpx.Request] = []
    replies: dict[tuple[str, str], object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply = replies.get((request.method, request.url.path))
        if isinstance(reply, Exception):
            raise reply
        status, body = reply if reply else (404, {"message": "Not Found"})
        return httpx.Response(status, json=body)

    monkeypatch.setattr(messaging, "transport", httpx.MockTransport(handler))
    return seen, replies


def _cred(**secrets):
    base = {"token": TOKEN, "repo": "yassir/flow-demo"}
    base.update(secrets)
    return IntegrationCredential("github", str(uuid.uuid4()), ProviderType.API_KEY, secrets=base)


def _event(headers, body: bytes):
    return WebhookEvent(id="e1", provider_id="github", organization_id="o", headers=headers, body=body)


# 1
async def test_connect_reads_the_repository_only(http):
    seen, replies = http
    replies[("GET", "/repos/yassir/flow-demo")] = (200, {"full_name": "yassir/flow-demo"})
    assert await GitHubProvider().test_connection(_cred()) is True
    [req] = seen
    assert req.method == "GET" and req.headers["authorization"] == f"Bearer {TOKEN}"


# 2
async def test_connect_fails_for_unknown_repo_or_bad_token(http):
    assert await GitHubProvider().test_connection(_cred()) is False   # mock answers 404


# 3
@pytest.mark.parametrize("repo", ["", "just-a-name", "a/b/c", "../etc/passwd", "owner/..", "own er/name"])
async def test_bad_repo_names_are_rejected_without_a_request(http, repo):
    seen, _ = http
    assert await GitHubProvider().test_connection(_cred(repo=repo)) is False
    assert seen == []


# 4
async def test_connect_survives_network_errors(http):
    _, replies = http
    replies[("GET", "/repos/yassir/flow-demo")] = httpx.ConnectError("down")
    assert await GitHubProvider().test_connection(_cred()) is False


# 5
async def test_issue_is_a_dry_run_by_default(http):
    seen, _ = http
    result = await GitHubProvider().send(_cred(), "فشل تشغيل الوكيل\nالتفاصيل هنا")
    assert seen == [] and result.dry_run and not result.delivered
    assert result.request["json"] == {"title": "فشل تشغيل الوكيل", "body": "التفاصيل هنا"}
    assert result.request["url"] == "https://api.github.com/repos/yassir/flow-demo/issues"
    assert TOKEN not in json.dumps(result.request)


# 6
async def test_confirmed_issue_is_created_once(http):
    seen, replies = http
    replies[("POST", "/repos/yassir/flow-demo/issues")] = (
        201, {"number": 12, "html_url": "https://github.com/yassir/flow-demo/issues/12"})
    result = await GitHubProvider().send(_cred(), "Title\nBody", confirm=True, data={"labels": ["flow"]})
    [req] = seen
    assert json.loads(req.content) == {"title": "Title", "body": "Body", "labels": ["flow"]}
    assert result.delivered and result.response["number"] == 12
    assert TOKEN not in json.dumps(result.as_dict())


# 7
async def test_github_refusal_is_reported(http):
    _, replies = http
    replies[("POST", "/repos/yassir/flow-demo/issues")] = (403, {"message": "Resource not accessible"})
    with pytest.raises(messaging.SendError, match="Resource not accessible"):
        await GitHubProvider().send(_cred(), "Title", confirm=True)


# 8
async def test_bad_labels_are_ignored_and_list_is_capped(http):
    result = await GitHubProvider().send(_cred(), "T", data={"labels": [str(i) for i in range(20)]})
    assert len(result.request["json"]["labels"]) == 10
    result = await GitHubProvider().send(_cred(), "T", data={"labels": [1, 2]})
    assert "labels" not in result.request["json"]


# 9
def test_long_titles_are_shortened():
    title, body = split_issue("x" * 300 + "\nbody")
    assert len(title) == 120 and title.endswith("…") and body == "body"


# 10
async def test_send_needs_token_and_text(http):
    with pytest.raises(messaging.SendError, match="token"):
        await GitHubProvider().send(_cred(token=""), "T")
    with pytest.raises(messaging.SendError, match="empty"):
        await GitHubProvider().send(_cred(), "  ")


# 11
def test_webhook_signature_is_verified():
    p = GitHubProvider()
    body = b'{"action":"opened"}'
    good = _event({"x-hub-signature-256": sign(SECRET, body)}, body)
    tampered = _event({"x-hub-signature-256": sign(SECRET, body)}, b'{"action":"closed"}')
    unsigned = _event({}, body)
    assert p.verify_webhook_signature(good, SECRET) is True
    assert p.verify_webhook_signature(tampered, SECRET) is False
    assert p.verify_webhook_signature(unsigned, SECRET) is False
    assert p.verify_webhook_signature(good, "") is False


# 12
async def test_webhook_handler_tolerates_bad_json():
    await GitHubProvider().handle_webhook(_cred(), _event({"x-github-event": "push"}, b"not json"))


# 13
async def test_service_needs_write_scope_for_a_real_issue(http, monkeypatch):
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(return_value={"granted_scopes": ["receive"]})
    conn.execute = AsyncMock()
    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    from app.integrations import credential_store, registry
    reg = registry.IntegrationRegistry()
    reg.register(GitHubProvider())
    monkeypatch.setattr(registry, "get_integration_registry", lambda: reg)
    store = MagicMock()
    store.load = AsyncMock(return_value=_cred())
    monkeypatch.setattr(credential_store, "get_credential_store", lambda _pool: store)
    svc = IntegrationService(pool)
    with pytest.raises(IntegrationError, match="without permission to send"):
        await svc.send(provider_id="github", organization_id=str(uuid.uuid4()),
                       user_id=str(uuid.uuid4()), text="T", confirm=True)
    preview = await svc.send(provider_id="github", organization_id=str(uuid.uuid4()),
                             user_id=str(uuid.uuid4()), text="T")
    assert preview["dry_run"] is True and conn.execute.await_count == 0
