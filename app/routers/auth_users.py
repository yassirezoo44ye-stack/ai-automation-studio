"""
Full user authentication router.

Endpoints:
  POST /api/auth/register
  POST /api/auth/login
  POST /api/auth/refresh
  POST /api/auth/logout
  POST /api/auth/logout-all
  GET  /api/auth/verify-email/{token}
  POST /api/auth/resend-verification
  POST /api/auth/forgot-password
  POST /api/auth/reset-password
  GET  /api/auth/me
  PUT  /api/auth/me
  PUT  /api/auth/me/password
  GET  /api/auth/sessions
  DELETE /api/auth/sessions/{session_id}
  DELETE /api/auth/me
  GET  /api/auth/me/export
"""
import asyncio
import datetime
import hashlib
import hmac
import json
from asyncio import to_thread as _to_thread
import logging
import secrets
import uuid
from typing import Annotated

import asyncpg
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, field_validator

from app.core.db import get_pool, write_audit
from app.core.email import send_password_reset_email, send_verification_email
from app.core.observability.tracer import get_tracer
from app.core.rate_limit import (
    make_rate_limit_dep,
    check_login_locked_async,
    record_login_failure_async,
    clear_login_failures_async,
)
from app.core.jwt_utils import (
    REFRESH_EXPIRE_DAYS_REMEMBER,
    REFRESH_EXPIRE_DAYS_SESSION,
    decode_access_token,
    make_access_token,
    make_refresh_token,
    revoke_user_tokens,
)
from app.core.passwords import hash_password, verify_password
from app.core.legal import TERMS_VERSION

log = logging.getLogger(__name__)

# Password-reset links: short-lived, single-use, stored only as a SHA-256 hash
# so a read of password_reset_tokens (backup, SQL injection elsewhere, a
# support query) cannot be replayed into an account takeover.
PASSWORD_RESET_TTL = datetime.timedelta(minutes=30)


def _reset_token_digest(raw: str) -> str:
    """Keyed digest (HMAC-SHA256 with a SESSION_SECRET-bound key) of a random
    256-bit reset token. The token is not a password, so a slow KDF adds
    nothing; the key means a leaked table alone can't even confirm a guess."""
    from app.core.config import SESSION_SECRET
    key = hashlib.sha256(f"{SESSION_SECRET}:password-reset".encode("utf-8")).digest()
    return hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()


def _email_fingerprint(email: str) -> str:
    """Stable, non-reversible id for logs — never log the raw address."""
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:12]


def _record_failed_login_event(email: str, ip: str, reason: str) -> None:
    log.warning("auth.login_failed reason=%s account=%s ip=%s",
                reason, _email_fingerprint(email), ip)
    try:
        from app.core.observability.metrics import get_metrics
        get_metrics().counter("auth_login_failures_total").inc()
    except Exception:
        pass


# Pre-computed once at startup; used as a timing sentinel so the response time
# for a non-existent account is indistinguishable from a wrong-password attempt.
_TIMING_DUMMY_HASH: str = hash_password("__timing_sentinel_do_not_use__")


# bcrypt is deliberately slow (~0.3 s of CPU per call on a small instance).
# Called directly from an async handler it blocks the event loop, so every
# other request on the server waits behind each login (performance audit
# M1: 5 simultaneous logins delayed /health by 1.4 s). pyca/bcrypt releases
# the GIL while hashing, so a worker thread keeps the loop free. The module
# globals are looked up at call time, so tests can still patch them here.
async def _hash_pw(plain: str) -> str:
    return await _to_thread(hash_password, plain)


async def _verify_pw(plain: str, hashed: str) -> bool:
    return await _to_thread(verify_password, plain, hashed)

router = APIRouter(prefix="/api/auth", tags=["auth"])

_bearer = HTTPBearer(auto_error=False)

# 10 attempts per minute per IP on unauthenticated auth endpoints.
# The global 300/min limit in factory.py applies on top of this.
_auth_rl = Depends(make_rate_limit_dep(
    "auth",
    max_calls=10,
    window=60,
    error_detail="Too many authentication attempts — please wait a minute.",
))

# Re-authentication endpoints for signed-in users (password change, MFA
# disable / backup codes): each one checks a secret, so without a limit a
# stolen session could brute-force the current password or TOTP code.
_reauth_rl = Depends(make_rate_limit_dep(
    "auth_reauth",
    max_calls=5,
    window=60,
    error_detail="Too many attempts — please wait a minute.",
))

# /refresh gets its own, wider bucket. It used to share the 10/min "auth"
# bucket above with login/register/reset, but the SPA calls it on every page
# load and every new tab, so ~10 reloads in a minute locked a signed-in user
# out behind a full-screen 429 (and also ate the login budget). Brute-forcing
# a random 256-bit rotating refresh token is not a realistic threat, so a
# higher per-IP ceiling keeps abuse protection without breaking normal use.
REFRESH_RATE_LIMIT_MAX_CALLS = 60
_refresh_rl = Depends(make_rate_limit_dep(
    "auth_refresh",
    max_calls=REFRESH_RATE_LIMIT_MAX_CALLS,
    window=60,
    error_detail="Too many session refreshes — please wait a moment.",
))


# ── Helpers ───────────────────────────────────────────────────────────────────


def _client_ip(request: Request) -> str:
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )


async def get_current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    """Dependency: decode JWT and return user dict {id, email}."""
    if not creds:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token expired") from None
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from None
    return {"id": payload["sub"], "email": payload["email"]}


async def _get_user_by_email(conn, email: str):
    return await conn.fetchrow(
        "SELECT id, email, name, password_hash, email_verified, avatar_url, created_at "
        "FROM users WHERE lower(email)=$1 "
        # Older rows may differ only by case: prefer the verified, oldest one.
        "ORDER BY email_verified DESC, created_at ASC LIMIT 1",
        normalize_email(email),
    )


async def _get_user_by_id(conn, user_id: str):
    return await conn.fetchrow(
        "SELECT id, email, name, password_hash, email_verified, avatar_url, created_at "
        "FROM users WHERE id=$1",
        uuid.UUID(user_id),
    )


