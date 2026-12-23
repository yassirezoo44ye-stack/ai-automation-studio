"""
Google integration: Gmail, Calendar and Drive for one Google account per
organization, connected with OAuth (app/integrations/oauth_connect.py).

Configuration (server env, never the browser):
- GOOGLE_INTEGRATION_CLIENT_ID / GOOGLE_INTEGRATION_CLIENT_SECRET, or the
  sign-in app's GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET when those are unset.
  The OAuth app must list {APP_URL}/api/integrations/oauth/google/callback
  as an authorized redirect URI.

Credential (stored encrypted by the credential store):
- secrets.access_token, secrets.refresh_token
- metadata.google_scopes   the scopes Google actually granted
- metadata.account_email   the connected account

Connecting reads the account's profile and writes nothing. ``send`` covers
three actions, each a dry run unless the caller confirms it:
- kind "email": send a plain-text Gmail message to one address
- kind "event": add an event to the primary calendar, with no guests, so
  Google never emails anyone about it
- kind "file":  create a text file in Drive
"""
from __future__ import annotations

import base64
import logging
import os
import re
import time
from datetime import datetime
from email.message import EmailMessage

import httpx

from app.integrations import messaging
from app.integrations.oauth import OAuthProviderConfig, refresh_access_token
from app.integrations.provider import IntegrationProvider
from app.integrations.types import (
    IntegrationCredential, ProviderCapabilities, ProviderScope, ProviderType,
)

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"

# Flow scope id -> Google OAuth scope
GOOGLE_SCOPES: dict[str, str] = {
    "gmail_send": "https://www.googleapis.com/auth/gmail.send",
    "calendar_events": "https://www.googleapis.com/auth/calendar.events",
    "drive_file": "https://www.googleapis.com/auth/drive.file",
}
BASE_SCOPES = ["openid", "email"]
KIND_SCOPE = {"email": "gmail_send", "event": "calendar_events", "file": "drive_file"}

_EMAIL = re.compile(r"^[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}$")
_FILE_NAME = re.compile(r"^[^/\\\x00-\x1f]{1,120}$")
REFRESH_MARGIN_S = 60


def client_settings() -> tuple[str, str]:
    cid = os.getenv("GOOGLE_INTEGRATION_CLIENT_ID") or os.getenv("GOOGLE_CLIENT_ID", "")
    secret = os.getenv("GOOGLE_INTEGRATION_CLIENT_SECRET") or os.getenv("GOOGLE_CLIENT_SECRET", "")
    return cid, secret


