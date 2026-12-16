"""Subscription tokens stop working after logout-all, password change or reset.

Sub tokens are stateless HMAC tokens (TOKEN_TTL, 20 minutes). Before this
fix only JWT access tokens were revoked, so a stolen sub token outlived
"sign out everywhere" and a password change until it expired.
"""
import asyncio
import time
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

from app.core import auth
from app.core.auth import make_token, revoke_sub_tokens, verify_token


def _email() -> str:
    return f"revoke-{uuid.uuid4().hex[:8]}@example.com"


def test_token_issued_before_revocation_is_rejected():
    email = _email()
    old = make_token(email, trial=True, days_remaining=30)
    time.sleep(0.01)
    revoke_sub_tokens(email)
    assert verify_token(old) is None


def test_token_issued_after_revocation_is_valid():
    email = _email()
    revoke_sub_tokens(email)
    time.sleep(0.01)
    fresh = make_token(email, trial=True, days_remaining=30)
    assert verify_token(fresh) is not None


def test_revocation_is_case_insensitive_and_per_email():
    email = _email()
    other = _email()
    mine = make_token(email, trial=True, days_remaining=30)
    theirs = make_token(other, trial=True, days_remaining=30)
    time.sleep(0.01)
    revoke_sub_tokens(email.upper())
    assert verify_token(mine) is None
    assert verify_token(theirs) is not None


def test_legacy_token_without_iat_is_revoked():
    import base64
    import hashlib
    import hmac
    import json

    # Sign with the secret the verifier actually holds: other tests reload
    # app.core.config, which can leave its SESSION_SECRET out of step.
    email = _email()
    payload = {"e": email, "exp": int(time.time()) + auth.TOKEN_TTL, "trial": True, "dr": 30}
    data = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig = hmac.new(auth.SESSION_SECRET.encode(), data.encode(), hashlib.sha256).hexdigest()
    legacy = f"{data}.{sig}"
    assert verify_token(legacy) is not None
    time.sleep(0.01)
    revoke_sub_tokens(email)
    assert verify_token(legacy) is None


def test_logout_all_revokes_the_users_sub_tokens():
    email = _email()
    old = make_token(email, trial=True, days_remaining=30)
    time.sleep(0.01)
    conn = MagicMock()
    conn.execute = AsyncMock()
    pool = MagicMock()
    acquire = MagicMock()
    acquire.__aenter__ = AsyncMock(return_value=conn)
    acquire.__aexit__ = AsyncMock(return_value=False)
    pool.acquire = MagicMock(return_value=acquire)

    async def go():
        with patch("app.routers.auth_users.get_pool", return_value=pool), \
             patch("app.routers.auth_users.revoke_user_tokens", new=AsyncMock()), \
             patch("app.routers.auth_users.write_audit", new=AsyncMock()), \
             patch("app.routers.auth_users.asyncio") as mock_asyncio:
            mock_asyncio.create_task = MagicMock()
            req = MagicMock()
            req.headers = {}
            req.client = MagicMock()
            req.client.host = "127.0.0.1"
            from app.routers.auth_users import logout_all
            await logout_all({"id": str(uuid.uuid4()), "email": email}, req)

    asyncio.run(go())
    assert verify_token(old) is None
    auth._sub_revoked_before.pop(email, None)
