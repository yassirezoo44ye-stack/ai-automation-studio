"""Regression tests from the user-journey review (signup → verify → login →
reset). Each test pins a bug that was live in production."""
import asyncio
import datetime
import importlib
import os
import secrets
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport


# ── H1: password-reset link lost its token ───────────────────────────────────

@pytest.mark.anyio
async def test_reset_email_links_to_frontend_not_api(monkeypatch):
    """The reset form is a frontend page; APP_URL is the API in production."""
    monkeypatch.setenv("APP_URL", "https://api.flow.example")
    monkeypatch.setenv("FRONTEND_URL", "https://flow.example")
    import app.core.email as email
    email = importlib.reload(email)
    sent = {}

    async def fake_send(to, subject, html):
        sent["html"] = html
    monkeypatch.setattr(email, "send_email", fake_send)

    await email.send_password_reset_email("u@example.com", "tok123")
    assert "https://flow.example/reset-password?token=tok123" in sent["html"]
    assert "api.flow.example" not in sent["html"]
    importlib.reload(email)


@pytest.mark.anyio
async def test_api_redirects_to_frontend_keep_query_string(monkeypatch):
    """A link that does land on the API must reach the frontend with ?token=."""
    import app.factory as factory
    monkeypatch.setattr(factory, "FRONTEND_URL", "https://flow.example")
    app = factory.create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/reset-password?token=abc%2B1&x=2")
        assert r.status_code == 302
        assert r.headers["location"] == "https://flow.example/reset-password?token=abc%2B1&x=2"

        r = await client.get("/?subscribed=1")
        assert r.headers["location"] == "https://flow.example?subscribed=1"

        r = await client.get("/")
        assert r.headers["location"] == "https://flow.example"

        r = await client.get("/automation")
        assert r.headers["location"] == "https://flow.example/automation"

        # The path can never move the redirect to another host.
        for raw in ("http://test//evil.example/x", "http://test/%5Cevil.example/x", "http://test/%2F%2Fevil.example"):
            r = await client.get(raw)
            assert r.status_code == 302
            assert r.headers["location"].startswith("https://flow.example/"), r.headers["location"]


# ── Model rules: email case, name length, one password rule ─────────────────

def test_auth_models_normalize_email_and_share_password_rule():
    from pydantic import ValidationError
    from app.routers.auth_users import (
        ChangePasswordRequest, ForgotPasswordRequest, LoginRequest,
        RegisterRequest, ResendVerificationRequest, ResetPasswordRequest,
    )
    mixed = "  Yassir.Test@Example.COM "
    assert RegisterRequest(name="Y", email=mixed, password="x" * 8).email == "yassir.test@example.com"
    assert LoginRequest(email=mixed, password="whatever").email == "yassir.test@example.com"
    assert ForgotPasswordRequest(email=mixed).email == "yassir.test@example.com"
    assert ResendVerificationRequest(email=mixed).email == "yassir.test@example.com"

    with pytest.raises(ValidationError, match="at most 100"):
        RegisterRequest(name="n" * 101, email="a@example.com", password="x" * 8)
    RegisterRequest(name="n" * 100, email="a@example.com", password="x" * 8)

    # Same limits and messages everywhere a password is set.
    short, long_ = "x" * 7, "x" * 129
    if True:
        with pytest.raises(ValidationError, match="at least 8"):
            RegisterRequest(name="Y", email="a@example.com", password=short)
        with pytest.raises(ValidationError, match="at least 8"):
            ResetPasswordRequest(token="t", password=short)
        with pytest.raises(ValidationError, match="at most 128"):
            ResetPasswordRequest(token="t", password=long_)
    fields = ChangePasswordRequest.model_fields
    pw_field = "new_password" if "new_password" in fields else "password"
    other = {k: "x" * 8 for k in fields if k != pw_field}
    with pytest.raises(ValidationError, match="at least 8"):
        ChangePasswordRequest(**other, **{pw_field: "short"})


# ── Real-Postgres journey checks (skipped when no local DB) ──────────────────



