"""
n8n integration (self-hosted or n8n cloud, both free to start).

Credential (per organization):
- secrets.webhook_url     the production URL of an n8n "Webhook" trigger node;
                          Flow POSTs events there (must be a public https URL)
- secrets.webhook_secret  shared secret. Flow signs what it sends with
                          HMAC-SHA256 in the X-Flow-Signature header, and n8n
                          signs what it sends back to Flow the same way

Connecting validates the URL and secret only; it never calls the webhook,
because calling it would run the user's workflow. Sending goes through
app.integrations.messaging, so it is a dry run unless the caller confirms it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time

import httpx

from app.core.ssrf_guard import UnsafeUrlError, assert_public_url
from app.integrations import messaging
from app.integrations.provider import IntegrationProvider
from app.integrations.types import (
    IntegrationCredential, ProviderCapabilities, ProviderScope, ProviderType, WebhookEvent,
)

log = logging.getLogger(__name__)

SIGNATURE_HEADER = "x-flow-signature"
MIN_SECRET_CHARS = 16


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _check_url(url: str) -> str:
    if not url.startswith("https://"):
        raise messaging.SendError("n8n webhook_url must start with https://")
    try:
        assert_public_url(url)
    except UnsafeUrlError as exc:
        raise messaging.SendError(f"n8n webhook_url is not allowed: {exc}") from None
    return url


class N8nProvider(IntegrationProvider):
    @property
    def provider_id(self) -> str:
        return "n8n"

    @property
    def display_name(self) -> str:
        return "n8n"

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.CUSTOM

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(webhooks=True, background_jobs=True)

    def scopes(self) -> list[ProviderScope]:
        return [
            ProviderScope(id="trigger", label="Run the connected n8n workflow", sensitive=True),
            ProviderScope(id="receive", label="Receive results from n8n"),
        ]

    async def test_connection(self, credential: IntegrationCredential) -> bool:
        secret = credential.secrets.get("webhook_secret", "")
        if len(secret) < MIN_SECRET_CHARS:
            return False
        try:
            _check_url(credential.secrets.get("webhook_url", ""))
        except messaging.SendError as exc:
            log.info("n8n: connection rejected (%s)", exc)
            return False
        return True

    def verify_webhook_signature(self, event: WebhookEvent, secret: str) -> bool:
        if not secret:
            return False
        return hmac.compare_digest(event.headers.get(SIGNATURE_HEADER, ""), sign(secret, event.body))

    async def handle_webhook(self, credential: IntegrationCredential, event: WebhookEvent) -> None:
        try:
            payload = json.loads(event.body or b"{}")
        except ValueError:
            log.warning("n8n: webhook body is not JSON (org=%s)", credential.organization_id)
            return
        log.info("n8n: callback for org=%s event=%s", credential.organization_id,
                 payload.get("event") if isinstance(payload, dict) else None)

    async def send(self, credential: IntegrationCredential, text: str, *,
                   confirm: bool = False, data: dict | None = None) -> messaging.SendResult:
        url = credential.secrets.get("webhook_url", "")
        secret = credential.secrets.get("webhook_secret", "")
        if not url or not secret:
            raise messaging.SendError("n8n needs webhook_url and webhook_secret")
        _check_url(url)
        payload = {"event": "flow.message", "text": messaging.clean_text(text),
                   "data": data or {}, "sent_at": int(time.time())}
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        headers = {"Content-Type": "application/json", "X-Flow-Signature": sign(secret, body)}
        shown = {"method": "POST", "url": url, "json": payload,
                 "headers": {"Content-Type": "application/json", "X-Flow-Signature": "<hmac-sha256>"}}
        if not confirm:
            return messaging.SendResult(self.provider_id, dry_run=True, delivered=False, request=shown)
        try:
            async with messaging.client() as c:
                resp = await c.post(url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            raise messaging.SendError(f"n8n request failed: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise messaging.SendError(f"n8n refused the event: HTTP {resp.status_code}")
        return messaging.SendResult(self.provider_id, dry_run=False, delivered=True, request=shown,
                                    response={"status": resp.status_code})
