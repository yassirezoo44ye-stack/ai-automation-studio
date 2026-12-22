"""
Integration SDK — org-scoped REST surface. Personal-inbox-style
endpoints don't apply here (integrations are an org resource, like
API keys/marketplace installs), so every route goes through
require_permission() + OrgContext, matching organizations.py's convention.

Webhook receipt is the one exception: inbound webhooks come from an
external sender that can't attach an org bearer token, so that route has
no auth dependency — it's authenticated by the provider's own signature
verification instead (same pattern as /api/stripe/webhook).
"""
from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.integrations import IntegrationError, get_integration_registry, get_integration_service
from app.integrations.webhooks import WebhookDuplicateError, WebhookVerificationError
from app.tenancy.context import OrgContext, require_permission

router = APIRouter(prefix="/api/orgs/{org_id}/integrations", tags=["integrations"])


@router.get("/providers")
async def list_providers(ctx: OrgContext = Depends(require_permission("integrations", "read"))):
    """Available provider implementations (registered, not necessarily
    connected for this org yet)."""
    return {"providers": [
        {
            "provider_id": p.provider_id,
            "display_name": p.display_name,
            "provider_type": p.provider_type.value,
            "capabilities": p.capabilities().__dict__,
            "scopes": [s.__dict__ for s in p.scopes()],
        }
        for p in get_integration_registry().list_providers()
    ]}


@router.get("")
async def list_connections(ctx: OrgContext = Depends(require_permission("integrations", "read"))):
    connections = await get_integration_service().list_connections(organization_id=ctx.org_id)
    return {"integrations": connections}


class ConnectRequest(BaseModel):
    secrets: dict[str, str]
    metadata: dict | None = None
    granted_scopes: list[str] = []


@router.post("/{provider_id}/connect", status_code=201)
async def connect(
    provider_id: str, body: ConnectRequest,
    ctx: OrgContext = Depends(require_permission("integrations", "manage")),
):
    try:
        return await get_integration_service().connect(
            provider_id=provider_id, organization_id=ctx.org_id, user_id=ctx.user_id,
            secrets=body.secrets, metadata=body.metadata, granted_scopes=body.granted_scopes,
        )
    except KeyError:
        raise HTTPException(404, f"Unknown provider: {provider_id!r}") from None
    except IntegrationError as e:
        raise HTTPException(400, str(e)) from None


@router.delete("/{provider_id}", status_code=204)
async def disconnect(
    provider_id: str, ctx: OrgContext = Depends(require_permission("integrations", "manage")),
):
    ok = await get_integration_service().disconnect(
        provider_id=provider_id, organization_id=ctx.org_id, user_id=ctx.user_id,
    )
    if not ok:
        raise HTTPException(404, "Not connected")


@router.post("/{provider_id}/sync", status_code=202)
async def trigger_sync(
    provider_id: str, ctx: OrgContext = Depends(require_permission("integrations", "manage")),
):
    try:
        run_id = await get_integration_service().trigger_sync(provider_id=provider_id, organization_id=ctx.org_id)
    except KeyError:
        raise HTTPException(404, f"Unknown provider: {provider_id!r}") from None
    except IntegrationError as e:
        raise HTTPException(400, str(e)) from None
    return {"run_id": run_id}


@router.get("/{provider_id}/sync-history")
async def sync_history(
    provider_id: str, limit: int = 20,
    ctx: OrgContext = Depends(require_permission("integrations", "read")),
):
    return {"runs": await get_integration_service().sync_history(
        provider_id=provider_id, organization_id=ctx.org_id, limit=limit,
    )}


class SendRequest(BaseModel):
    text: str
    data: dict | None = None
    # False (the default) is a dry run: returns the request that would be
    # made, secrets masked, and sends nothing.
    confirm: bool = False


@router.post("/{provider_id}/send")
async def send_message(
    provider_id: str, body: SendRequest,
    ctx: OrgContext = Depends(require_permission("integrations", "manage")),
):
    try:
        return await get_integration_service().send(
            provider_id=provider_id, organization_id=ctx.org_id, user_id=ctx.user_id,
            text=body.text, data=body.data, confirm=body.confirm,
        )
    except KeyError:
        raise HTTPException(404, f"Unknown provider: {provider_id!r}") from None
    except IntegrationError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/{provider_id}/webhook")
async def receive_webhook(provider_id: str, org_id: str, request: Request):
    body = await request.body()
    svc = get_integration_service()
    # Verify the org has an active connection for this provider before processing.
    # This prevents cross-org webhook injection when a provider uses shared signing keys.
    try:
        connections = await svc.list_connections(organization_id=org_id)
        connected_ids = {c["provider_id"] for c in (connections or []) if c.get("provider_id")}
        if provider_id not in connected_ids:
            raise HTTPException(404, f"No active integration for provider {provider_id!r} in this organization")
    except HTTPException:
        raise
    except Exception:
        # Connection lookup failed (e.g. org not found); fall through so
        # provider-level signature verification still rejects forged payloads.
        pass
    try:
        await svc.receive_webhook(
            provider_id=provider_id, organization_id=org_id,
            headers={k.lower(): v for k, v in request.headers.items()}, body=body,
        )
    except KeyError:
        raise HTTPException(404, f"Unknown provider: {provider_id!r}") from None
    except WebhookVerificationError:
        raise HTTPException(401, "Signature verification failed") from None
    except WebhookDuplicateError:
        return {"status": "duplicate, already processed"}
    except IntegrationError as e:
        raise HTTPException(400, str(e)) from None
    return {"status": "received"}
