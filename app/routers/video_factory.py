"""Flow Video Factory API.

All routes need a signed-in org member (projects:read / projects:update);
every project, asset, job and file is additionally scoped to its creator.
Other users' items return 404. Paid provider work never starts without an
approved spend request; local rendering is free.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.core.db import get_pool
from app.core.rate_limit import make_rate_limit_dep
from app.tenancy.context import OrgContext, require_permission
from app.video_factory.pipeline import MAX_ASSET_BYTES, Owner, VideoFactory
from app.video_factory.providers import get_gateway
from app.video_factory.recordings import MAX_UPLOAD_BYTES
from app.video_factory.storyboard import Aspect, Format, Storyboard

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/video-factory", tags=["video-factory"])

_read = require_permission("projects", "read")
_write = require_permission("projects", "update")
_render_limit = make_rate_limit_dep("video_factory_render", max_calls=20, window=3600)
_voice_limit = make_rate_limit_dep("video_factory_voice", max_calls=15, window=60)
_background: set[asyncio.Task] = set()


def _factory() -> VideoFactory:
    return VideoFactory(get_pool())


def _owner(ctx: OrgContext) -> Owner:
    return Owner(org_id=uuid.UUID(ctx.org_id), user_id=uuid.UUID(ctx.user_id))


class ProjectIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    idea: str = Field("", max_length=2000)
    format: Format = "cinematic"
    aspect: Aspect = "9:16"
    language: str = Field("ar", pattern="^(ar|en)$")
    budget_usd: float = Field(0.0, ge=0, le=10000)


class RenderIn(BaseModel):
    quality: str = Field("final", pattern="^(preview|final)$")


class ScriptIn(BaseModel):
    scenes: int = Field(5, ge=1, le=12)
    seconds: float = Field(30, ge=5, le=180)


class ApprovalIn(BaseModel):
    approve: bool


class CharacterIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")
    prompt: str = Field(..., min_length=12, max_length=600)
    seed: int = Field(0, ge=0, le=2**31 - 1)


class VoiceToggleIn(BaseModel):
    revision: int = Field(..., ge=0)
    enabled: bool


@router.get("/providers")
async def providers(ctx: OrgContext = Depends(_read)):
    return {"providers": [r.to_dict() for r in get_gateway().records()]}


@router.get("/projects")
async def list_projects(ctx: OrgContext = Depends(_read)):
    return {"projects": await _factory().list_projects(_owner(ctx))}


@router.post("/projects", status_code=201)
async def create_project(body: ProjectIn, ctx: OrgContext = Depends(_write)):
    return await _factory().create_project(_owner(ctx), **body.model_dump())


@router.get("/projects/{project_id}")
async def get_project(project_id: uuid.UUID, ctx: OrgContext = Depends(_read)):
    return await _factory().get_project(_owner(ctx), project_id)


@router.put("/projects/{project_id}/storyboard")
async def put_storyboard(project_id: uuid.UUID, board: Storyboard, ctx: OrgContext = Depends(_write)):
    return await _factory().set_storyboard(_owner(ctx), project_id, board)


async def _voice_upload(file: UploadFile) -> bytes:
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Recording must be 1 byte to 16 MB")
    return data


@router.post("/projects/{project_id}/voices", dependencies=[Depends(_voice_limit)])
async def upload_episode_voice(project_id: uuid.UUID, revision: int = Form(..., ge=0),
                              file: UploadFile = File(...), ctx: OrgContext = Depends(_write)):
    return await _factory().upload_recordings(_owner(ctx), project_id, data=await _voice_upload(file), revision=revision)


@router.post("/projects/{project_id}/voices/{scene_id}", dependencies=[Depends(_voice_limit)])
async def upload_scene_voice(project_id: uuid.UUID, scene_id: str, revision: int = Form(..., ge=0),
                             file: UploadFile = File(...), ctx: OrgContext = Depends(_write)):
    return await _factory().upload_recordings(_owner(ctx), project_id, data=await _voice_upload(file),
                                             revision=revision, scene_id=scene_id)


@router.put("/projects/{project_id}/voices/{scene_id}/enabled")
async def toggle_scene_voice(project_id: uuid.UUID, scene_id: str, body: VoiceToggleIn,
                             ctx: OrgContext = Depends(_write)):
    return await _factory().set_recording_enabled(_owner(ctx), project_id, scene_id, **body.model_dump())


@router.get("/projects/{project_id}/voices/{scene_id}/audio")
async def scene_voice_audio(project_id: uuid.UUID, scene_id: str, ctx: OrgContext = Depends(_read)):
    data = await _factory().recording_audio(_owner(ctx), project_id, scene_id)
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})


@router.delete("/projects/{project_id}/voices/{scene_id}")
async def delete_scene_voice(project_id: uuid.UUID, scene_id: str, revision: int = Query(..., ge=0),
                             ctx: OrgContext = Depends(_write)):
    return await _factory().delete_recording(_owner(ctx), project_id, scene_id, revision=revision)


@router.post("/projects/{project_id}/script")
async def write_script(project_id: uuid.UUID, body: ScriptIn, ctx: OrgContext = Depends(_write)):
    return await _factory().generate_script(_owner(ctx), project_id, scenes=body.scenes, seconds=body.seconds)


@router.post("/projects/{project_id}/render", status_code=202, dependencies=[Depends(_render_limit)])
async def render(project_id: uuid.UUID, body: RenderIn, ctx: OrgContext = Depends(_write)):
    factory, owner = _factory(), _owner(ctx)
    job_id = await factory.start_render(owner, project_id, quality=body.quality)
    if os.getenv("VIDEO_FACTORY_EXECUTION", "inline") == "worker":
        return {"job_id": str(job_id), "status": "queued"}      # a worker_loop host picks it up
    task = asyncio.create_task(factory.run_job(owner, job_id))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {"job_id": str(job_id), "status": "queued"}


@router.post("/projects/{project_id}/cancel")
async def cancel(project_id: uuid.UUID, ctx: OrgContext = Depends(_write)):
    return {"cancel_requested": await _factory().cancel(_owner(ctx), project_id)}


@router.post("/projects/{project_id}/scenes/{scene_id}/regenerate")
async def regenerate_scene(project_id: uuid.UUID, scene_id: str, ctx: OrgContext = Depends(_write)):
    await _factory().invalidate_scene(_owner(ctx), project_id, scene_id)
    return {"scene_id": scene_id, "status": "pending"}


@router.post("/projects/{project_id}/approvals/{approval_id}")
async def decide(project_id: uuid.UUID, approval_id: uuid.UUID, body: ApprovalIn,
                 ctx: OrgContext = Depends(_write)):
    return await _factory().decide_approval(_owner(ctx), project_id, approval_id, body.approve)


@router.get("/projects/{project_id}/costs")
async def costs(project_id: uuid.UUID, ctx: OrgContext = Depends(_read)):
    return await _factory().costs(_owner(ctx), project_id)


@router.get("/projects/{project_id}/versions/{version}/video")
async def video(project_id: uuid.UUID, version: int, ctx: OrgContext = Depends(_read)):
    path = await _factory().version_file(_owner(ctx), project_id, version)
    return FileResponse(path, media_type="video/mp4", filename=path.name,
                        headers={"Cache-Control": "private, no-store"})


@router.get("/projects/{project_id}/versions/{version}/captions.vtt")
async def captions(project_id: uuid.UUID, version: int, ctx: OrgContext = Depends(_read)):
    path = await _factory().captions_file(_owner(ctx), project_id, version)
    return FileResponse(path, media_type="text/vtt", headers={"Cache-Control": "private, no-store"})


@router.get("/assets")
async def list_assets(kind: str | None = Query(None, pattern="^(character|plate)$"),
                      ctx: OrgContext = Depends(_read)):
    return {"assets": await _factory().list_assets(_owner(ctx), kind)}


@router.post("/assets", status_code=201)
async def upload_asset(kind: str = Form(..., pattern="^(character|plate)$"),
                       name: str = Form(..., min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$"),
                       description: str = Form("", max_length=500),
                       file: UploadFile = File(...), ctx: OrgContext = Depends(_write)):
    data = await file.read(MAX_ASSET_BYTES + 1)
    if len(data) > MAX_ASSET_BYTES:
        raise HTTPException(413, "Asset must be 8 MB or smaller")
    return await _factory().add_asset(_owner(ctx), kind=kind, name=name, data=data, description=description)


@router.post("/characters", status_code=201, dependencies=[Depends(_render_limit)])
async def create_character(body: CharacterIn, ctx: OrgContext = Depends(_write)):
    """Draw an original character with the native engine (about 2 minutes on CPU)."""
    return await _factory().create_character(_owner(ctx), name=body.name, prompt=body.prompt, seed=body.seed)


@router.get("/assets/{asset_id}/file")
async def asset_file(asset_id: uuid.UUID, ctx: OrgContext = Depends(_read)):
    path = await _factory().asset_file(_owner(ctx), asset_id)
    if not path.is_file():
        raise HTTPException(410, "Asset file is no longer on this server")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=300"})