async def _create_session(conn, user_id: str, remember: bool, ip: str, ua: str) -> str:
    refresh_token = make_refresh_token()
    days = REFRESH_EXPIRE_DAYS_REMEMBER if remember else REFRESH_EXPIRE_DAYS_SESSION
    expires_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)
    await conn.execute(
        """INSERT INTO user_sessions (id, user_id, refresh_token, ip_address, user_agent, expires_at)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        uuid.uuid4(),
        uuid.UUID(user_id),
        refresh_token,
        ip,
        ua,
        expires_at,
    )
    return refresh_token


def _user_response(user) -> dict:
    return {
        "id": str(user["id"]),
        "email": user["email"],
        "name": user["name"],
        "email_verified": user["email_verified"],
        "avatar_url": user["avatar_url"],
        "created_at": user["created_at"].isoformat() if user["created_at"] else None,
        # OAuth-only accounts have no password; the UI uses this to decide how
        # to confirm account deletion.
        "has_password": bool(user["password_hash"]) if "password_hash" in user else True,
    }


# ── Models ────────────────────────────────────────────────────────────────────


def normalize_email(value: str) -> str:
    """Emails are matched case-insensitively. A phone keyboard that capitalises
    the first letter must not create a second account or fail sign-in."""
    return value.strip().lower()


def _check_password_strength(value: str) -> str:
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(value) > 128:
        raise ValueError("Password must be at most 128 characters")
    return value


class _EmailField(BaseModel):
    email: EmailStr

    @field_validator("email", mode="after")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize_email(v)



class RegisterRequest(_EmailField):
    name: str
    password: str

    @field_validator("password")
    @classmethod
    def strong_password(cls, v: str) -> str:
        return _check_password_strength(v)

    @field_validator("name")
    @classmethod
    def non_empty_name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Name cannot be empty")
        if len(v.strip()) > 100:
            raise ValueError("Name must be at most 100 characters")
        return v.strip()


class LoginRequest(_EmailField):
    password: str
    remember: bool = False


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(_EmailField):
    pass


class ResetPasswordRequest(BaseModel):
    token: str
    password: str

    @field_validator("password")
    @classmethod
    def strong_password(cls, v: str) -> str:
        return _check_password_strength(v)


class UpdateProfileRequest(BaseModel):
    name: str | None = None
    avatar_url: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty")
        if len(v) > 100:
            raise ValueError("name is too long")
        return v

    @field_validator("avatar_url")
    @classmethod
    def validate_avatar_url(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not v.startswith("https://"):
            raise ValueError("avatar_url must be an https:// URL")
        if len(v) > 512:
            raise ValueError("avatar_url is too long")
        return v


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def strong_password(cls, v: str) -> str:
        return _check_password_strength(v)


class ResendVerificationRequest(_EmailField):
    pass


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post("/register", status_code=201)
async def register(body: RegisterRequest, request: Request, _rl: None = _auth_rl):
    tracer = get_tracer()
    with tracer.start_span("auth.register", service="auth") as span:
        user_id = uuid.uuid4()
        span.set_tag("user_id", str(user_id))
        pw_hash = await _hash_pw(body.password)
        ev_token = secrets.token_urlsafe(32)
        expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)

        async with get_pool().acquire() as conn:
            async with conn.transaction():
                # The UNIQUE constraint is case-sensitive; catch "Yassir@" vs "yassir@" too.
                if await conn.fetchval("SELECT 1 FROM users WHERE lower(email)=$1", body.email):
                    span.set_tag("error", "email_already_registered")
                    raise HTTPException(409, "Email already registered")
                try:
                    await conn.execute(
                        """INSERT INTO users (id, email, name, password_hash, email_verified,
                                              terms_accepted_at, terms_version)
                           VALUES ($1, $2, $3, $4, false, NOW(), $5)""",
                        user_id, body.email, body.name, pw_hash, TERMS_VERSION,
                    )
                except asyncpg.UniqueViolationError:
                    span.set_tag("error", "email_already_registered")
                    raise HTTPException(409, "Email already registered") from None

                await conn.execute(
                    """INSERT INTO email_verification_tokens (token, user_id, expires_at)
                       VALUES ($1, $2, $3)""",
                    ev_token, user_id, expires,
                )

        # The account is committed at this point. If SMTP fails, answering 500
        # would tell the user sign-up failed, and retrying gives "already
        # registered". Say what really happened so the UI can offer a resend.
        email_sent = True
        try:
            await send_verification_email(body.email, ev_token)
        except Exception:
            email_sent = False
            log.exception("verification email failed after register")
        await write_audit(body.email, "register", ip_address=_client_ip(request))

        if not email_sent:
            return {
                "message": "Account created, but we couldn't send the verification email. Use resend to try again.",
                "email_sent": False,
            }
        return {"message": "Account created. Check your email to verify your account.", "email_sent": True}


async def _finish_login(conn, user, *, remember: bool, ip: str, ua: str) -> dict:
    """Shared tail of the login flow — creates the session and builds the
    token response. Used by both the direct (no-MFA) and MFA-challenge paths
    so they return byte-identical response shapes."""
    refresh_token = await _create_session(conn, str(user["id"]), remember, ip, ua)
    access_token = make_access_token(str(user["id"]), user["email"])
    await write_audit(user["email"], "login", ip_address=ip, conn=conn)

    from app.core.auth import make_token as _make_sub_token
    sub_token = _make_sub_token(user["email"], trial=True, days_remaining=30)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "sub_token": sub_token,
        "user": _user_response(user),
    }


@router.post("/login")
async def login(body: LoginRequest, request: Request, _rl: None = _auth_rl):
    tracer = get_tracer()
    with tracer.start_span("auth.login", service="auth") as span:
        ua = request.headers.get("User-Agent", "")
        ip = _client_ip(request)
        if await check_login_locked_async(body.email):
            span.set_tag("error", "account_locked")
            _record_failed_login_event(body.email, ip, "account_locked")
            raise HTTPException(429, "Too many failed login attempts — try again in 15 minutes")
        # The bcrypt check runs with NO pooled connection held and off the
        # event loop: holding a connection for ~0.3 s of hashing per login
        # starved the pool, and hashing on the loop stalled every request.
        async with get_pool().acquire() as conn:
            user = await _get_user_by_email(conn, body.email)
        if not user or not user["password_hash"]:
            # Always run a dummy hash so response time is indistinguishable
            # from a wrong-password attempt — prevents account enumeration
            # via timing side-channel (bcrypt takes ~100 ms; skipping it
            # reveals whether the account exists).
            await _verify_pw(body.password, _TIMING_DUMMY_HASH)
            await record_login_failure_async(body.email)
            _record_failed_login_event(body.email, ip, "invalid_credentials")
            span.set_tag("error", "invalid_credentials")
            raise HTTPException(401, "Invalid email or password")
        if not await _verify_pw(body.password, user["password_hash"]):
            await record_login_failure_async(body.email)
            _record_failed_login_event(body.email, ip, "invalid_credentials")
            span.set_tag("error", "invalid_credentials")
            raise HTTPException(401, "Invalid email or password")
        if not user["email_verified"]:
            span.set_tag("error", "email_not_verified")
            raise HTTPException(403, "email_not_verified")
        await clear_login_failures_async(body.email)
        span.set_tag("user_id", str(user["id"]))

        async with get_pool().acquire() as conn:
            mfa = await conn.fetchrow(
                "SELECT enabled FROM mfa_secrets WHERE user_id=$1", user["id"]
            )
            if mfa and mfa["enabled"]:
                span.set_tag("mfa_required", True)
                challenge_token = secrets.token_urlsafe(32)
                await conn.execute(
                    "INSERT INTO mfa_challenges (token, user_id, expires_at) "
                    "VALUES ($1,$2,NOW() + INTERVAL '5 minutes')",
                    challenge_token, user["id"],
                )
                return {"mfa_required": True, "challenge_token": challenge_token}

            return await _finish_login(conn, user, remember=body.remember, ip=ip, ua=ua)


class LoginMfaRequest(BaseModel):
    challenge_token: str
    code: str
    remember: bool = False


@router.post("/login/mfa")
async def login_mfa(body: LoginMfaRequest, request: Request, _rl: None = _auth_rl):
    """Complete a login that was paused for MFA by POST /login."""
    import pyotp

    ua = request.headers.get("User-Agent", "")
    ip = _client_ip(request)
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            challenge = await conn.fetchrow(
                "SELECT * FROM mfa_challenges WHERE token=$1 FOR UPDATE",
                body.challenge_token,
            )
            if not challenge:
                raise HTTPException(401, "Invalid or already-used MFA challenge")
            if challenge["expires_at"] < datetime.datetime.now(datetime.timezone.utc):
                await conn.execute("DELETE FROM mfa_challenges WHERE token=$1", body.challenge_token)
                raise HTTPException(401, "MFA challenge expired — log in again")

            mfa = await conn.fetchrow(
                "SELECT secret, backup_codes FROM mfa_secrets WHERE user_id=$1 AND enabled=true",
                challenge["user_id"],
            )
            if not mfa:
                raise HTTPException(401, "MFA is not enabled for this account")

            code = body.code.strip().replace(" ", "")
            valid = pyotp.TOTP(mfa["secret"]).verify(code, valid_window=1)
            if not valid and code.upper() in (mfa["backup_codes"] or []):
                valid = True
                await conn.execute(
                    "UPDATE mfa_secrets SET backup_codes=array_remove(backup_codes,$2), updated_at=NOW() "
                    "WHERE user_id=$1",
                    challenge["user_id"], code.upper(),
                )
            if not valid:
                raise HTTPException(401, "Invalid authentication code")

            # One-time challenge — consume it now that it verified.
            await conn.execute("DELETE FROM mfa_challenges WHERE token=$1", body.challenge_token)
            user = await _get_user_by_id(conn, str(challenge["user_id"]))

        return await _finish_login(conn, user, remember=body.remember, ip=ip, ua=ua)


@router.post("/refresh")
async def refresh_token(body: RefreshRequest, _rl: None = _refresh_rl):
    # AUDIT FIX: two concurrent /refresh calls with the same refresh_token
    # (two tabs, a network-retry racing the original, ...) used to both
    # read the same row (no lock, no transaction) and both write their own
    # new_refresh — the second UPDATE silently overwrote the first's, so
    # the first caller's response handed back a refresh_token that was
    # already dead, while both callers otherwise looked like they'd
    # succeeded. `FOR UPDATE` inside a transaction serializes the two: the
    # second call blocks until the first's UPDATE commits, then re-checks
    # its own WHERE refresh_token=$1 against the now-rotated row — under
    # Postgres's standard READ COMMITTED re-check semantics this no longer
    # matches, so the second call correctly gets "Invalid refresh token"
    # instead of a token that was never actually valid.
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            session = await conn.fetchrow(
                """SELECT s.id, s.user_id, s.expires_at, u.email, u.name, u.email_verified, u.avatar_url, u.created_at
                   FROM user_sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.refresh_token=$1
                   FOR UPDATE OF s""",
                body.refresh_token,
            )
            if not session:
                raise HTTPException(401, "Invalid refresh token")

            expired = session["expires_at"] < datetime.datetime.now(datetime.timezone.utc)
            if expired:
                # CLEANUP FIX: raising HTTPException *inside* this
                # transaction would roll back this DELETE along with it —
                # asyncpg rolls back on any exception propagating out of
                # `async with conn.transaction():`, so the expired row
                # would silently survive forever instead of actually being
                # cleaned up, even though the client still correctly saw
                # "Session expired". Commit the delete by letting the
                # transaction block exit normally here, then raise *after*
                # it below, once we're no longer inside the transaction.
                await conn.execute("DELETE FROM user_sessions WHERE id=$1", session["id"])
            else:
                # Rotate refresh token
                new_refresh = make_refresh_token()
                await conn.execute(
                    "UPDATE user_sessions SET refresh_token=$1, last_used_at=NOW() WHERE id=$2",
                    new_refresh,
                    session["id"],
                )

        if expired:
            raise HTTPException(401, "Session expired")

    access_token = make_access_token(str(session["user_id"]), session["email"])

    # SUB_TOKEN_P0_DECISION.md Option A: sub_token now carries a short TTL
    # (TOKEN_TTL, app/core/config.py) instead of 30 days, so it must be
    # re-minted here alongside access_token on every refresh cycle — the
    # frontend's scheduleRefresh() already runs every ~13 min, well inside
    # the new TTL, so this keeps a legitimate session's sub_token alive
    # transparently while bounding how long a captured one stays valid.
    from app.core.auth import make_token as _make_sub_token
    sub_token = _make_sub_token(session["email"], trial=True, days_remaining=30)

    return {
        "access_token": access_token,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "sub_token": sub_token,
    }


@router.post("/logout")
async def logout(body: RefreshRequest):
    async with get_pool().acquire() as conn:
        await conn.execute(
            "DELETE FROM user_sessions WHERE refresh_token=$1", body.refresh_token
        )
    return {"message": "Logged out"}


@router.post("/logout-all")
async def logout_all(current: Annotated[dict, Depends(get_current_user)], request: Request):
    async with get_pool().acquire() as conn:
        await conn.execute(
            "DELETE FROM user_sessions WHERE user_id=$1", uuid.UUID(current["id"])
        )
    await revoke_user_tokens(current["id"])
    from app.core.auth import revoke_sub_tokens
    revoke_sub_tokens(current["email"])
    asyncio.create_task(write_audit(
        current["email"], "logout_all", ip_address=_client_ip(request),
    ))
    return {"message": "All sessions terminated"}


@router.get("/verify-email/{token}")
async def verify_email(token: str):
    async with get_pool().acquire() as conn:
        # Consume the token atomically: two clicks on the same link can't both
        # run, and the user update happens in the same transaction.
        expired = False
        async with conn.transaction():
            row = await conn.fetchrow(
                "DELETE FROM email_verification_tokens WHERE token=$1 "
                "RETURNING user_id, expires_at",
                token,
            )
            if not row:
                raise HTTPException(400, "Invalid or already-used verification link")
            if row["expires_at"] < datetime.datetime.now(datetime.timezone.utc):
                expired = True  # token stays deleted, as before
            else:
                await conn.execute(
                    "UPDATE users SET email_verified=true WHERE id=$1", row["user_id"]
                )
        if expired:
            raise HTTPException(400, "Verification link expired")

    return {"message": "Email verified successfully"}


@router.post("/resend-verification")
async def resend_verification(body: ResendVerificationRequest, _rl: None = _auth_rl):
    async with get_pool().acquire() as conn:
        user = await conn.fetchrow(
            "SELECT id, email_verified FROM users WHERE lower(email)=$1 "
            "ORDER BY email_verified DESC, created_at ASC LIMIT 1", body.email
        )
        if not user or user["email_verified"]:
            # Don't reveal whether email exists
            return {"message": "If your email is registered and unverified, a new link has been sent"}

        # Delete old tokens, create new one
        await conn.execute(
            "DELETE FROM email_verification_tokens WHERE user_id=$1", user["id"]
        )
        ev_token = secrets.token_urlsafe(32)
        await conn.execute(
            """INSERT INTO email_verification_tokens (token, user_id, expires_at)
               VALUES ($1, $2, $3)""",
            ev_token,
            user["id"],
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24),
        )

    await send_verification_email(body.email, ev_token)
    return {"message": "If your email is registered and unverified, a new link has been sent"}


@router.post("/forgot-password")
async def forgot_password(body: ForgotPasswordRequest, _rl: None = _auth_rl):
    async with get_pool().acquire() as conn:
        user = await conn.fetchrow(
            "SELECT id FROM users WHERE lower(email)=$1 "
            "ORDER BY email_verified DESC, created_at ASC LIMIT 1", body.email,
        )
        if not user:
            return {"message": "If that email is registered, a reset link has been sent"}

        # Delete old reset tokens
        await conn.execute(
            "DELETE FROM password_reset_tokens WHERE user_id=$1", user["id"]
        )
        reset_token = secrets.token_urlsafe(32)
        await conn.execute(
            """INSERT INTO password_reset_tokens (token, user_id, expires_at)
               VALUES ($1, $2, $3)""",
            _reset_token_digest(reset_token),
            user["id"],
            datetime.datetime.now(datetime.timezone.utc) + PASSWORD_RESET_TTL,
        )

    await send_password_reset_email(body.email, reset_token)
    return {"message": "If that email is registered, a reset link has been sent"}


@router.post("/reset-password")
async def reset_password(body: ResetPasswordRequest, _rl: None = _auth_rl):
    user_email: str | None = None
    user_id_str: str | None = None
    async with get_pool().acquire() as conn:
        # Consume the token atomically (DELETE ... RETURNING) so a reset link
        # works exactly once, even with two concurrent submits. Tokens are
        # stored as a digest, never in the clear.
        expired = False
        async with conn.transaction():
            row = await conn.fetchrow(
                """DELETE FROM password_reset_tokens prt
                   USING users u
                   WHERE prt.token=$1 AND u.id = prt.user_id
                   RETURNING prt.user_id, prt.expires_at, u.email""",
                _reset_token_digest(body.token),
            )
            if not row:
                raise HTTPException(400, "Invalid or expired reset link")
            if row["expires_at"] < datetime.datetime.now(datetime.timezone.utc):
                expired = True  # token stays deleted
            else:
                user_email = row["email"]
                user_id_str = str(row["user_id"])
                pw_hash = await _hash_pw(body.password)
                await conn.execute(
                    "UPDATE users SET password_hash=$1 WHERE id=$2", pw_hash, row["user_id"]
                )
                # Any other outstanding link for this account dies with the change.
                await conn.execute(
                    "DELETE FROM password_reset_tokens WHERE user_id=$1", row["user_id"]
                )
                # Invalidate all sessions on password reset
                await conn.execute(
                    "DELETE FROM user_sessions WHERE user_id=$1", row["user_id"]
                )
        if expired:
            raise HTTPException(400, "Reset link expired")

    if user_id_str:
        await revoke_user_tokens(user_id_str)
    if user_email:
        from app.core.auth import revoke_sub_tokens
        revoke_sub_tokens(user_email)
        asyncio.create_task(write_audit(user_email, "password.reset"))
    return {"message": "Password reset successfully. Please log in with your new password."}


@router.get("/me")
async def get_me(current: Annotated[dict, Depends(get_current_user)]):
    async with get_pool().acquire() as conn:
        user = await _get_user_by_id(conn, current["id"])
        if not user:
            raise HTTPException(404, "User not found")
        mfa = await conn.fetchrow(
            "SELECT enabled FROM mfa_secrets WHERE user_id=$1", uuid.UUID(current["id"]),
        )
    # Settings > Account & security needs these to pick the right forms:
    # OAuth-only accounts have no password to change or confirm with.
    return {
        **_user_response(user),
        "has_password": bool(user["password_hash"]),
        "mfa_enabled": bool(mfa and mfa["enabled"]),
    }


@router.get("/me/audit-log")
async def get_my_audit_log(
    current: Annotated[dict, Depends(get_current_user)],
    limit: int = 50,
    before: str | None = None,
):
    """Paginated read access to the caller's own security events
    (register/login/MFA enable-disable/account deletion) — the audit_logs
    table's write side (write_audit()) has existed since the multi-tenant
    phase; this is its first read API. Scoped to the caller's own email
    rather than a global admin view, since this codebase has no
    platform-admin role today. Org-scoped activity (settings/members/
    billing/marketplace changes) lives in the separate activity_logs
    table — see GET /api/orgs/{org_id}/activity — intentionally not
    duplicated here."""
    limit = max(1, min(limit, 200))
    async with get_pool().acquire() as conn:
        if before:
            rows = await conn.fetch(
                "SELECT id, action, resource, resource_id, details, ip_address, created_at "
                "FROM audit_logs WHERE actor_email=$1 AND created_at < "
                "(SELECT created_at FROM audit_logs WHERE id=$2 AND actor_email=$1) "
                "ORDER BY created_at DESC LIMIT $3",
                current["email"], before, limit,
            )
        else:
            rows = await conn.fetch(
                "SELECT id, action, resource, resource_id, details, ip_address, created_at "
                "FROM audit_logs WHERE actor_email=$1 "
                "ORDER BY created_at DESC LIMIT $2",
                current["email"], limit,
            )
    return {
        "entries": [
            {
                "id": str(r["id"]), "action": r["action"], "resource": r["resource"],
                "resource_id": r["resource_id"], "details": r["details"],
                "ip_address": r["ip_address"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ],
        "next_before": str(rows[-1]["id"]) if len(rows) == limit else None,
    }


@router.put("/me")
async def update_me(
    body: UpdateProfileRequest,
    current: Annotated[dict, Depends(get_current_user)],
):
    # Explicit column allowlist — never interpolate untrusted strings into SQL
    _ALLOWED = {"name", "avatar_url"}

    updates: dict[str, str] = {}
    if body.name is not None:
        updates["name"] = body.name.strip()
    if body.avatar_url is not None:
        updates["avatar_url"] = body.avatar_url

    if not updates:
        raise HTTPException(400, "No fields to update")

    # Verify every key is in the allowlist (guards against future misuse)
    if not updates.keys() <= _ALLOWED:
        raise HTTPException(400, "Invalid field")

    # Build parameterised SET clause using only known-safe column names
    parts = [f"{col}=${i + 2}" for i, col in enumerate(updates)]
    set_clause = ", ".join(parts)

    async with get_pool().acquire() as conn:
        user = await conn.fetchrow(
            f"UPDATE users SET {set_clause} WHERE id=$1"  # noqa: S608 — keys validated above
            " RETURNING id, email, name, email_verified, avatar_url, created_at",
            uuid.UUID(current["id"]),
            *updates.values(),
        )
        if not user:
            raise HTTPException(404, "User not found")
        return _user_response(user)


@router.put("/me/password")
async def change_password(
    body: ChangePasswordRequest,
    current: Annotated[dict, Depends(get_current_user)],
    request: Request,
    _rl: None = _reauth_rl,
):
    async with get_pool().acquire() as conn:
        user = await _get_user_by_id(conn, current["id"])
        if not user or not user["password_hash"]:
            raise HTTPException(400, "Cannot change password")
        if not await _verify_pw(body.current_password, user["password_hash"]):
            raise HTTPException(400, "Current password is incorrect")
        await conn.execute(
            "UPDATE users SET password_hash=$1 WHERE id=$2",
            await _hash_pw(body.new_password),
            uuid.UUID(current["id"]),
        )
        await conn.execute(
            "DELETE FROM user_sessions WHERE user_id=$1",
            uuid.UUID(current["id"]),
        )
        # A reset link mailed before the change must not still work after it.
        await conn.execute(
            "DELETE FROM password_reset_tokens WHERE user_id=$1",
            uuid.UUID(current["id"]),
        )
    await revoke_user_tokens(current["id"])
    from app.core.auth import revoke_sub_tokens
    revoke_sub_tokens(current["email"])
    asyncio.create_task(write_audit(
        current["email"], "password.changed", ip_address=_client_ip(request),
    ))
    return {"message": "Password changed successfully"}


# ── MFA / TOTP ──────────────────────────────────────────────────────────────

class MfaEnableRequest(BaseModel):
    code: str


class MfaDisableRequest(BaseModel):
    code: str
    password: str | None = None


class MfaBackupCodesRequest(BaseModel):
    code: str


async def _verify_current_totp(conn, user_id: str, code: str) -> None:
    """Require a valid code from the user's active authenticator. Proves
    possession of the second factor itself, not just of a session."""
    import pyotp

    row = await conn.fetchrow(
        "SELECT secret, enabled FROM mfa_secrets WHERE user_id=$1", uuid.UUID(user_id),
    )
    if not row or not row["enabled"]:
        raise HTTPException(400, "MFA is not enabled")
    if not pyotp.TOTP(row["secret"]).verify(code.strip(), valid_window=1):
        raise HTTPException(400, "Invalid authentication code")


def _generate_backup_codes(n: int = 10) -> list[str]:
    return [secrets.token_hex(4).upper() for _ in range(n)]


@router.post("/mfa/setup")
async def mfa_setup(current: Annotated[dict, Depends(get_current_user)]):
    """Generate (or regenerate) a TOTP secret. Not active until /mfa/enable
    verifies one code — a user can safely re-run this if they lose the QR."""
    import pyotp

    secret = pyotp.random_base32()
    uri = pyotp.TOTP(secret).provisioning_uri(name=current["email"], issuer_name="Flow")
    async with get_pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO mfa_secrets (user_id, secret, enabled, backup_codes)
               VALUES ($1,$2,false,'{}')
               ON CONFLICT (user_id) DO UPDATE
               SET secret=EXCLUDED.secret, enabled=false, updated_at=NOW()""",
            uuid.UUID(current["id"]), secret,
        )
    return {"secret": secret, "provisioning_uri": uri}


