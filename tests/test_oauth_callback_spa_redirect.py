"""OAuth callback failures must send a *browser* back to the SPA with a fixed
error code (never provider text), while API clients keep the original status
codes that the CSRF/state security tests rely on."""
from __future__ import annotations

import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

from app.routers.auth_users import router  # noqa: E402

HTML = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}

PROVIDERS = [
    ("/api/auth/google/callback", "app.routers.auth_users._GOOGLE_CLIENT_ID"),
    ("/api/auth/microsoft/callback", "app.routers.auth_users._MICROSOFT_CLIENT_ID"),
    ("/api/auth/github/callback", "app.routers.auth_users._GITHUB_CLIENT_ID"),
]


@pytest.fixture()
def client():
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False, follow_redirects=False) as c:
        yield c


@pytest.fixture(autouse=True)
def _isolate_redis():
    import app.core.cache.redis_adapter as redis_adapter_mod
    redis_adapter_mod._instance = None
    yield
    redis_adapter_mod._instance = None


def _stash_state(state: str, bind_nonce: str) -> None:
    import asyncio

    from app.core.cache.redis_adapter import get_redis

    async def _do():
        redis = await get_redis()
        await redis.set(f"oauth_state:{state}", bind_nonce, ttl=600)

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_do())
    finally:
        loop.close()


def _error_param(resp) -> str:
    assert resp.status_code in (302, 307), resp.status_code
    loc = urlparse(resp.headers["location"])
    assert loc.path == "/oauth-callback"
    return parse_qs(loc.query)["error"][0]


class _Unreachable:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **k):
        raise httpx.ConnectError("refused")

    async def get(self, *a, **k):
        raise httpx.ConnectError("refused")


@pytest.mark.parametrize("path,cid", PROVIDERS)
def test_browser_bad_state_redirects_with_fixed_code(client, path, cid):
    with patch(cid, "fake-id"):
        resp = client.get(path, params={"code": "c", "state": "never-stashed"}, headers=HTML)
    assert _error_param(resp) == "rejected"
    # Nothing from the server-side detail leaks into the URL.
    assert "CSRF" not in resp.headers["location"]


@pytest.mark.parametrize("path,cid", PROVIDERS)
def test_api_client_bad_state_keeps_400(client, path, cid):
    with patch(cid, "fake-id"):
        resp = client.get(path, params={"code": "c", "state": "never-stashed"})
    assert resp.status_code == 400


@pytest.mark.parametrize("path,cid", PROVIDERS)
def test_user_cancel_at_provider_is_reported_as_cancelled(client, path, cid):
    _stash_state("s1", "n1")
    with patch(cid, "fake-id"):
        resp = client.get(path, params={"state": "s1", "error": "access_denied"},
                          headers=HTML, cookies={"oauth_bind": "n1"})
    assert _error_param(resp) == "cancelled"


@pytest.mark.parametrize("path,cid", PROVIDERS)
def test_missing_code_is_no_longer_a_422(client, path, cid):
    _stash_state("s2", "n2")
    with patch(cid, "fake-id"):
        resp = client.get(path, params={"state": "s2"}, cookies={"oauth_bind": "n2"})
    assert resp.status_code == 400


@pytest.mark.parametrize("path,cid", PROVIDERS)
def test_provider_unreachable_redirects(client, path, cid):
    _stash_state("s3", "n3")
    with patch(cid, "fake-id"), \
         patch("app.routers.auth_users._httpx.AsyncClient", return_value=_Unreachable()):
        resp = client.get(path, params={"code": "c", "state": "s3"},
                          headers=HTML, cookies={"oauth_bind": "n3"})
    assert _error_param(resp) == "provider_unreachable"


def test_not_configured_redirects_as_unavailable(client):
    with patch("app.routers.auth_users._GOOGLE_CLIENT_ID", ""):
        resp = client.get("/api/auth/google/callback", params={"code": "c"}, headers=HTML)
    assert _error_param(resp) == "unavailable"
