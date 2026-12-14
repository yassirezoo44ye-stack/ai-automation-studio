"""Private, size-bounded Training Studio video library."""
import hashlib
import struct
import unicodedata
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from app.core.db import get_pool
from app.core.rate_limit import require_rate_limit
from app.tenancy.context import OrgContext, org_context

MAX_SHORT_BYTES = 4 * 1024 * 1024
MAX_SHORTS = 5
router = APIRouter(prefix="/api/training/shorts/saved", tags=["training"])
Owner = Annotated[OrgContext, Depends(org_context)]

SQL = """
CREATE TABLE IF NOT EXISTS training_saved_shorts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    digest bytea NOT NULL,
    name text NOT NULL CHECK(length(name) BETWEEN 1 AND 96),
    video bytea NOT NULL CHECK(octet_length(video) BETWEEN 16 AND 4194304),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(organization_id,user_id,digest)
);
"""
META = "id, name, octet_length(video) AS size, created_at"
SCOPE = "organization_id=$1 AND user_id=$2"


def _scope(ctx):
    return uuid.UUID(ctx.org_id), uuid.UUID(ctx.user_id)


def _name(raw: str) -> str:
    name = "".join(c for c in raw.strip() if not unicodedata.category(c).startswith("C") and c not in '/\\')
    name = name.removesuffix(".mp4") if name.endswith(".mp4") else name
    return (name.strip()[:88] or "flow-short") + ".mp4"


async def _read(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0] != "video/mp4":
        raise HTTPException(415, "Only MP4 videos are supported.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_SHORT_BYTES:
            raise HTTPException(413, "Private video limit is 4 MB.")
        data.extend(chunk)
    if len(data) < 16 or data[4:8] != b"ftyp" or not 16 <= struct.unpack_from(">I", data)[0] <= len(data):
        raise HTTPException(422, "File does not look like an MP4.")
    return bytes(data)


@router.post("")
async def save(request: Request, ctx: Owner, name: Annotated[str, Query(max_length=128)] = "flow-short.mp4"):
    require_rate_limit(request, key_prefix="shorts_saved_write", max_calls=12)
    data = await _read(request)
    digest = hashlib.sha256(data).digest()
    org, user = _scope(ctx)
    async with get_pool().acquire() as conn, conn.transaction():
        # Serialize the cap and duplicate check for this owner within this org.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", f"flow-shorts:{org}:{user}")
        duplicate = await conn.fetchrow(f"SELECT {META} FROM training_saved_shorts WHERE {SCOPE} AND digest=$3", org, user, digest)
        if duplicate:
            return dict(duplicate)
        count = await conn.fetchval(f"SELECT count(*) FROM training_saved_shorts WHERE {SCOPE}", org, user)
        if count >= MAX_SHORTS:
            raise HTTPException(409, "Remove a saved video before adding another.")
        row = await conn.fetchrow(
            f"INSERT INTO training_saved_shorts(organization_id,user_id,digest,name,video) VALUES($1,$2,$3,$4,$5) RETURNING {META}",
            org, user, digest, _name(name), data,
        )
    return dict(row)


@router.get("")
async def listing(ctx: Owner, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            f"SELECT {META} FROM training_saved_shorts WHERE {SCOPE} ORDER BY created_at DESC,id LIMIT $3",
            *_scope(ctx), MAX_SHORTS,
        )
    return [dict(row) for row in rows]


@router.get("/{video_id}")
async def read(video_id: uuid.UUID, ctx: Owner):
    async with get_pool().acquire() as conn:
        video = await conn.fetchval(f"SELECT video FROM training_saved_shorts WHERE {SCOPE} AND id=$3", *_scope(ctx), video_id)
    if video is None:
        raise HTTPException(404, "Saved video not found.")
    return Response(video, media_type="video/mp4", headers={
        "Cache-Control": "private, no-store", "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff",
    })


@router.delete("/{video_id}", status_code=204)
async def remove(video_id: uuid.UUID, ctx: Owner):
    async with get_pool().acquire() as conn:
        result = await conn.execute(f"DELETE FROM training_saved_shorts WHERE {SCOPE} AND id=$3", *_scope(ctx), video_id)
    if result == "DELETE 0":
        raise HTTPException(404, "Saved video not found.")
    return Response(status_code=204)
