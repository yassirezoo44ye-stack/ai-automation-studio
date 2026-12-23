"""DELETE /api/auth/me — account deletion for password and OAuth-only accounts.

OAuth-only accounts have no password hash, and the endpoint used to treat
that as invalid credentials, so they could never delete themselves. What gets
deleted and cancelled is covered against Postgres in
test_account_lifecycle_postgres.py; these tests cover who may delete.
"""
import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.routers.auth_users import DeleteAccountRequest, delete_account
from app.services.account_lifecycle import DeletionPlan


def _pool(conn):
    acquire = MagicMock()
    acquire.__aenter__ = AsyncMock(return_value=conn)
    acquire.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.acquire = MagicMock(return_value=acquire)
    return pool


def _run(user_row, body, *, password_ok=True):
    conn = MagicMock()
    apply = AsyncMock()
    uid = str(uuid.uuid4())
    current = {"id": uid, "email": "owner@example.com"}
    req = MagicMock()
    req.headers = {}
    req.client = MagicMock()
    req.client.host = "127.0.0.1"

    async def go():
        with patch("app.routers.auth_users.get_pool", return_value=_pool(conn)), \
             patch("app.routers.auth_users._get_user_by_id", new=AsyncMock(return_value=user_row)), \
             patch("app.routers.auth_users.verify_password", return_value=password_ok), \
             patch("app.routers.auth_users.revoke_user_tokens", new=AsyncMock()) as revoke, \
             patch("app.services.account_lifecycle.plan_account_deletion",
                   new=AsyncMock(return_value=DeletionPlan())), \
             patch("app.services.account_lifecycle.apply_account_deletion", new=apply), \
             patch("app.core.auth.revoke_sub_tokens") as revoke_sub, \
             patch("app.routers.auth_users.write_audit", new=AsyncMock()):
            result = await delete_account(body, current, req)
            return result, revoke, revoke_sub

    result, revoke, revoke_sub = asyncio.run(go())
    revoke_sub.assert_called_once_with("owner@example.com")
    return result, apply, revoke


def test_oauth_only_account_can_delete_by_confirming_email():
    result, apply, revoke = _run(
        {"id": "x", "email": "owner@example.com", "password_hash": None},
        DeleteAccountRequest(email="Owner@Example.com"),
    )
    assert result == {"message": "Account deleted"}
    apply.assert_awaited_once()
    revoke.assert_awaited_once()


def test_password_account_still_needs_its_password():
    with pytest.raises(HTTPException) as exc:
        _run({"id": "x", "email": "owner@example.com", "password_hash": "hash"},
             DeleteAccountRequest(email="owner@example.com", password="wrong"),
             password_ok=False)
    assert exc.value.status_code == 400


def test_password_account_deletes_with_correct_password():
    result, apply, _ = _run(
        {"id": "x", "email": "owner@example.com", "password_hash": "hash"},
        DeleteAccountRequest(email="owner@example.com", password="right"),
    )
    assert result == {"message": "Account deleted"}
    apply.assert_awaited_once()


def test_wrong_email_is_refused_before_touching_the_database():
    with pytest.raises(HTTPException) as exc:
        _run({"id": "x", "email": "owner@example.com", "password_hash": None},
             DeleteAccountRequest(email="someone-else@example.com"))
    assert exc.value.status_code == 400
