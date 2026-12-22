"""
Subscription-token authentication.

Tokens are HMAC-SHA256–signed, base64url-encoded JSON blobs — no external
JWT library needed.  They carry the subscriber's email, expiry, and trial
status so the backend can derive per-user identity without a DB lookup on
every request.
"""
import base64
import hashlib
import hmac
import json
import time as _time
import uuid

from fastapi import HTTPException, Request

from app.core.config import SESSION_SECRET, TOKEN_TTL


def derive_fernet_key(namespace: str = "") -> bytes:
    """Deterministically derive a 32-byte urlsafe-base64 Fernet key from
    SESSION_SECRET — no separate key-management step needed. `namespace`
    keeps different subsystems' derived keys distinct (e.g. plugin secrets
    vs. integration credentials) without a second secret to manage.

    Shared by app/plugins/secrets.py and app/integrations/credential_store.py
    — both encrypt at rest with Fernet keyed this way; each still keeps its
    own @lru_cache(maxsize=1)-wrapped Fernet() instance, this just factors
    out the derivation math they'd otherwise duplicate."""
    material = f"{SESSION_SECRET}:{namespace}" if namespace else SESSION_SECRET
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


# Per-email revocation time for subscription tokens. Sub tokens are
# stateless HMAC tokens; without this, a token minted before a password
# change, reset or "sign out everywhere" kept working until it expired
# (up to TOKEN_TTL). Mirrors jwt_utils' in-process access-token revocation.
_sub_revoked_before: dict[str, float] = {}


def revoke_sub_tokens(email: str) -> None:
    """Invalidate every subscription token issued to *email* so far."""
    if email:
        _sub_revoked_before[email.strip().lower()] = _time.time()


def make_token(email: str, trial: bool, days_remaining: int) -> str:
    now = _time.time()
    payload = {
        "e":     email,
        "iat":   now,
        "exp":   int(now) + TOKEN_TTL,
        "trial": trial,
        "dr":    days_remaining,
    }
    data = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig  = hmac.new(SESSION_SECRET.encode(), data.encode(), hashlib.sha256).hexdigest()
    return f"{data}.{sig}"


def verify_token(token: str) -> dict | None:
    try:
        data, sig = token.rsplit(".", 1)
        expected  = hmac.new(SESSION_SECRET.encode(), data.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded  = data + "=" * (4 - len(data) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if payload["exp"] < int(_time.time()):
            return None
        revoked = _sub_revoked_before.get(str(payload.get("e", "")).strip().lower())
        if revoked is not None:
            # Tokens minted before iat existed are dated from their expiry.
            issued = float(payload.get("iat", payload["exp"] - TOKEN_TTL))
            if issued <= revoked:
                return None
        return payload
    except Exception:
        return None


def extract_auth_credentials(request: Request) -> tuple[str, str]:
    """(sub_token, bearer) from a request — the dual-auth extraction shared
    by owner_email() below and factory.py's api_auth_middleware. sub_token
    comes from X-Sub-Token; bearer is the Authorization header with any
    "Bearer " prefix stripped.

    AUDIT FIX: this previously also accepted sub_token from a `sub_token`
    cookie as a fallback. Nothing in this codebase ever sets that cookie
    (the token is only ever handed to clients in a JSON response body and
    stored/sent via X-Sub-Token) — it was a dead, unreachable path via any
    of this app's own flows, but one that stayed trusted for auth. Left in
    place, it would become a real risk the day this domain ever shares a
    parent domain with a less-trusted subdomain (a subdomain can plant a
    cookie for the shared parent domain — "cookie tossing" — and this
    function would have accepted it as a valid credential). Removed
    outright rather than disabled, since keeping a second, unused
    credential-acceptance path around is itself the risk being closed."""
    sub_token = request.headers.get("X-Sub-Token", "")
    bearer = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return sub_token, bearer


def owner_email(request: Request) -> str:
    """The per-user identity used to scope owned records (tasks, etc.).

    Tries subscription token first; falls back to JWT so that users who
    authenticated via the new JWT auth system are identified correctly.

    Raises 401 if neither credential resolves to an identity — every
    caller of this function sits behind factory.py's api_auth_middleware,
    which already rejects unauthenticated /api/* requests before routing
    even runs, so reaching this point with no identity means the two
    layers disagree about what's valid and the safe behavior is to reject,
    not to silently scope the request to a shared "demo@local" identity
    (which would let unrelated callers see/mutate each other's data)."""
    sub_token, bearer = extract_auth_credentials(request)
    payload = verify_token(sub_token) if sub_token else None
    if not payload and bearer:
        # A subscription token is also accepted via Authorization: Bearer,
        # not just X-Sub-Token/cookie.
        payload = verify_token(bearer)
    if payload:
        return payload["e"]

    # Fall back to JWT
    if bearer:
        try:
            from app.core.jwt_utils import decode_access_token
            claims = decode_access_token(bearer)
            email = claims.get("email")
            if email:
                return email
        except Exception:
            pass
    raise HTTPException(401, "Authentication required")


async def owner_user_id(conn, request: Request) -> uuid.UUID:
    """Resolve the authenticated subscriber's users.id row via their token
    email. Shared by every endpoint that must scope a query to "my data
    only" (projects, stats, usage) — a single source of truth so scoping
    can't silently drift per-router."""
    email = owner_email(request)
    uid = await conn.fetchval("SELECT id FROM users WHERE email=$1", email)
    if not uid:
        raise HTTPException(401, "No account found for this subscription — please register.")
    return uid


async def is_platform_admin(request: Request) -> bool:
    """Non-raising variant of require_platform_admin, for endpoints that
    widen their view (e.g. cross-tenant data) only for platform admins."""
    try:
        await require_platform_admin(request)
    except HTTPException:
        return False
    return True


async def require_platform_admin(request: Request) -> str:
    """FastAPI dependency for platform-wide operator endpoints (stopping
    background services, kernel execute/rollback, global alert rules, codegen
    approvals). These act on the whole deployment, not on the caller's own
    data, so a valid session alone is not enough: the caller must be listed
    in ADMIN_EMAILS, or present an API key carrying the "admin" scope (which
    can itself only be minted by an ADMIN_EMAILS user). Fails closed: with
    ADMIN_EMAILS unset nobody passes via a session."""
    from app.core.api_keys import extract_raw_api_key, has_api_key_header, validate_api_key
    from app.core.config import ADMIN_EMAILS

    if has_api_key_header(request):
        rec = getattr(request.state, "api_key", None) or await validate_api_key(
            extract_raw_api_key(request),
        )
        if "admin" not in rec.scopes:
            raise HTTPException(403, "Platform admin access required")
        return f"api_key:{rec.key_id}"

    email = owner_email(request)
    if email.strip().lower() not in ADMIN_EMAILS:
        raise HTTPException(403, "Platform admin access required")
    return email
