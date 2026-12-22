"""
OAuth connect flow for integration providers (Google today; Microsoft next).

Same three-step shape as the social account flow (app/routers/social_publisher.py):

1. POST /api/orgs/{org_id}/integrations/{provider_id}/oauth/start
   Signed-in, integrations:manage. Stores the pending connection server-side
   (org, user, scopes, browser-binding nonce) and returns an authorize URL
   on the API origin plus a one-minute ticket.
2. POST /api/integrations/oauth/{provider_id}/authorize
   Public, but only from the Flow frontend origin, as a top-level form post
   carrying the ticket. Sets the binding cookie on the API origin and
   redirects to the provider's consent screen.
3. GET /api/integrations/oauth/{provider_id}/callback
   Public. Needs the state Google echoes back AND the matching binding
   cookie, so a callback started by someone else can't attach their account
   to this browser's organization. Exchanges the code and saves the
   encrypted tokens through IntegrationService.connect, then sends the
   browser back to the Integrations page.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
from urllib.parse import urlencode
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.core.config import FRONTEND_URL
from app.integrations import get_integration_registry, get_integration_service
from app.integrations.oauth import build_authorize_url, exchange_code_for_token
from app.integrations.service import IntegrationError
from app.integrations.social.oauth_handoff import frontend_origin
from app.tenancy.context import OrgContext, require_permission

log = logging.getLogger(__name__)

BIND_COOKIE = "integration_oauth_bind"
COOKIE_PATH = "/api/integrations/oauth"
STATE_TTL = 600
TICKET_TTL = 60
_TICKET = r"^[A-Za-z0-9_-]{43}$"

start_router = APIRouter(prefix="/api/orgs/{org_id}/integrations", tags=["integrations"])
router = APIRouter(prefix="/api/integrations/oauth", tags=["integrations"])


def is_public_integration_request(method: str, path: str) -> bool:
    """Routes an external sender or a top-level browser navigation reaches
    without a Flow session. Each one checks its own proof (origin + ticket,
    state + binding cookie, or the provider's webhook signature)."""
    if method == "POST" and re.fullmatch(r"/api/integrations/oauth/[a-z0-9-]{1,40}/authorize", path):
        return True
    if method == "GET" and re.fullmatch(r"/api/integrations/oauth/[a-z0-9-]{1,40}/callback", path):
        return True
    # Inbound webhooks (Telegram, n8n, GitHub): verified by signature in
    # IntegrationService.receive_webhook, and the router checks the org has
    # that provider connected. Senders can't carry a Flow session.
    return method == "POST" and bool(re.fullmatch(
        r"/api/orgs/[0-9a-fA-F-]{36}/integrations/[a-z0-9-]{1,40}/webhook", path))


def _public_url(request: Request, name: str, **params: str) -> str:
    """Absolute URL of one of our routes as Google must see it.

    Behind Render's proxy request.url_for can come out as http://, which
    Google rejects and the frontend refuses. APP_URL is the backend's public
    base (the sign-in flow uses it too), so prefer it when it is https.
    """
    base = os.getenv("APP_URL", "").strip().rstrip("/")
    if base.startswith("https://"):
        return base + str(request.app.url_path_for(name, **params))
    return str(request.url_for(name, **params))


def _oauth_provider(provider_id: str):
    provider = get_integration_registry().get(provider_id)
    if provider is None or not hasattr(provider, "oauth_config"):
        raise HTTPException(404, f"{provider_id} does not connect with OAuth")
    if not provider.is_configured():
        raise HTTPException(503, f"{provider.display_name} is not configured on this server yet")
    return provider


def _frontend() -> str:
    try:
        return frontend_origin(os.getenv("FRONTEND_URL", FRONTEND_URL))
    except ValueError:
        raise HTTPException(503, "Configure an HTTPS FRONTEND_URL before connecting accounts") from None


async def _store():
    from app.core.oauth_store import get_oauth_store
    return await get_oauth_store()


def _back_to_app(result: str, provider_id: str) -> RedirectResponse:
    try:
        base = _frontend()
    except HTTPException:
        base = ""
    # Only Flow's own page, and only a registered provider id goes back into
    # the query; anything else from the URL path is dropped.
    known = provider_id if get_integration_registry().get(provider_id) is not None else ""
    query = urlencode({"oauth": result, "provider": known})
    resp = RedirectResponse(f"{base}/integrations?{query}", status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    resp.delete_cookie(BIND_COOKIE, path=COOKIE_PATH)
    return resp


@start_router.post("/{provider_id}/oauth/start")
async def start(
    provider_id: str, request: Request, response: Response,
    ctx: OrgContext = Depends(require_permission("integrations", "manage")),
):
    provider = _oauth_provider(provider_id)
    _frontend()
    state, nonce, ticket = (secrets.token_urlsafe(32) for _ in range(3))
    try:
        store = await _store()
        await store.set_json(f"integration_oauth:{state}", {
            "provider_id": provider_id, "org_id": ctx.org_id, "user_id": ctx.user_id,
            "nonce": nonce, "scopes": [s.id for s in provider.scopes()],
        }, ttl=STATE_TTL)
        await store.set_json(f"integration_oauth_ticket:{ticket}", {
            "provider_id": provider_id, "state": state, "nonce": nonce,
        }, ttl=TICKET_TTL)
    except Exception as exc:  # cache/DB outage
        log.error("integration oauth start failed: %s", type(exc).__name__)
        raise HTTPException(503, "Connection temporarily unavailable; retry") from None
    response.headers["Cache-Control"] = "no-store"
    return {"auth_url": _public_url(request, "integration_oauth_authorize", provider_id=provider_id),
            "ticket": ticket}


@router.post("/{provider_id}/authorize", name="integration_oauth_authorize")
async def authorize(
    provider_id: str, request: Request,
    ticket: Annotated[str, Form(pattern=_TICKET)],
):
    if request.headers.get("origin", "") != _frontend():
        raise HTTPException(403, "Start the connection from Flow")
    provider = _oauth_provider(provider_id)
    try:
        data = await (await _store()).get_json_and_delete(f"integration_oauth_ticket:{ticket}")
    except Exception:
        raise HTTPException(503, "Connection temporarily unavailable; retry") from None
    if not isinstance(data, dict) or data.get("provider_id") != provider_id:
        raise HTTPException(400, "Invalid or expired connection ticket")
    redirect_uri = _public_url(request, "integration_oauth_callback", provider_id=provider_id)
    target = build_authorize_url(provider.oauth_config(redirect_uri), state=data["state"])
    resp = RedirectResponse(target, status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    resp.set_cookie(BIND_COOKIE, data["nonce"], httponly=True, secure=True, samesite="lax",
                    max_age=STATE_TTL, path=COOKIE_PATH)
    return resp


@router.get("/{provider_id}/callback", name="integration_oauth_callback")
async def callback(
    provider_id: str, request: Request,
    code: str | None = Query(default=None), state: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    if error:
        return _back_to_app("cancelled" if error == "access_denied" else "failed", provider_id)
    cookie = request.cookies.get(BIND_COOKIE, "")
    if not state or not code or not cookie:
        return _back_to_app("failed", provider_id)
    provider = _oauth_provider(provider_id)
    try:
        pending = await (await _store()).get_json_and_delete(f"integration_oauth:{state}")
    except Exception:
        return _back_to_app("failed", provider_id)
    if (not isinstance(pending, dict) or pending.get("provider_id") != provider_id
            or not hmac.compare_digest(str(pending.get("nonce", "")), cookie)):
        log.warning("integration oauth: state or binding mismatch provider=%s", provider_id)
        return _back_to_app("failed", provider_id)

    redirect_uri = _public_url(request, "integration_oauth_callback", provider_id=provider_id)
    try:
        token = await exchange_code_for_token(provider.oauth_config(redirect_uri), code=code)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("integration oauth: token exchange failed provider=%s (%s)", provider_id, type(exc).__name__)
        return _back_to_app("failed", provider_id)

    granted = str(token.raw.get("scope", "")).split()
    email = await provider.account_email(token.access_token)
    secrets_ = {"access_token": token.access_token}
    if token.refresh_token:
        secrets_["refresh_token"] = token.refresh_token
    try:
        await get_integration_service().connect(
            provider_id=provider_id, organization_id=pending["org_id"], user_id=pending["user_id"],
            secrets=secrets_, metadata={"google_scopes": granted, "account_email": email},
            granted_scopes=list(pending.get("scopes") or []), expires_at=token.expires_at,
        )
    except IntegrationError as exc:
        log.warning("integration oauth: connect failed provider=%s (%s)", provider_id, exc)
        return _back_to_app("failed", provider_id)
    return _back_to_app("connected", provider_id)