def _iso(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise messaging.SendError(f"Calendar event needs {field} as an ISO date-time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise messaging.SendError(f"Calendar event {field} is not a valid ISO date-time") from None
    if parsed.tzinfo is None:
        raise messaging.SendError(f"Calendar event {field} needs a time zone offset")
    return parsed


class GoogleProvider(IntegrationProvider):
    @property
    def provider_id(self) -> str:
        return "google"

    @property
    def display_name(self) -> str:
        return "Google (Gmail, Calendar, Drive)"

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.OAUTH2

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()

    def scopes(self) -> list[ProviderScope]:
        return [
            ProviderScope(id="gmail_send", label="Send email from the connected Gmail account", sensitive=True),
            ProviderScope(id="calendar_events", label="Add events to the primary calendar", sensitive=True),
            ProviderScope(id="drive_file", label="Create files in Drive", sensitive=True),
        ]

    # ── OAuth ────────────────────────────────────────────────────────────────

    def is_configured(self) -> bool:
        cid, secret = client_settings()
        return bool(cid and secret)

    def oauth_config(self, redirect_uri: str, scope_ids: list[str] | None = None) -> OAuthProviderConfig:
        cid, secret = client_settings()
        wanted = [GOOGLE_SCOPES[s] for s in (scope_ids or GOOGLE_SCOPES) if s in GOOGLE_SCOPES]
        return OAuthProviderConfig(
            client_id=cid, client_secret=secret,
            authorize_url=AUTHORIZE_URL, token_url=TOKEN_URL, redirect_uri=redirect_uri,
            scopes=BASE_SCOPES + wanted,
            # offline + consent: Google returns a refresh token every time.
            extra_authorize_params={"access_type": "offline", "prompt": "consent",
                                    "include_granted_scopes": "true"},
        )

    async def account_email(self, access_token: str) -> str | None:
        try:
            async with messaging.client() as c:
                resp = await c.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
                data = resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        return data.get("email") if resp.status_code == 200 and isinstance(data, dict) else None

    async def test_connection(self, credential: IntegrationCredential) -> bool:
        token = credential.secrets.get("access_token", "")
        return bool(token) and await self.account_email(token) is not None

    async def _fresh_token(self, credential: IntegrationCredential) -> tuple[str, bool]:
        """Access token, refreshed first when it is about to expire."""
        token = credential.secrets.get("access_token", "")
        expires = credential.expires_at
        if token and (expires is None or expires - REFRESH_MARGIN_S > time.time()):
            return token, False
        refresh = credential.secrets.get("refresh_token", "")
        if not refresh:
            raise messaging.SendError("Google access expired; reconnect Google")
        try:
            fresh = await refresh_access_token(self.oauth_config(""), refresh_token=refresh)
        except (httpx.HTTPError, KeyError, ValueError):
            raise messaging.SendError("Google could not refresh access; reconnect Google") from None
        credential.secrets["access_token"] = fresh.access_token
        if fresh.refresh_token:
            credential.secrets["refresh_token"] = fresh.refresh_token
        credential.expires_at = fresh.expires_at
        return fresh.access_token, True

    # ── Sending ──────────────────────────────────────────────────────────────

    def _build(self, kind: str, text: str, data: dict) -> tuple[str, dict, dict]:
        """(url, request kwargs, what to show) for one action."""
        text = messaging.clean_text(text)
        if kind == "email":
            to = str(data.get("to", "")).strip()
            if not _EMAIL.fullmatch(to):
                raise messaging.SendError("Email needs one valid recipient address in data.to")
            subject = " ".join(str(data.get("subject") or "").split())[:200] or "Flow"
            msg = EmailMessage()
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(text)
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            return GMAIL_SEND_URL, {"json": {"raw": raw}}, {"to": to, "subject": subject, "body": text}
        if kind == "event":
            first, _, rest = text.partition("\n")
            start, end = _iso(data.get("start"), "start"), _iso(data.get("end"), "end")
            if end <= start:
                raise messaging.SendError("Calendar event must end after it starts")
            body = {
                "summary": first.strip()[:200],
                "description": rest.strip(),
                "start": {"dateTime": start.isoformat()},
                "end": {"dateTime": end.isoformat()},
            }
            return CALENDAR_URL, {"json": body, "params": {"sendUpdates": "none"}}, body
        if kind == "file":
            name = str(data.get("name") or "").strip()
            if not _FILE_NAME.fullmatch(name):
                raise messaging.SendError("Drive file needs a name in data.name")
            boundary = "flow-boundary-7c1f"
            meta = '{"name": %s, "mimeType": "text/plain"}' % _json_str(name)
            body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
                    f"--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n{text}\r\n--{boundary}--")
            return DRIVE_UPLOAD_URL, {
                "params": {"uploadType": "multipart"},
                "content": body.encode("utf-8"),
                "headers": {"Content-Type": f"multipart/related; boundary={boundary}"},
            }, {"name": name, "content": text}
        raise messaging.SendError("data.kind must be email, event or file")

    async def send(self, credential: IntegrationCredential, text: str, *,
                   confirm: bool = False, data: dict | None = None) -> messaging.SendResult:
        data = data or {}
        kind = str(data.get("kind") or "email")
        url, kwargs, preview = self._build(kind, text, data)
        shown = {"action": kind, "method": "POST", "url": url, "json": preview}
        if not confirm:
            return messaging.SendResult(self.provider_id, dry_run=True, delivered=False, request=shown)

        granted = set(credential.metadata.get("google_scopes") or [])
        needed = GOOGLE_SCOPES[KIND_SCOPE[kind]]
        if needed not in granted:
            raise messaging.SendError(f"The Google account did not grant access for {kind}; reconnect Google")

        token, refreshed = await self._fresh_token(credential)
        headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {token}"}
        try:
            async with messaging.client() as c:
                resp = await c.post(url, headers=headers, **kwargs)
                body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise messaging.SendError(f"Google request failed: {type(exc).__name__}") from None
        if resp.status_code not in (200, 201):
            message = (body.get("error") or {}).get("message") if isinstance(body, dict) else None
            raise messaging.SendError(f"Google refused the {kind}: {message or resp.status_code}")
        result = messaging.SendResult(
            self.provider_id, dry_run=False, delivered=True, request=shown,
            response={"id": body.get("id"), "link": body.get("htmlLink") or body.get("webViewLink")},
        )
        result.refreshed = refreshed
        return result


def _json_str(value: str) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)
