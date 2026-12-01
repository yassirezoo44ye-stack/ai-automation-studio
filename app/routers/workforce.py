"""User-private workforce products, scoped to verified organization membership."""

import hashlib
import json
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response as FastAPIResponse
from fastapi.responses import Response
from pydantic import Field, StrictInt

from app.core.db import get_pool
from app.core.rate_limit import make_rate_limit_dep
from app.tenancy.context import OrgContext, org_context
from app.workforce.engine import (
    AuditInput,
    MatchInput,
    Model,
    ReadyInput,
    audit,
    csv_export,
    grade,
    matching,
    training,
)

router = APIRouter(
    prefix="/api/workforce",
    tags=["workforce"],
    dependencies=[Depends(make_rate_limit_dep("workforce", max_calls=30, window=60))],
)
Context = Annotated[OrgContext, Depends(org_context)]


class BaseRequest(Model):
    request_id: uuid.UUID
    title: str = Field(min_length=1, max_length=160)


class ReadyRequest(BaseRequest):
    data: ReadyInput


class MatchRequest(BaseRequest):
    data: MatchInput


class AuditRequest(BaseRequest):
    data: AuditInput


class Attempt(Model):
    request_id: uuid.UUID
    answers: list[StrictInt] = Field(min_length=1, max_length=10)


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def serialize(row):
    result = dict(row)
    for key in ("id", "request_id", "created_at"):
        if key in result:
            result[key] = str(result[key])
    for key in ("input", "output"):
        if key in result:
            result[key] = decoded(result[key])
    return result


async def owned(conn, ctx, run_id, *, lock=False):
    row = await conn.fetchrow(
        "SELECT id,kind,title,input,output,fingerprint,created_at FROM workforce_runs WHERE id=$1 AND organization_id=$2::uuid AND user_id=$3::uuid"
        + (" FOR KEY SHARE" if lock else ""),
        run_id,
        ctx.org_id,
        ctx.user_id,
    )
    if not row:
        raise HTTPException(404, "Run not found")
    return row


async def create(ctx, req, kind, engine):
    try:
        output = engine(req.data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    body = req.data.model_dump(mode="json")
    fingerprint = hashlib.sha256(
        json.dumps([kind, req.title, body], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO workforce_runs (organization_id,user_id,request_id,kind,title,fingerprint,input,output)
            VALUES ($1::uuid,$2::uuid,$3,$4,$5,$6,$7::jsonb,$8::jsonb)
            ON CONFLICT (organization_id,user_id,request_id) DO NOTHING
            RETURNING id,kind,title,input,output,fingerprint,created_at""",
            ctx.org_id,
            ctx.user_id,
            req.request_id,
            kind,
            req.title,
            fingerprint,
            json.dumps(body),
            json.dumps(output),
        )
        if not row:
            row = await conn.fetchrow(
                "SELECT id,kind,title,input,output,fingerprint,created_at FROM workforce_runs WHERE organization_id=$1::uuid AND user_id=$2::uuid AND request_id=$3",
                ctx.org_id,
                ctx.user_id,
                req.request_id,
            )
            if not row or row["fingerprint"] != fingerprint:
                raise HTTPException(
                    409, "Request ID already used for different content"
                )
    return serialize(row)


@router.post("/ready")
async def ready(req: ReadyRequest, ctx: Context):
    return await create(ctx, req, "ready", training)


@router.post("/match")
async def match(req: MatchRequest, ctx: Context):
    return await create(ctx, req, "match", matching)


@router.post("/audit")
async def review_shifts(req: AuditRequest, ctx: Context):
    return await create(ctx, req, "audit", audit)


@router.get("/runs")
async def listing(ctx: Context, response: FastAPIResponse):
    response.headers["Cache-Control"] = "private, no-store"
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id,kind,title,created_at FROM workforce_runs WHERE organization_id=$1::uuid AND user_id=$2::uuid ORDER BY created_at DESC,id DESC LIMIT 50",
            ctx.org_id,
            ctx.user_id,
        )
    return {"items": [serialize(row) for row in rows], "limit": 50}


async def result_with_attempt(conn, ctx, run_id):
    row = await owned(conn, ctx, run_id)
    result = serialize(row)
    if row["kind"] == "ready":
        latest = await conn.fetchval(
            "SELECT result FROM workforce_attempts WHERE run_id=$1 AND organization_id=$2::uuid AND user_id=$3::uuid ORDER BY created_at DESC,id DESC LIMIT 1",
            run_id,
            ctx.org_id,
            ctx.user_id,
        )
        result["last_attempt"] = decoded(latest) if latest else None
    return result


@router.get("/runs/{run_id}")
async def detail(run_id: uuid.UUID, ctx: Context, response: FastAPIResponse):
    response.headers["Cache-Control"] = "private, no-store"
    async with get_pool().acquire() as conn:
        return await result_with_attempt(conn, ctx, run_id)


@router.get("/runs/{run_id}/export")
async def export(
    run_id: uuid.UUID, ctx: Context, format: Literal["json", "csv"] = "json"
):
    async with get_pool().acquire() as conn:
        row = await result_with_attempt(conn, ctx, run_id)
    content = (
        json.dumps(row, ensure_ascii=False, indent=2)
        if format == "json"
        else csv_export(decoded(row["output"]), row["kind"])
    )
    return Response(
        content,
        media_type="application/json"
        if format == "json"
        else "text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="flow-{run_id}.{format}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/runs/{run_id}/attempts")
async def attempt(run_id: uuid.UUID, req: Attempt, ctx: Context):
    async with get_pool().acquire() as conn, conn.transaction():
        # Keep the pack alive until its evaluation is committed. A concurrent
        # deletion waits, then cascades through the committed attempt.
        row = await owned(conn, ctx, run_id, lock=True)
        if row["kind"] != "ready":
            raise HTTPException(422, "Only training runs accept answers")
        try:
            result = grade(
                ReadyInput.model_validate(decoded(row["input"])), req.answers
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        saved = await conn.fetchrow(
            """INSERT INTO workforce_attempts (organization_id,user_id,run_id,request_id,answers,result)
            VALUES ($1::uuid,$2::uuid,$3,$4,$5::jsonb,$6::jsonb)
            ON CONFLICT (organization_id,user_id,run_id,request_id) DO NOTHING RETURNING answers,result""",
            ctx.org_id,
            ctx.user_id,
            run_id,
            req.request_id,
            json.dumps(req.answers),
            json.dumps(result),
        )
        if not saved:
            saved = await conn.fetchrow(
                "SELECT answers,result FROM workforce_attempts WHERE organization_id=$1::uuid AND user_id=$2::uuid AND run_id=$3 AND request_id=$4",
                ctx.org_id,
                ctx.user_id,
                run_id,
                req.request_id,
            )
            if not saved or decoded(saved["answers"]) != req.answers:
                raise HTTPException(
                    409, "Request ID already used for different answers"
                )
    return {"result": decoded(saved["result"]), "saved": True}


@router.delete("/runs/{run_id}")
async def delete_run(run_id: uuid.UUID, ctx: Context):
    async with get_pool().acquire() as conn:
        deleted = await conn.fetchval(
            "DELETE FROM workforce_runs WHERE id=$1 AND organization_id=$2::uuid AND user_id=$3::uuid RETURNING id",
            run_id,
            ctx.org_id,
            ctx.user_id,
        )
    if not deleted:
        raise HTTPException(404, "Run not found")
    return {"deleted": True, "id": str(deleted)}