@router.post("/mfa/enable")
async def mfa_enable(
    body: MfaEnableRequest,
    current: Annotated[dict, Depends(get_current_user)],
    _rl: None = _reauth_rl,
):
    """Verify one TOTP code to activate MFA; returns one-time backup codes."""
    import pyotp

    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT secret FROM mfa_secrets WHERE user_id=$1", uuid.UUID(current["id"]),
        )
        if not row:
            raise HTTPException(400, "Call /mfa/setup first")
        if not pyotp.TOTP(row["secret"]).verify(body.code.strip(), valid_window=1):
            raise HTTPException(400, "Invalid authentication code")

        backup_codes = _generate_backup_codes()
        await conn.execute(
            "UPDATE mfa_secrets SET enabled=true, backup_codes=$2, updated_at=NOW() WHERE user_id=$1",
            uuid.UUID(current["id"]), backup_codes,
        )
    await write_audit(current["email"], "mfa.enabled")
    return {"enabled": True, "backup_codes": backup_codes}


@router.post("/mfa/disable")
async def mfa_disable(
    body: MfaDisableRequest,
    current: Annotated[dict, Depends(get_current_user)],
    _rl: None = _reauth_rl,
):
    """Requires a current authenticator code, plus the password for accounts
    that have one (OAuth-only accounts have none, and previously could never
    turn MFA off)."""
    async with get_pool().acquire() as conn:
        user = await _get_user_by_id(conn, current["id"])
        if not user:
            raise HTTPException(404, "User not found")
        if user["password_hash"] and (
            not body.password or not await _verify_pw(body.password, user["password_hash"])
        ):
            raise HTTPException(400, "Incorrect password")
        await _verify_current_totp(conn, current["id"], body.code)
        await conn.execute("DELETE FROM mfa_secrets WHERE user_id=$1", uuid.UUID(current["id"]))
    await write_audit(current["email"], "mfa.disabled")
    return {"enabled": False}


