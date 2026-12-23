"""
GitHub integration for one repository.

Credential (per organization):
- secrets.token           a fine-grained personal access token limited to the
                          repository (Issues: read and write is enough to send)
- secrets.repo            "owner/name"
- secrets.webhook_secret  optional; the secret set on the repository webhook so
                          Flow can verify X-Hub-Signature-256 on push, pull
                          request and issue events

Connecting reads the repository with the token (GET /repos/{repo}) and
writes nothing. "Sending" opens an issue in that repository, which is how an
agent or workflow reports back to GitHub. It goes through
app.integrations.messaging, so it is a dry run unless the caller confirms it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re

import httpx

from app.integrations import messaging
from app.integrations.provider import IntegrationProvider
from app.integrations.types import (
    IntegrationCredential, ProviderCapabilities, ProviderScope, ProviderType, WebhookEvent,
)

log = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
SIGNATURE_HEADER = "x-hub-signature-256"
EVENT_HEADER = "x-github-event"
_REPO = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
MAX_TITLE_CHARS = 120


def _repo(credential: IntegrationCredential) -> str:
    repo = (credential.secrets.get("repo") or "").strip()
    if not _REPO.match(repo) or ".." in repo:
        raise messaging.SendError("GitHub repo must look like owner/name")
    return repo


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Flow-Integration",
    }


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def split_issue(text: str) -> tuple[str, str]:
    """First line is the issue title, the rest its body."""
    first, _, rest = messaging.clean_text(text).partition("\n")
    title = first.strip()
    if len(title) > MAX_TITLE_CHARS:
        title = title[: MAX_TITLE_CHARS - 1] + "…"
    return title, rest.strip()


class GitHubProvider(IntegrationProvider):
    @property
    def provider_id(self) -> str:
        return "github"

    @property
    def display_name(self) -> str:
        return "GitHub"

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.API_KEY

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(webhooks=True, real_time=True)

    def scopes(self) -> list[ProviderScope]:
        return [
            ProviderScope(id="write_issues", label="Open issues in the connected repository", sensitive=True),
            ProviderScope(id="receive", label="Receive push, pull request and issue events"),
        ]

    async def test_connection(self, credential: IntegrationCredential) -> bool:
        token = credential.secrets.get("token", "")
        if not token:
            return False
        try:
            repo = _repo(credential)
        except messaging.SendError:
            return False
        try:
            async with messaging.client() as c:
                resp = await c.get(f"{API_BASE}/repos/{repo}", headers=_headers(token))
        except httpx.HTTPError as exc:
            log.warning("github: repository check failed (%s)", type(exc).__name__)
            return False
        return resp.status_code == 200

    def verify_webhook_signature(self, event: WebhookEvent, secret: str) -> bool:
        if not secret:
            return False
        return hmac.compare_digest(event.headers.get(SIGNATURE_HEADER, ""), sign(secret, event.body))

    async def handle_webhook(self, credential: IntegrationCredential, event: WebhookEvent) -> None:
        kind = event.headers.get(EVENT_HEADER, "unknown")
        try:
            payload = json.loads(event.body or b"{}")
        except ValueError:
            log.warning("github: webhook body is not JSON (org=%s)", credential.organization_id)
            return
        action = payload.get("action") if isinstance(payload, dict) else None
        log.info("github: %s%s event for org=%s", kind, f".{action}" if action else "",
                 credential.organization_id)

    async def send(self, credential: IntegrationCredential, text: str, *,
                   confirm: bool = False, data: dict | None = None) -> messaging.SendResult:
        token = credential.secrets.get("token", "")
        if not token:
            raise messaging.SendError("GitHub needs a token")
        repo = _repo(credential)
        title, body = split_issue(text)
        payload: dict = {"title": title, "body": body}
        labels = (data or {}).get("labels")
        if isinstance(labels, list) and all(isinstance(x, str) for x in labels):
            payload["labels"] = labels[:10]
        shown = {"method": "POST", "url": f"{API_BASE}/repos/{repo}/issues", "json": payload,
                 "headers": {"Authorization": f"Bearer {messaging.mask(token)}"}}
        if not confirm:
            return messaging.SendResult(self.provider_id, dry_run=True, delivered=False, request=shown)
        try:
            async with messaging.client() as c:
                resp = await c.post(f"{API_BASE}/repos/{repo}/issues", json=payload, headers=_headers(token))
                result = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise messaging.SendError(f"GitHub request failed: {type(exc).__name__}") from None
        if resp.status_code != 201:
            message = result.get("message") if isinstance(result, dict) else None
            raise messaging.SendError(f"GitHub refused the issue: {message or resp.status_code}")
        return messaging.SendResult(
            self.provider_id, dry_run=False, delivered=True, request=shown,
            response={"number": result.get("number"), "url": result.get("html_url")},
        )
