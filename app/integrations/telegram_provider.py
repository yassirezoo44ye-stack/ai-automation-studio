"""
Telegram bot integration.

Credential (per organization):
- secrets.bot_token       the token BotFather gives (required)
- secrets.chat_id         the chat or channel the bot posts to (required to send)
- secrets.webhook_secret  optional; set it as secret_token when registering the
                          bot's webhook so Flow can verify inbound updates

Connecting only calls getMe, which reads the bot's own profile and sends
nothing. Sending goes through app.integrations.messaging, so it is a dry run
unless the caller confirms it.
"""
from __future__ import annotations

import hmac
import json
import logging

import httpx

from app.integrations import messaging
from app.integrations.provider import IntegrationProvider
from app.integrations.types import (
    IntegrationCredential, ProviderCapabilities, ProviderScope, ProviderType, WebhookEvent,
)

log = logging.getLogger(__name__)

API_BASE = "https://api.telegram.org"
SECRET_HEADER = "x-telegram-bot-api-secret-token"


class TelegramProvider(IntegrationProvider):
    @property
    def provider_id(self) -> str:
        return "telegram"

    @property
    def display_name(self) -> str:
        return "Telegram"

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.API_KEY

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(webhooks=True, real_time=True)

    def scopes(self) -> list[ProviderScope]:
        return [
            ProviderScope(id="send", label="Send messages to the configured chat", sensitive=True),
            ProviderScope(id="receive", label="Receive messages sent to the bot"),
        ]

    async def test_connection(self, credential: IntegrationCredential) -> bool:
        token = credential.secrets.get("bot_token", "")
        if not token:
            return False
        try:
            async with messaging.client() as c:
                resp = await c.get(f"{API_BASE}/bot{token}/getMe")
                data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("telegram: getMe failed (%s)", type(exc).__name__)
            return False
        return resp.status_code == 200 and bool(data.get("ok"))

    def verify_webhook_signature(self, event: WebhookEvent, secret: str) -> bool:
        if not secret:
            return False
        provided = event.headers.get(SECRET_HEADER, "")
        return hmac.compare_digest(provided.encode(), secret.encode())

    async def handle_webhook(self, credential: IntegrationCredential, event: WebhookEvent) -> None:
        try:
            update = json.loads(event.body or b"{}")
        except ValueError:
            log.warning("telegram: webhook body is not JSON (org=%s)", credential.organization_id)
            return
        message = update.get("message") or update.get("channel_post") or {}
        log.info(
            "telegram: update %s for org=%s (has_text=%s)",
            update.get("update_id"), credential.organization_id, bool(message.get("text")),
        )

    async def send(self, credential: IntegrationCredential, text: str, *,
                   confirm: bool = False, data: dict | None = None) -> messaging.SendResult:
        token = credential.secrets.get("bot_token", "")
        chat_id = credential.secrets.get("chat_id", "")
        if not token or not chat_id:
            raise messaging.SendError("Telegram needs bot_token and chat_id")
        payload = {"chat_id": chat_id, "text": messaging.clean_text(text)}
        shown = {
            "method": "POST",
            "url": f"{API_BASE}/bot{messaging.mask(token)}/sendMessage",
            "json": payload,
        }
        if not confirm:
            return messaging.SendResult(self.provider_id, dry_run=True, delivered=False, request=shown)
        try:
            async with messaging.client() as c:
                resp = await c.post(f"{API_BASE}/bot{token}/sendMessage", json=payload)
                body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise messaging.SendError(f"Telegram request failed: {type(exc).__name__}") from None
        if resp.status_code != 200 or not body.get("ok"):
            raise messaging.SendError(f"Telegram refused the message: {body.get('description', resp.status_code)}")
        result = body.get("result") or {}
        return messaging.SendResult(
            self.provider_id, dry_run=False, delivered=True, request=shown,
            response={"message_id": result.get("message_id")},
        )