@router.post("/mfa/backup-codes")
async def mfa_regenerate_backup_codes(
    body: MfaBackupCodesRequest,
    current: Annotated[dict, Depends(get_current_user)],
    _rl: None = _reauth_rl,
):
    """Requires a current authenticator code: new backup codes are a way
    around MFA, so a session alone must not be enough to mint them."""
    async with get_pool().acquire() as conn:
        await _verify_current_totp(conn, current["id"], body.code)
        backup_codes = _generate_backup_codes()
        await conn.execute(
            "UPDATE mfa_secrets SET backup_codes=$2, updated_at=NOW() WHERE user_id=$1",
            uuid.UUID(current["id"]), backup_codes,
        )
    return {"backup_codes": backup_codes}


@router.get("/sessions")
async def list_sessions(current: Annotated[dict, Depends(get_current_user)]):
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT id, ip_address, user_agent, created_at, last_used_at, expires_at
               FROM user_sessions WHERE user_id=$1 ORDER BY last_used_at DESC NULLS LAST""",
            uuid.UUID(current["id"]),
        )
    return [
        {
            "id": str(r["id"]),
            "ip_address": r["ip_address"],
            "user_agent": r["user_agent"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
            "expires_at": r["expires_at"].isoformat() if r["expires_at"] else None,
        }
        for r in rows
    ]


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: str,
    current: Annotated[dict, Depends(get_current_user)],
):
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        raise HTTPException(404, "Session not found") from None
    async with get_pool().acquire() as conn:
        result = await conn.execute(
            "DELETE FROM user_sessions WHERE id=$1 AND user_id=$2",
            sid,
            uuid.UUID(current["id"]),
        )
    if result == "DELETE 0":
        raise HTTPException(404, "Session not found")
    return {"message": "Session revoked"}


class DeleteAccountRequest(BaseModel):
    email: EmailStr
    # Required for accounts that have a password. Accounts created through
    # Google, GitHub or Microsoft have none and confirm by typing their e-mail.
    password: str | None = None


@router.delete("/me")
async def delete_account(
    body: DeleteAccountRequest,
    current: Annotated[dict, Depends(get_current_user)],
    request: Request,
):
    """Permanently delete the account, the organizations only this user is in,
    and stop their Stripe subscriptions. Nothing is deleted if billing cannot
    be cancelled."""
    from app.services.account_lifecycle import (
        AccountDeletionBlocked,
        BillingCancellationFailed,
        apply_account_deletion,
        cancel_stripe_subscriptions,
        plan_account_deletion,
    )

    if body.email.strip().lower() != current["email"].strip().lower():
        raise HTTPException(400, "Email does not match")
    async with get_pool().acquire() as conn:
        user = await _get_user_by_id(conn, current["id"])
        if not user:
            raise HTTPException(400, "Invalid credentials")
        if user["password_hash"]:
            if not body.password or not await _verify_pw(body.password, user["password_hash"]):
                raise HTTPException(400, "Invalid credentials")
        try:
            plan = await plan_account_deletion(conn, current["id"], user["email"])
        except AccountDeletionBlocked as exc:
            raise HTTPException(
                409, {"message": str(exc), "organizations": exc.org_names}
            ) from None
        try:
            await cancel_stripe_subscriptions(plan.stripe_subscriptions)
        except BillingCancellationFailed as exc:
            raise HTTPException(
                502, f"{exc}. Your account was not deleted; please try again or contact support."
            ) from None
        await apply_account_deletion(conn, current["id"], user["email"], plan)

    await revoke_user_tokens(current["id"])
    from app.core.auth import revoke_sub_tokens
    revoke_sub_tokens(current["email"])
    await write_audit(current["email"], "account_deleted", ip_address=_client_ip(request))
    return {"message": "Account deleted"}


_export_rl = Depends(make_rate_limit_dep(
    "data_export", max_calls=5, window=3600,
    error_detail="Too many export requests — please try again later.",
))


@router.get("/me/export")
async def export_account_data(
    current: Annotated[dict, Depends(get_current_user)],
    request: Request,
    _rl: None = _export_rl,
):
    """Download a JSON copy of the personal data held for this account."""
    from app.services.account_lifecycle import export_user_data

    async with get_pool().acquire() as conn:
        try:
            payload = await export_user_data(conn, current["id"])
        except LookupError:
            raise HTTPException(404, "User not found") from None
    await write_audit(current["email"], "data_exported", ip_address=_client_ip(request))
    stamp = datetime.date.today().isoformat()
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="flow-data-export-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


# ── OAuth (Google + GitHub + Microsoft) ────────────────────────────────────────

import os as _os  # noqa: E402
import httpx as _httpx  # noqa: E402
from fastapi.responses import RedirectResponse  # noqa: E402

_GOOGLE_CLIENT_ID        = _os.getenv("GOOGLE_CLIENT_ID", "")
_GOOGLE_CLIENT_SECRET    = _os.getenv("GOOGLE_CLIENT_SECRET", "")
_GITHUB_CLIENT_ID        = _os.getenv("GITHUB_CLIENT_ID", "")
_GITHUB_CLIENT_SECRET    = _os.getenv("GITHUB_CLIENT_SECRET", "")
_MICROSOFT_CLIENT_ID     = _os.getenv("MICROSOFT_CLIENT_ID", "")
_MICROSOFT_CLIENT_SECRET = _os.getenv("MICROSOFT_CLIENT_SECRET", "")
_APP_URL_BASE            = _os.getenv("APP_URL", "http://localhost:8000")
# Where post-OAuth redirects land in the browser. In a split Vercel+Render
# deployment APP_URL is the backend base and FRONTEND_URL is the Vercel origin.
# For single-host setups both default to the same value.
_FRONTEND_BASE           = _os.getenv("FRONTEND_URL", _APP_URL_BASE)


@router.get("/oauth-config")
async def oauth_public_config(response: Response) -> dict:
    """Start OAuth on the same origin used for its callback and bind cookie."""
    from urllib.parse import urlsplit
    base = _APP_URL_BASE.rstrip("/")
    url = urlsplit(base)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (url.scheme != "https" and not (local and url.scheme == "http")) or not url.netloc or url.username or url.password or url.path or url.query or url.fragment:
        raise HTTPException(503, "OAuth origin is not configured correctly")
    response.headers["Cache-Control"] = "no-store"
    return {"origin": base}


def _oauth_not_configured(provider: str):
    raise HTTPException(503, f"{provider} OAuth is not configured on this server. "
                             f"Set {provider.upper()}_CLIENT_ID and {provider.upper()}_CLIENT_SECRET.")


def _oauth_provider_unreachable(provider: str, exc: Exception) -> HTTPException:
    """The token-exchange/userinfo calls only ever branched on HTTP status
    codes — a connection error or timeout reaching the provider (network
    blip, provider outage) propagated as an unhandled 500 instead of a
    clean OAuth-failure response. Callers catch httpx.RequestError around
    those calls and raise this. Logged here (not just returned as a bare
    HTTPException) because FastAPI's built-in HTTPException handling never
    reaches app.factory's catch-all Exception handler — without this the
    only server-side trace of "Google OAuth is down" is an undifferentiated
    generic access-log line."""
    log.warning("oauth callback: %s unreachable: %s", provider, exc)
    return HTTPException(502, f"{provider} is unreachable right now — please try signing in again.")


# ── OAuth callback failures → back to the SPA (browser navigations only) ─────
# A callback is a top-level browser navigation, so a bare HTTPException used to
# strand the user on a raw JSON page on the API domain. For browser requests
# (Accept: text/html) we now redirect to the SPA with a FIXED error code — never
# provider text — so AuthPage can explain what happened and offer a retry.
# Non-browser callers (tests, curl) still get the original status + detail, so
# the CSRF/state guarantees asserted by the security tests are unchanged.
import functools as _functools  # noqa: E402

_OAUTH_ERROR_CODES = {400: "rejected", 403: "forbidden", 409: "conflict", 502: "provider_unreachable", 503: "unavailable"}


class _OAuthCancelled(HTTPException):
    def __init__(self) -> None:
        super().__init__(403, "Sign-in was cancelled.")


def _oauth_error_code(exc: HTTPException) -> str:
    if isinstance(exc, _OAuthCancelled):
        return "cancelled"
    return _OAUTH_ERROR_CODES.get(exc.status_code, "failed")


def _redirect_oauth_errors_to_spa(func):
    @_functools.wraps(func)
    async def wrapper(*args, **kwargs):
        request: Request | None = kwargs.get("request")
        wants_html = bool(request and "text/html" in request.headers.get("accept", ""))
        try:
            return await func(*args, **kwargs)
        except HTTPException as exc:
            if not wants_html:
                raise
            log.info("oauth callback failed status=%s — redirecting to SPA", exc.status_code)
            return RedirectResponse(f"{_FRONTEND_BASE}/oauth-callback?error={_oauth_error_code(exc)}")
    return wrapper


def _require_oauth_code(code: str | None, error: str | None) -> str:
    """The provider redirects with ?error=access_denied (user pressed Cancel)
    and no code. `code` used to be a required query param, so that case was a
    FastAPI 422 JSON page."""
    if not code:
        if error == "access_denied":
            raise _OAuthCancelled()
        raise HTTPException(400, "The sign-in provider did not return an authorization code.")
    return code


_OAUTH_STATE_TTL = 600  # 10 min — long enough for a real login, short enough to bound replay
_OAUTH_BIND_COOKIE = "oauth_bind"


def _new_oauth_state() -> str:
    return secrets.token_urlsafe(32)


def _set_bind_cookie(response: RedirectResponse, nonce: str) -> None:
    # Browser-binding nonce (RFC 6749 §10.12): the nonce is stored server-side
    # linked to the state token, and also planted in the browser via this cookie.
    # On callback, both must match. An attacker who forged a callback using their
    # own state cannot succeed against a victim browser that has no matching cookie.
    response.set_cookie(
        _OAUTH_BIND_COOKIE,
        nonce,
        max_age=_OAUTH_STATE_TTL,
        httponly=True,
        samesite="lax",
        secure=_APP_URL_BASE.startswith("https://"),
        path="/api/auth",
    )


async def _stash_oauth_state(state: str, bind_nonce: str) -> None:
    """Store the CSRF state + browser-binding nonce server-side (single-use)."""
    from app.core.oauth_store import get_oauth_store as get_redis
    try:
        redis = await get_redis()
        await redis.set(f"oauth_state:{state}", bind_nonce, ttl=_OAUTH_STATE_TTL)
    except Exception as exc:
        log.error("oauth state stash failed: %s", exc)
        raise HTTPException(503, "OAuth sign-in temporarily unavailable — please retry.") from None


async def _verify_and_consume_oauth_state(
    state: str | None, request: Request, *, ip: str
) -> None:
    """Verify state + browser-binding nonce atomically (single-use).

    Raises HTTP 400 on missing/unknown/expired state or nonce mismatch (CSRF guard).
    Raises HTTP 503 if the cache is unavailable (fail-safe).
    """
    if not state:
        log.warning("oauth callback: missing state ip=%s", ip)
        raise HTTPException(400, "Invalid or expired OAuth state (possible CSRF) — please retry sign-in.")
    bind_cookie = request.cookies.get(_OAUTH_BIND_COOKIE)
    # Fast-reject before any I/O: a request with no cookie cannot possibly match.
    if not bind_cookie:
        log.warning("oauth callback: missing bind cookie ip=%s", ip)
        raise HTTPException(400, "Invalid or expired OAuth state (possible CSRF) — please retry sign-in.")
    from app.core.oauth_store import get_oauth_store as get_redis
    try:
        redis = await get_redis()
        # Atomic: state is consumed ONLY when bind_cookie matches the stored nonce.
        # A wrong cookie leaves the state intact for the legitimate browser.
        result = await redis.get_and_delete_if_matches(f"oauth_state:{state}", bind_cookie)
    except Exception as exc:
        log.error("oauth state verify failed: %s", exc)
        raise HTTPException(503, "OAuth sign-in temporarily unavailable — please retry.") from None
    if result is None:
        log.warning("oauth callback: state unknown/expired/replayed ip=%s", ip)
        raise HTTPException(400, "Invalid or expired OAuth state (possible CSRF) — please retry sign-in.")
    if result is False:
        log.warning("oauth callback: bind nonce mismatch (possible CSRF) ip=%s", ip)
        raise HTTPException(400, "Invalid or expired OAuth state (possible CSRF) — please retry sign-in.")


_OAUTH_EXCHANGE_TTL = 60  # seconds — just long enough for the immediate frontend redirect + fetch


async def _stash_oauth_session_for_exchange(session: dict) -> str:
    """Put the real tokens in a short-lived, single-use server-side slot
    instead of the redirect URL — putting them in the URL (the previous
    behavior) leaks them via browser history, the Referer header on any
    subsequent same-tab navigation, and any access log that captures full
    request URLs. The frontend gets back only an opaque code, redeemed once
    via POST /api/auth/oauth-exchange (see below)."""
    from app.core.oauth_store import get_oauth_store as get_redis
    code  = secrets.token_urlsafe(32)
    redis = await get_redis()
    await redis.set_json(f"oauth_exchange:{code}", session, ttl=_OAUTH_EXCHANGE_TTL)
    return code


class OAuthExchangeRequest(BaseModel):
    code: str


@router.post("/oauth-exchange")
async def oauth_exchange(body: OAuthExchangeRequest):
    """Redeem the one-time code an OAuth callback redirect handed the
    frontend for the real session tokens (see _stash_oauth_session_for_exchange).
    Single-use: the entry is deleted on read, so a captured/replayed code
    (e.g. from a shared link or proxy log) is worthless after the first
    legitimate redemption, and the whole thing expires in 60s regardless."""
    from app.core.oauth_store import get_oauth_store as get_redis
    redis  = await get_redis()
    key    = f"oauth_exchange:{body.code}"
    # get_json_and_delete is atomic (GETDEL on real Redis, dict.pop on local
    # cache) so two concurrent requests with the same code cannot both receive
    # the bundle — the first wins, the second gets None.
    bundle = await redis.get_json_and_delete(key)
    if bundle is None:
        raise HTTPException(400, "Invalid or expired OAuth exchange code")
    return bundle


async def _upsert_oauth_user(
    conn, email: str, name: str, avatar_url: str, provider: str,
    *, provider_email_verified: bool = True,
):
    """Create or update a user from OAuth; return the user row.

    Security invariants enforced here:
    - provider_email_verified=False → 400 (provider didn't verify the email)
    - existing account with password_hash IS NOT NULL → 409 (account conflict;
      user must sign in with password and link from Account Settings)
    - existing OAuth-only account (password_hash IS NULL) → safe re-login
    """
    if not provider_email_verified:
        raise HTTPException(
            400,
            f"{provider.capitalize()} did not verify this email address. "
            "Sign in with your Flow password and link this provider from Account Settings.",
        )
    # Emails are compared case-insensitively: users.email is case-sensitive
    # TEXT, so a provider returning "Admin@Corp.com" used to create a second
    # account beside "admin@corp.com" — and ADMIN_EMAILS checks lowercase.
    email = normalize_email(email)
    existing = await conn.fetchrow(
        "SELECT * FROM users WHERE lower(email)=$1 "
        "ORDER BY email_verified DESC, created_at ASC LIMIT 1",
        email,
    )
    if existing:
        if existing["password_hash"] is not None:
            raise HTTPException(
                409,
                f"An account with this email already exists and uses a password. "
                f"Sign in with your password and link "
                f"{provider.capitalize()} from Account Settings.",
            )
        await conn.execute(
            "UPDATE users SET name=COALESCE($2, name), avatar_url=COALESCE($3, avatar_url), "
            "email_verified=true WHERE id=$1",
            existing["id"], name or None, avatar_url or None,
        )
        return existing
    new_id = uuid.uuid4()
    await conn.execute(
        """INSERT INTO users (id, email, name, avatar_url, email_verified, password_hash, created_at,
                              terms_accepted_at, terms_version)
           VALUES ($1,$2,$3,$4,true,NULL,NOW(),NOW(),$5)""",
        new_id, email, name or email.split("@")[0], avatar_url or None, TERMS_VERSION,
    )
    return await conn.fetchrow("SELECT * FROM users WHERE id=$1", new_id)


async def _oauth_session_or_mfa_challenge(conn, user, ip: str, ua: str) -> dict:
    """Check whether the OAuth user has MFA enabled.
    If yes, create a short-lived challenge and return
    {mfa_required: True, challenge_token: ...} — the same shape that the
    password-login path returns — so the frontend shows the TOTP screen
    and then calls POST /api/auth/login/mfa to finish the session.
    If no MFA, fall straight through to a complete session."""
    mfa = await conn.fetchrow(
        "SELECT enabled FROM mfa_secrets WHERE user_id=$1", user["id"]
    )
    if mfa and mfa["enabled"]:
        challenge_token = secrets.token_urlsafe(32)
        await conn.execute(
            "INSERT INTO mfa_challenges (token, user_id, expires_at) "
            "VALUES ($1,$2,NOW() + INTERVAL '5 minutes')",
            challenge_token, user["id"],
        )
        return {"mfa_required": True, "challenge_token": challenge_token}
    return await _make_oauth_session(conn, user, ip, ua)


async def _make_oauth_session(conn, user, ip: str, ua: str) -> dict:
    """Build an OAuth login session AND persist its refresh token to
    user_sessions — the same table/shape _create_session() uses for
    password login, so /api/auth/refresh, /sessions, and logout-all work
    identically regardless of how the user signed in."""
    from app.core.auth import make_token as _make_sub_token
    access  = make_access_token(str(user["id"]), user["email"])
    refresh = make_refresh_token()
    sub_tok = _make_sub_token(user["email"], trial=True, days_remaining=30)
    await conn.execute(
        """INSERT INTO user_sessions (id, user_id, refresh_token, ip_address, user_agent, expires_at)
           VALUES ($1, $2, $3, $4, $5, NOW() + INTERVAL '30 days')""",
        uuid.uuid4(), user["id"], refresh, ip, ua,
    )
    return {"access_token": access, "refresh_token": refresh, "sub_token": sub_tok}


@router.get("/google")
async def google_oauth_start():
    if not _GOOGLE_CLIENT_ID:
        _oauth_not_configured("Google")
    state = _new_oauth_state()
    bind_nonce = secrets.token_urlsafe(32)
    await _stash_oauth_state(state, bind_nonce)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/google/callback"
    params = (
        f"client_id={_GOOGLE_CLIENT_ID}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&scope=openid%20email%20profile"
        f"&access_type=offline"
        f"&state={state}"
    )
    resp = RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")
    _set_bind_cookie(resp, bind_nonce)
    return resp


@router.get("/google/callback")
@_redirect_oauth_errors_to_spa
async def google_oauth_callback(request: Request, code: str | None = None, state: str | None = None,
                                      error: str | None = None):
    if not _GOOGLE_CLIENT_ID:
        _oauth_not_configured("Google")
    await _verify_and_consume_oauth_state(state, request, ip=_client_ip(request))
    code = _require_oauth_code(code, error)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/google/callback"
    try:
        async with _httpx.AsyncClient() as client:
            token_res = await client.post("https://oauth2.googleapis.com/token", data={
                "code": code, "client_id": _GOOGLE_CLIENT_ID,
                "client_secret": _GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri, "grant_type": "authorization_code",
            })
            if token_res.status_code != 200:
                # DIAGNOSTIC FIX: previously discarded Google's actual response
                # entirely — every token-exchange failure looked identical in
                # the server log regardless of cause (redirect_uri_mismatch,
                # invalid_client, invalid_grant, ...), making this endpoint's
                # own failures undiagnosable from the logs. Google's OAuth
                # error response (RFC 6749 §5.2) is {"error": ...,
                # "error_description": ...} — only those two keys are ever
                # logged, never the raw response body (not logged at all, not
                # even truncated, if it isn't valid JSON). Neither key can
                # contain this app's client_secret, the authorization `code`,
                # or any token — Google's error body never echoes request
                # credentials back. The client-facing exception is unchanged.
                try:
                    error_body = token_res.json()
                    log.warning(
                        "Google OAuth token exchange failed: status=%s error=%s error_description=%s",
                        token_res.status_code,
                        error_body.get("error"),
                        error_body.get("error_description"),
                    )
                except Exception:
                    log.warning(
                        "Google OAuth token exchange failed: status=%s (response body was not valid JSON)",
                        token_res.status_code,
                    )
                raise HTTPException(400, "Google OAuth token exchange failed")
            tokens = token_res.json()
            info_res = await client.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            if info_res.status_code != 200:
                raise HTTPException(400, "Failed to fetch Google user info")
            info = info_res.json()
    except _httpx.RequestError as exc:
        raise _oauth_provider_unreachable("Google", exc) from exc

    email = info.get("email")
    if not email:
        raise HTTPException(400, "Google did not return an email address")
    if not info.get("verified_email"):
        raise HTTPException(
            400,
            "Google has not verified this email address. "
            "Sign in with your Flow password and link Google from Account Settings.",
        )

    async with get_pool().acquire() as conn:
        user = await _upsert_oauth_user(conn, email, info.get("name", ""), info.get("picture", ""), "google")
        session = await _oauth_session_or_mfa_challenge(conn, user, _client_ip(request), request.headers.get("User-Agent", ""))

    # Redirect to frontend with a one-time exchange code (picked up by
    # AuthPage, redeemed via POST /api/auth/oauth-exchange) — not the
    # tokens themselves, see _stash_oauth_session_for_exchange.
    exchange_code = await _stash_oauth_session_for_exchange(session)
    return RedirectResponse(f"{_FRONTEND_BASE}/oauth-callback?code={exchange_code}")


@router.get("/microsoft")
async def microsoft_oauth_start():
    if not _MICROSOFT_CLIENT_ID:
        _oauth_not_configured("Microsoft")
    state = _new_oauth_state()
    bind_nonce = secrets.token_urlsafe(32)
    await _stash_oauth_state(state, bind_nonce)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/microsoft/callback"
    params = (
        f"client_id={_MICROSOFT_CLIENT_ID}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&response_mode=query"
        f"&scope=openid%20email%20profile"
        f"&state={state}"
    )
    resp = RedirectResponse(f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?{params}")
    _set_bind_cookie(resp, bind_nonce)
    return resp


@router.get("/microsoft/callback")
@_redirect_oauth_errors_to_spa
async def microsoft_oauth_callback(request: Request, code: str | None = None, state: str | None = None,
                                         error: str | None = None):
    if not _MICROSOFT_CLIENT_ID:
        _oauth_not_configured("Microsoft")
    await _verify_and_consume_oauth_state(state, request, ip=_client_ip(request))
    code = _require_oauth_code(code, error)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/microsoft/callback"
    try:
        async with _httpx.AsyncClient() as client:
            token_res = await client.post(
                "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                data={
                    "code": code, "client_id": _MICROSOFT_CLIENT_ID,
                    "client_secret": _MICROSOFT_CLIENT_SECRET,
                    "redirect_uri": redirect_uri, "grant_type": "authorization_code",
                    "scope": "openid email profile",
                },
            )
            if token_res.status_code != 200:
                # DIAGNOSTIC FIX: same gap Google's callback had (see its
                # comment above for the full rationale) — log Microsoft's
                # actual error/error_description server-side only; the
                # client-facing response stays generic.
                try:
                    error_body = token_res.json()
                    log.warning(
                        "Microsoft OAuth token exchange failed: status=%s error=%s error_description=%s",
                        token_res.status_code,
                        error_body.get("error"),
                        error_body.get("error_description"),
                    )
                except Exception:
                    log.warning(
                        "Microsoft OAuth token exchange failed: status=%s (response body was not valid JSON)",
                        token_res.status_code,
                    )
                raise HTTPException(400, "Microsoft OAuth token exchange failed")
            tokens = token_res.json()
            info_res = await client.get(
                "https://graph.microsoft.com/v1.0/me",
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            if info_res.status_code != 200:
                raise HTTPException(400, "Failed to fetch Microsoft user info")
            info = info_res.json()
    except _httpx.RequestError as exc:
        raise _oauth_provider_unreachable("Microsoft", exc) from exc

    # Graph `mail` is a directory attribute any tenant admin can set to an
    # arbitrary address (including someone else's), so it is not proof of
    # ownership. userPrincipalName must be on a domain the tenant has
    # verified (or is the Microsoft-verified address of a personal account),
    # so only it is used for sign-in and linking. Guest UPNs (#EXT#) embed a
    # foreign address and are refused.
    email = (info.get("userPrincipalName") or "").strip()
    if not email or "@" not in email or "#EXT#" in email.upper():
        raise HTTPException(
            400,
            "Microsoft did not return a verified sign-in address for this account. "
            "Sign in with email and password instead.",
        )

    async with get_pool().acquire() as conn:
        user = await _upsert_oauth_user(conn, email, info.get("displayName", ""), "", "microsoft",
                                         provider_email_verified=True)
        session = await _oauth_session_or_mfa_challenge(conn, user, _client_ip(request), request.headers.get("User-Agent", ""))

    exchange_code = await _stash_oauth_session_for_exchange(session)
    return RedirectResponse(f"{_FRONTEND_BASE}/oauth-callback?code={exchange_code}")


@router.get("/github")
async def github_oauth_start():
    if not _GITHUB_CLIENT_ID:
        _oauth_not_configured("GitHub")
    state = _new_oauth_state()
    bind_nonce = secrets.token_urlsafe(32)
    await _stash_oauth_state(state, bind_nonce)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/github/callback"
    params = (
        f"client_id={_GITHUB_CLIENT_ID}"
        f"&redirect_uri={redirect_uri}"
        f"&scope=user:email"
        f"&state={state}"
    )
    resp = RedirectResponse(f"https://github.com/login/oauth/authorize?{params}")
    _set_bind_cookie(resp, bind_nonce)
    return resp


@router.get("/github/callback")
@_redirect_oauth_errors_to_spa
async def github_oauth_callback(request: Request, code: str | None = None, state: str | None = None,
                                      error: str | None = None):
    if not _GITHUB_CLIENT_ID:
        _oauth_not_configured("GitHub")
    await _verify_and_consume_oauth_state(state, request, ip=_client_ip(request))
    code = _require_oauth_code(code, error)
    redirect_uri = f"{_APP_URL_BASE}/api/auth/github/callback"
    try:
        async with _httpx.AsyncClient() as client:
            token_res = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={"client_id": _GITHUB_CLIENT_ID, "client_secret": _GITHUB_CLIENT_SECRET,
                      "code": code, "redirect_uri": redirect_uri},
            )
            if token_res.status_code != 200:
                # DIAGNOSTIC FIX: same gap Google's callback had (see its
                # comment above for the full rationale) — log GitHub's
                # actual error/error_description server-side only; the
                # client-facing response stays generic.
                try:
                    error_body = token_res.json()
                    log.warning(
                        "GitHub OAuth token exchange failed: status=%s error=%s error_description=%s",
                        token_res.status_code,
                        error_body.get("error"),
                        error_body.get("error_description"),
                    )
                except Exception:
                    log.warning(
                        "GitHub OAuth token exchange failed: status=%s (response body was not valid JSON)",
                        token_res.status_code,
                    )
                raise HTTPException(400, "GitHub OAuth token exchange failed")
            token_body = token_res.json()
            gh_access = token_body.get("access_token")
            if not gh_access:
                # GitHub is a notable exception to "non-200 = error": a bad
                # verification code / expired code / bad client credentials
                # still comes back as HTTP 200 with {"error": ...,
                # "error_description": ...} in the body instead of an
                # error status. Same diagnostic gap and same fix.
                log.warning(
                    "GitHub OAuth token exchange returned no access_token: error=%s error_description=%s",
                    token_body.get("error"), token_body.get("error_description"),
                )
                raise HTTPException(400, "GitHub did not return an access token")

            user_res = await client.get("https://api.github.com/user",
                                        headers={"Authorization": f"Bearer {gh_access}"})
            emails_res = await client.get("https://api.github.com/user/emails",
                                          headers={"Authorization": f"Bearer {gh_access}"})
            if user_res.status_code != 200:
                raise HTTPException(400, "Failed to fetch GitHub user info")
            gh_user = user_res.json()
            emails = emails_res.json() if emails_res.status_code == 200 else []
    except _httpx.RequestError as exc:
        raise _oauth_provider_unreachable("GitHub", exc) from exc

    # Use ONLY the primary verified email from /user/emails.
    # Falling back to the public profile email (gh_user["email"]) or any
    # unverified address was the security gap: GitHub lets users set a
    # public profile email without verifying it, so accepting it could
    # allow an attacker to claim an arbitrary email address.
    email = next(
        (e["email"] for e in emails if e.get("primary") and e.get("verified")),
        None,
    )
    if not email:
        raise HTTPException(
            400,
            "GitHub account has no verified primary email address. "
            "Add and verify a primary email in your GitHub account settings, then try again.",
        )

    async with get_pool().acquire() as conn:
        avatar = gh_user.get("avatar_url", "")
        user = await _upsert_oauth_user(conn, email, gh_user.get("name") or gh_user.get("login", ""), avatar, "github")
        session = await _oauth_session_or_mfa_challenge(conn, user, _client_ip(request), request.headers.get("User-Agent", ""))

    exchange_code = await _stash_oauth_session_for_exchange(session)
    return RedirectResponse(f"{_FRONTEND_BASE}/oauth-callback?code={exchange_code}")