@pytest.fixture
async def pg_pool():
    asyncpg = pytest.importorskip("asyncpg")
    url = os.environ.get("DATABASE_URL", "")
    if "localhost" not in url and "127.0.0.1" not in url:
        pytest.skip("needs a local Postgres in DATABASE_URL")
    try:
        pool = await asyncpg.create_pool(url, min_size=1, max_size=4)
    except Exception:
        pytest.skip("local Postgres not reachable")
    from app.core.db import init_db
    async with pool.acquire() as conn:
        await init_db(conn)  # idempotent; also adds idx_users_email_lower
    created: list[str] = []
    yield pool, created
    async with pool.acquire() as conn:
        for email in created:
            await conn.execute("DELETE FROM users WHERE lower(email)=lower($1)", email)
    await pool.close()


def _request():
    from starlette.requests import Request
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [],
                    "client": ("127.0.0.1", 1), "query_string": b""})


async def _register(pool, email, *, send_fails=False):
    from app.routers import auth_users as au
    body = au.RegisterRequest(name="Journey", email=email, password="Str0ng!Passw0rd")

    async def fake_send(*a, **k):
        if send_fails:
            raise RuntimeError("SMTP down")

    with patch.object(au, "get_pool", return_value=pool), \
         patch.object(au, "send_verification_email", fake_send), \
         patch.object(au, "write_audit", lambda *a, **k: asyncio.sleep(0)):
        return await au.register(body, _request(), None)


async def test_email_case_does_not_create_second_account(pg_pool):
    from fastapi import HTTPException
    from app.routers import auth_users as au
    pool, created = pg_pool
    base = f"journey-{secrets.token_hex(4)}@example.com"
    created.append(base)
    await _register(pool, base.capitalize())
    with pytest.raises(HTTPException) as exc:
        await _register(pool, base.upper())
    assert exc.value.status_code == 409
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM users WHERE lower(email)=$1", base) == 1
        # An older row stored with capitals is still found by a lowercase lookup.
        user = await au._get_user_by_email(conn, base.upper())
    assert user is not None


async def test_register_survives_email_send_failure(pg_pool):
    pool, created = pg_pool
    email = f"journey-{secrets.token_hex(4)}@example.com"
    created.append(email)
    resp = await _register(pool, email, send_fails=True)
    assert resp["email_sent"] is False
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT 1 FROM users WHERE email=$1", email) == 1


async def test_reset_token_works_exactly_once_under_concurrency(pg_pool):
    from fastapi import HTTPException
    from app.routers import auth_users as au
    pool, created = pg_pool
    email = f"journey-{secrets.token_hex(4)}@example.com"
    created.append(email)
    await _register(pool, email)
    token = secrets.token_urlsafe(16)
    async with pool.acquire() as conn:
        uid = await conn.fetchval("SELECT id FROM users WHERE email=$1", email)
        await conn.execute(
            "INSERT INTO password_reset_tokens (token, user_id, expires_at) VALUES ($1,$2,$3)",
            au._reset_token_digest(token), uid, datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1),
        )
    body = au.ResetPasswordRequest(token=token, password="An0ther!Passw0rd")
    with patch.object(au, "get_pool", return_value=pool):
        results = await asyncio.gather(
            au.reset_password(body, None), au.reset_password(body, None),
            return_exceptions=True,
        )
    ok = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, HTTPException)]
    assert len(ok) == 1 and len(errors) == 1 and errors[0].status_code == 400


async def test_verify_link_second_click_is_rejected_and_expired_is_consumed(pg_pool):
    from fastapi import HTTPException
    from app.routers import auth_users as au
    pool, created = pg_pool
    email = f"journey-{secrets.token_hex(4)}@example.com"
    created.append(email)
    await _register(pool, email)
    now = datetime.datetime.now(datetime.timezone.utc)
    good, old = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    async with pool.acquire() as conn:
        uid = await conn.fetchval("SELECT id FROM users WHERE email=$1", email)
        await conn.execute(
            "INSERT INTO email_verification_tokens (token, user_id, expires_at) VALUES ($1,$2,$3),($4,$2,$5)",
            good, uid, now + datetime.timedelta(hours=1), old, now - datetime.timedelta(hours=1),
        )
    with patch.object(au, "get_pool", return_value=pool):
        await au.verify_email(good)
        with pytest.raises(HTTPException):
            await au.verify_email(good)
        with pytest.raises(HTTPException, match="expired"):
            await au.verify_email(old)
        with pytest.raises(HTTPException, match="Invalid"):
            await au.verify_email(old)  # expired token was consumed, as before
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT email_verified FROM users WHERE id=$1", uid) is True
