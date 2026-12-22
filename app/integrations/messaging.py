"""
Outbound messaging for integrations that can send (Telegram, n8n).

Every send is a dry run unless the caller passes ``confirm=True``: the
provider builds the exact request it would make and returns it with the
secrets masked, and nothing leaves the server. Only a confirmed send makes
the network call. That keeps previews, tests and agent drafts from ever
messaging a real chat or triggering a real workflow by accident.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

# Tests swap this for an httpx.MockTransport; production uses the network.
transport: httpx.AsyncBaseTransport | None = None
TIMEOUT_S = 10.0
MAX_TEXT_CHARS = 4000


class SendError(Exception):
    """A send that could not be made or that the remote side refused."""


@dataclass
class SendResult:
    provider_id: str
    dry_run: bool
    delivered: bool
    request: dict[str, Any]              # what was (or would be) sent, secrets masked
    response: dict[str, Any] = field(default_factory=dict)
    # True when the provider refreshed the credential's tokens during the
    # send; the service then saves the credential so the new tokens persist.
    refreshed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id, "dry_run": self.dry_run,
            "delivered": self.delivered, "request": self.request, "response": self.response,
        }


def mask(value: str, keep: int = 4) -> str:
    """Show only the last few characters of a secret."""
    if not value:
        return ""
    return "***" + value[-keep:] if len(value) > keep * 2 else "***"


def clean_text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise SendError("Message text is empty")
    if len(text) > MAX_TEXT_CHARS:
        raise SendError(f"Message text is longer than {MAX_TEXT_CHARS} characters")
    return text


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport)
