"""Resolve a caller's own project workspace, never a client-supplied path.

Commands and agents used to take a raw path from the request (``--workspace``,
the first argument, ``--output``) and read, zip, build or write there. Any
signed-in user could then point them at another tenant's project or anywhere
on the server. These helpers are the one way to get a filesystem path from a
request: the caller is identified from the verified token (``user_id``), the
project must belong to them, and the path comes from ``filesystem.workspace``.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import HTTPException

from app.core.config import ADMIN_EMAILS

_EXECUTION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


class AccessDenied(Exception):
    """The caller may not use this project or action. ``str()`` is user-facing."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def _uid(user_id: str | None) -> uuid.UUID:
    if not user_id:
        raise AccessDenied("Authentication required.", "UNAUTHENTICATED")
    try:
        return uuid.UUID(str(user_id))
    except ValueError:
        raise AccessDenied("Invalid caller identity.", "BAD_USER_ID") from None


async def owned_project_workspace(user_id: str | None, project_id: str | None) -> Path:
    """The workspace of ``project_id`` if it belongs to ``user_id``."""
    uid = _uid(user_id)
    if not project_id:
        raise AccessDenied("No project specified. Use --project=<id>.", "MISSING_PROJECT")

    from app.core.db import get_pool
    from app.core.filesystem import workspace
    from app.core.helpers import resolve_project_id

    async with get_pool().acquire() as conn:
        try:
            pid = await resolve_project_id(conn, project_id, uid)
        except HTTPException as exc:
            raise AccessDenied(str(exc.detail), "PROJECT_NOT_FOUND") from None
    return workspace(str(pid))


async def is_platform_admin(user_id: str | None) -> bool:
    """True when the verified caller's email is listed in ADMIN_EMAILS."""
    try:
        uid = _uid(user_id)
    except AccessDenied:
        return False
    if not ADMIN_EMAILS:
        return False
    from app.core.db import get_pool

    async with get_pool().acquire() as conn:
        email = await conn.fetchval("SELECT email FROM users WHERE id=$1", uid)
    return bool(email) and email.strip().lower() in ADMIN_EMAILS


def safe_execution_id(execution_id: str) -> str:
    """An execution id that is a single path segment, or ValueError."""
    if not isinstance(execution_id, str) or _EXECUTION_ID.fullmatch(execution_id) is None:
        raise ValueError("Invalid execution id")
    return execution_id
