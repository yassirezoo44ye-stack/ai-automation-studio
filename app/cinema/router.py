"""HTTP API for Flow Video (Cinema Studio).

All routes are scoped to the caller's organization and user. Nothing here
spends money: the default engines are local and free, and a commercial
provider can only run after an explicit approval of its estimated cost.
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
import time
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.cinema import acting, model_lab, pipeline, stories, providers, sound, voices
from app.cinema.motion import CAPABILITIES as MOTION_CAPS
from app.cinema.queue import MIN_FREE_RAM_GB, QUEUE, Job
from app.cinema.pictures import BadPicture, prepare
from app.cinema.store import Conflict, PostgresStore
from app.cinema.story import ASPECTS, MODES, build_character
from app.core.rate_limit import ai_rate_limit, require_rate_limit
from app.tenancy.context import OrgContext, org_context

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/cinema", tags=["cinema"])
SAMPLE_LINE = "كل خطوة صغيرة تقربنا من النور."
Owner = Annotated[OrgContext, Depends(org_context)]


def get_store():
    from app.core.db import get_pool  # noqa: PLC0415

    return PostgresStore(get_pool)


StoreDep = Annotated[Any, Depends(get_store)]


def _llm_for(ctx: OrgContext):
    async def call(system: str, user: str) -> str:
        from app.ai.models import CompletionRequest, Message  # noqa: PLC0415
        from app.core.ai.inference.engine import InferenceEngine  # noqa: PLC0415
        from app.core.db import get_pool  # noqa: PLC0415

        req = CompletionRequest(messages=[Message(role="system", content=system), Message(role="user", content=user)],
                                max_tokens=8000, temperature=0.7)
        resp = await InferenceEngine(pool=get_pool()).complete(req, user_id=ctx.user_id, org_id=ctx.org_id, auto_tools=False)
        return getattr(resp, "content", "") or ""
    return call


class CreateProject(BaseModel):
    idea: str = Field(min_length=3, max_length=600)
    title: str = Field(default="", max_length=80)
    mode: Literal["video", "cinematic", "anime", "action", "series", "product_ad", "shorts"] = "cinematic"
    aspect: Literal["16:9", "9:16", "1:1"] | None = None
    language: str = Field(default="ar", max_length=8)
    duration: float = Field(default=30, ge=6, le=300)
    scenes: int = Field(default=5, ge=1, le=12)
    budget_usd: float = Field(default=0, ge=0, le=10000)
    use_ai_writer: bool = True
    continue_from: uuid.UUID | None = None      # series: next episode with the same cast
    library_characters: list[uuid.UUID] = Field(default_factory=list, max_length=6)


class SceneEdit(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=400)
    narration: str | None = Field(default=None, max_length=220)
    acting: str | None = Field(default=None, max_length=700)
    dialogue: list[dict[str, str]] | None = Field(default=None, max_length=3)
    camera: Literal["static", "pan", "tilt", "zoom", "dolly", "tracking", "orbit", "close_up", "wide"] | None = None
    lighting: Literal["dawn", "day", "golden", "dusk", "night", "studio"] | None = None
    framing: Literal["wide", "medium", "close"] | None = None
    transition: Literal["fade", "dissolve", "slideleft", "circleopen", "fadeblack"] | None = None


class RenderRequest(BaseModel):
    quality: Literal["preview", "final", "enhanced"] = "preview"


class Approval(BaseModel):
    provider: str = Field(max_length=40)
    usd: float = Field(gt=0, le=10000)
    confirm: bool = False


class CharacterIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    role: str = Field(default="support", max_length=40)
    appearance: str = Field(default="", max_length=160)
    outfit: str = Field(default="", max_length=120)
    palette: list[str] = Field(default_factory=list, max_length=3)
    voice: str = Field(default="ar", max_length=20)


async def _load(store, ctx: OrgContext, pid: uuid.UUID) -> tuple[dict[str, Any], int]:
    got = await store.get(ctx.org_id, ctx.user_id, str(pid))
    if not got:
        raise HTTPException(404, "Project not found.")
    return got


def _public(state: dict[str, Any]) -> dict[str, Any]:
    """Hide server paths; expose what the studio needs."""
    out = {k: v for k, v in state.items() if k not in ("versions",)}
    out["scenes"] = [{k: v for k, v in s.items() if k not in ("clip", "keyframe", "fingerprint")}
                     for s in state.get("scenes", [])]
    out["characters"] = [{k: v for k, v in c.items() if k != "sheet"} for c in state.get("characters", [])]
    out["versions"] = [{k: v for k, v in ver.items() if k != "path"} for ver in state.get("versions", [])]
    out["queue"] = {"status": QUEUE.jobs[state["id"]].status, "position": QUEUE.position(state["id"])} \
        if state["id"] in QUEUE.jobs else None
    return out


async def _may_spend(ctx: OrgContext) -> bool:
    """The server's acting account is the platform owner's own money, so only platform admins use it."""
    from app.core.project_access import is_platform_admin  # noqa: PLC0415

    return await is_platform_admin(ctx.user_id)


async def _spender(ctx: OrgContext, state: dict[str, Any]) -> None:
    if state.get("provider") == acting.PROVIDER and not await _may_spend(ctx):
        raise HTTPException(403, "Only the platform's administrator can use paid acting.")


@router.get("/frames/{token}")
async def acting_frame(token: str, request: Request, store: StoreDep):
    """A scene's picture for the acting service: a signed link that works for two hours, no sign-in."""
    require_rate_limit(request, key_prefix="cinema_frame", max_calls=60)
    owner = acting.open_frame_token(token) if len(token) < 800 else None
    data = await store.get_picture(*owner) if owner else None
    if data is None:
        raise HTTPException(404, "Not found.")
    return Response(data, media_type="image/jpeg", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex"})


@router.get("/capabilities")
async def capabilities(ctx: Owner):
    lab = model_lab.registry()
    return {
        "modes": list(MODES), "aspects": list(ASPECTS),
        "engines": {
            "director": "ready", "story": "ready (LLM when configured, template writer otherwise)",
            "character": "ready: character bible, fixed seeds, reference sheets, consistency check",
            "generation": "Flow painter on CPU; SD 1.5 / FLUX schnell / Wan2.1 when a GPU worker has the weights",
            "motion": MOTION_CAPS, "sound": "eSpeak NG or Piper voice, clean-up, ambience; lip sync for Flow characters",
            "upscale": "Real-ESRGAN x4 (ONNX, CPU): keyframes always, every frame in the enhanced render (needs 1.2 GB free)",
            "composer": "FFmpeg: crossfades, Arabic captions, 16:9 / 9:16 / 1:1, MP4",
            "quality": "per-scene and export checks; only failed scenes are produced again",
        },
        "model_lab": lab,
        "commercial_providers": providers.listing(),
        # Qualities this server can never produce are not offered; free memory is checked again at each render.
        "too_heavy": [q for q, need in MIN_FREE_RAM_GB.items() if 0 < lab["host"]["ram_total_gb"] < need],
        "acting": {"configured": acting.configured(), "allowed": await _may_spend(ctx),
                   "actors": [{"id": k, "name": a.name, "max_seconds": max(a.seconds)} for k, a in acting.ACTORS.items()]},
    }


@router.get("/projects")
async def list_projects(ctx: Owner, store: StoreDep, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return await store.list(ctx.org_id, ctx.user_id)


@router.post("/projects", status_code=201)
async def create_project(body: CreateProject, request: Request, ctx: Owner, store: StoreDep):
    ai_rate_limit(request, max_calls=6)
    previous = None
    series = {"episode": 1}
    if body.continue_from:
        prev, _ = await _load(store, ctx, body.continue_from)
        previous = {"characters": prev["characters"],
                    "summary": " ".join(s.get("narration", "") for s in prev.get("scenes", []))[:500]}
        series = {"episode": int(prev.get("series", {}).get("episode", 1)) + 1, "previous_id": prev["id"],
                  "series_title": prev.get("series", {}).get("series_title") or prev.get("title")}
    state = pipeline.new_project(body.idea, mode="series" if previous else body.mode, aspect=body.aspect,
                                 language=body.language, duration=body.duration, scenes=body.scenes,
                                 budget_usd=body.budget_usd, title=body.title, series=series)
    if body.library_characters and not previous:
        lib = {c["library_id"]: c for c in await store.list_characters(ctx.org_id, ctx.user_id)}
        chosen = [lib[str(i)] for i in body.library_characters if str(i) in lib]
        if chosen:
            previous = {"characters": [build_character(c, k) for k, c in enumerate(chosen)], "summary": ""}
    await pipeline.plan(state, llm=_llm_for(ctx) if body.use_ai_writer else None, previous=previous)
    try:
        await store.create(ctx.org_id, ctx.user_id, state)
    except Conflict:
        raise HTTPException(409, "Project limit reached. Delete an old project first.") from None
    return _public(state)


@router.get("/stories")
async def list_stories(ctx: Owner):
    """Flow's own original stories, ready to become a film."""
    return stories.catalogue()


@router.post("/stories/{story_id}/projects", status_code=201)
async def create_from_story(story_id: str, request: Request, ctx: Owner, store: StoreDep):
    require_rate_limit(request, key_prefix="cinema_story", max_calls=20)
    story = stories.get(story_id)
    if story is None:
        raise HTTPException(404, "Story not found.")
    script = story["script"]
    state = pipeline.new_project(story["idea"], mode=story["mode"], duration=story["seconds"],
                                 scenes=len(script["scenes"]), title=script["title"])
    await pipeline.plan(state, ready=script)
    try:
        await store.create(ctx.org_id, ctx.user_id, state)
    except Conflict:
        raise HTTPException(409, "Project limit reached. Delete an old project first.") from None
    return _public(state)


@router.get("/projects/{pid}")
async def get_project(pid: uuid.UUID, ctx: Owner, store: StoreDep, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    state, _ = await _load(store, ctx, pid)
    return _public(state)


@router.delete("/projects/{pid}", status_code=204)
async def delete_project(pid: uuid.UUID, ctx: Owner, store: StoreDep):
    QUEUE.cancel(str(pid))
    if not await store.delete(ctx.org_id, ctx.user_id, str(pid)):
        raise HTTPException(404, "Project not found.")
    return Response(status_code=204)


def _busy(pid: uuid.UUID) -> bool:
    job = QUEUE.jobs.get(str(pid))
    return bool(job and job.status in ("queued", "running"))


@router.patch("/projects/{pid}/scenes/{scene_id}")
async def edit_scene(pid: uuid.UUID, scene_id: str, body: SceneEdit, ctx: Owner, store: StoreDep):
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    patch = body.model_dump(exclude_none=True)
    if "dialogue" in patch:
        patch["dialogue"] = [{"character": str(d.get("character", ""))[:40], "line": str(d.get("line", ""))[:140]}
                             for d in patch["dialogue"] if d.get("line")]
    try:
        scene = pipeline.edit_scene(state, scene_id, patch)
    except KeyError:
        raise HTTPException(404, "Scene not found.") from None
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    return {k: v for k, v in scene.items() if k not in ("clip", "keyframe", "fingerprint")}


MAX_UPLOAD = 12 * 1024 * 1024
MAX_SCENE_PICTURES = 4


@router.post("/projects/{pid}/scenes/{scene_id}/pictures", status_code=201)
async def add_picture(pid: uuid.UUID, scene_id: str, request: Request, ctx: Owner, store: StoreDep):
    """Add one picture to a scene. The request body is the image file itself."""
    require_rate_limit(request, key_prefix="cinema_picture", max_calls=60)
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    scene = next((s for s in state["scenes"] if s["id"] == scene_id), None)
    if scene is None:
        raise HTTPException(404, "Scene not found.")
    if len(scene.get("pictures") or []) >= MAX_SCENE_PICTURES:
        raise HTTPException(409, "A scene can hold four pictures. Remove one first.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "The picture is larger than 12 MB.")
    try:
        picture = await asyncio.to_thread(prepare, bytes(data))
    except BadPicture as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        picture_id = await store.add_picture(ctx.org_id, ctx.user_id, str(pid), picture)
    except KeyError:
        raise HTTPException(404, "Project not found.") from None
    except Conflict:
        raise HTTPException(409, "This project has no room for more pictures.") from None
    pipeline.edit_scene(state, scene_id, {"pictures": [*(scene.get("pictures") or []), picture_id]})
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except Conflict:
        await store.delete_picture(ctx.org_id, ctx.user_id, str(pid), picture_id)
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    return {"id": picture_id}


@router.get("/projects/{pid}/pictures/{picture_id}")
async def get_picture(pid: uuid.UUID, picture_id: uuid.UUID, ctx: Owner, store: StoreDep):
    data = await store.get_picture(ctx.org_id, ctx.user_id, str(pid), str(picture_id))
    if data is None:
        raise HTTPException(404, "Picture not found.")
    return Response(data, media_type="image/jpeg", headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.delete("/projects/{pid}/scenes/{scene_id}/pictures/{picture_id}", status_code=204)
async def remove_picture(pid: uuid.UUID, scene_id: str, picture_id: uuid.UUID, ctx: Owner, store: StoreDep):
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    scene = next((s for s in state["scenes"] if s["id"] == scene_id), None)
    if scene is None or str(picture_id) not in (scene.get("pictures") or []):
        raise HTTPException(404, "Picture not found.")
    pipeline.edit_scene(state, scene_id, {"pictures": [p for p in scene["pictures"] if p != str(picture_id)]})
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    await store.delete_picture(ctx.org_id, ctx.user_id, str(pid), str(picture_id))
    return Response(status_code=204)


class Engine(BaseModel):
    engine: Literal["flow", "acting"]
    actor: Literal["veo-lite", "veo-fast", "wan", "grok-lite"] = "veo-lite"
    voice: Literal["actor", "flow"] = "actor"      # who speaks: the performer, or Flow's clear voice


class Look(BaseModel):
    look: Literal["soft3d", "story", "flat"]
    place: Literal["", "forest", "mountains", "oldtown", "farm", "oasis", "snow", "sea", "desert", "city"] = ""


@router.put("/projects/{pid}/look")
async def set_look(pid: uuid.UUID, body: Look, ctx: Owner, store: StoreDep):
    """The film's drawing style and place. Its scenes are drawn again in the next render."""
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    pipeline.set_look(state, body.look, body.place)
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    return _public(state)


@router.put("/projects/{pid}/engine")
async def set_engine(pid: uuid.UUID, body: Engine, ctx: Owner, store: StoreDep):
    """Choose Flow's free engines or paid real acting. Choosing spends nothing."""
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    if body.engine == "flow":
        state["provider"] = "flow-native"
    else:
        if not await _may_spend(ctx):
            raise HTTPException(403, "Only the platform's administrator can use paid acting.")
        if not acting.configured():
            raise HTTPException(409, "Real acting is not connected on this server yet.")
        try:
            price = (await acting.prices()).get(body.actor)
        except acting.ActingError as exc:
            raise HTTPException(503, str(exc)) from None
        if not price:
            raise HTTPException(409, "This performer has no clear price right now. Choose another.")
        acting.choose(state, body.actor, body.voice, price)
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    return {"project": _public(state), "estimate": pipeline.estimate(state)}


class VoiceChoice(BaseModel):
    voice_id: str = Field(max_length=20)


@router.patch("/projects/{pid}/characters/{character_id}")
async def set_character_voice(pid: uuid.UUID, character_id: str, body: VoiceChoice, ctx: Owner, store: StoreDep):
    if body.voice_id not in voices.PRESETS:
        raise HTTPException(422, "Unknown voice.")
    if _busy(pid):
        raise HTTPException(409, "Wait for the current render to finish or cancel it.")
    state, rev = await _load(store, ctx, pid)
    try:
        char = pipeline.set_voice(state, character_id, voices.PRESETS[body.voice_id])
        await store.save(ctx.org_id, ctx.user_id, state, rev)
    except KeyError:
        raise HTTPException(404, "Character not found.") from None
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    return {k: v for k, v in char.items() if k != "sheet"}


@router.get("/voices")
async def list_voices(ctx: Owner):
    return [{"id": k, "voice": v} for k, v in voices.PRESETS.items()]


@router.get("/voices/{voice_id}/sample")
async def voice_sample(voice_id: str, request: Request, ctx: Owner):
    """One short sentence in this voice, so it can be chosen by ear."""
    require_rate_limit(request, key_prefix="cinema_voice", max_calls=30)
    if voice_id not in voices.PRESETS:
        raise HTTPException(404, "Voice not found.")

    def make() -> bytes | None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sample.wav"
            return out.read_bytes() if sound.speak(SAMPLE_LINE, out, voice=voices.PRESETS[voice_id]) else None

    data = await asyncio.to_thread(make)
    if data is None:
        raise HTTPException(503, "No voice engine on this server.")
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/projects/{pid}/estimate")
async def estimate(pid: uuid.UUID, ctx: Owner, store: StoreDep):
    state, _ = await _load(store, ctx, pid)
    return pipeline.estimate(state)


@router.post("/projects/{pid}/approvals", status_code=201)
async def approve(pid: uuid.UUID, body: Approval, ctx: Owner, store: StoreDep):
    """Record the owner's approval of a paid generation. Nothing is charged here."""
    if not body.confirm:
        raise HTTPException(422, "Confirm the amount to approve this spend.")
    state, rev = await _load(store, ctx, pid)
    est = pipeline.estimate(state)
    if not est.get("needs_approval"):
        raise HTTPException(409, "Nothing here needs an approval.")
    if est.get("usd") is None:
        raise HTTPException(409, "This provider has no known price yet, so it cannot be approved.")
    if body.provider != est["provider"] or body.usd < est["usd"]:
        raise HTTPException(409, "The approval must match the provider and cover the estimate.")
    if est["provider"] == acting.PROVIDER:
        await _spender(ctx, state)
        if body.usd > est["usd"] + 0.01:
            raise HTTPException(409, "Approve exactly the estimated amount.")
        # The ceiling is what was already spent plus this amount, so unused approvals never add up.
        state["actor"]["ceiling"] = round(state["cost"].get("spent_usd", 0) + est["usd"], 4)
    elif body.usd > state.get("budget_usd", 0):
        raise HTTPException(409, "The amount is above this project's budget.")
    state["approvals"].append({"provider": body.provider, "usd": body.usd, "by": ctx.user_id,
                               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "used": False})
    await store.save(ctx.org_id, ctx.user_id, state, rev)
    return {"approved": True}


async def _enqueue(pid: uuid.UUID, ctx: OrgContext, store, quality: str, only: set[str] | None) -> dict[str, Any]:
    state, rev = await _load(store, ctx, pid)
    await _spender(ctx, state)
    est = pipeline.estimate(state)
    if est.get("needs_approval"):
        raise HTTPException(402, {"message": "Approve the estimated cost before rendering.", "estimate": est})
    state["status"] = "queued"
    state.pop("problem", None)
    pipeline._event(state, f"Queued a {quality} render" + (f" of {', '.join(sorted(only))}" if only else "") + ".")
    try:
        await store.save(ctx.org_id, ctx.user_id, state, rev)
        await QUEUE.enqueue(Job(ctx.org_id, ctx.user_id, str(pid), quality, only), store)
    except Conflict:
        raise HTTPException(409, "The project changed. Reload and try again.") from None
    except RuntimeError:
        raise HTTPException(409, "This project is already in the render queue.") from None
    return {"queued": True, "position": QUEUE.position(str(pid))}


@router.post("/projects/{pid}/render", status_code=202)
async def render(pid: uuid.UUID, body: RenderRequest, request: Request, ctx: Owner, store: StoreDep):
    require_rate_limit(request, key_prefix="cinema_render", max_calls=6)
    return await _enqueue(pid, ctx, store, body.quality, None)


@router.post("/projects/{pid}/scenes/{scene_id}/regenerate", status_code=202)
async def regenerate(pid: uuid.UUID, scene_id: str, body: RenderRequest, request: Request, ctx: Owner, store: StoreDep):
    require_rate_limit(request, key_prefix="cinema_render", max_calls=6)
    if _busy(pid):
        raise HTTPException(409, "This project is already in the render queue.")
    state, rev = await _load(store, ctx, pid)
    try:
        pipeline.mark_for_regeneration(state, scene_id)
    except (KeyError, StopIteration):
        raise HTTPException(404, "Scene not found.") from None
    await store.save(ctx.org_id, ctx.user_id, state, rev)
    return await _enqueue(pid, ctx, store, body.quality, {scene_id})


@router.post("/projects/{pid}/cancel")
async def cancel(pid: uuid.UUID, ctx: Owner, store: StoreDep):
    await _load(store, ctx, pid)   # ownership
    return {"cancelled": QUEUE.cancel(str(pid))}


@router.get("/projects/{pid}/versions/{version}/video")
async def video(pid: uuid.UUID, version: int, ctx: Owner, store: StoreDep):
    data = await store.get_render(ctx.org_id, ctx.user_id, str(pid), version)
    if data is None:
        raise HTTPException(404, "Video not found.")
    return Response(data, media_type="video/mp4", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="flow-video-v{version}.mp4"'})


@router.get("/queue")
async def queue(ctx: Owner):
    return QUEUE.snapshot(ctx.org_id, ctx.user_id)


@router.get("/characters")
async def list_characters(ctx: Owner, store: StoreDep):
    return await store.list_characters(ctx.org_id, ctx.user_id)


@router.post("/characters", status_code=201)
async def save_character(body: CharacterIn, ctx: Owner, store: StoreDep):
    profile = build_character(body.model_dump(), 0)
    profile.pop("id", None)
    try:
        return await store.save_character(ctx.org_id, ctx.user_id, profile)
    except Conflict:
        raise HTTPException(409, "Character limit reached.") from None


@router.delete("/characters/{cid}", status_code=204)
async def delete_character(cid: uuid.UUID, ctx: Owner, store: StoreDep):
    if not await store.delete_character(ctx.org_id, ctx.user_id, str(cid)):
        raise HTTPException(404, "Character not found.")
    return Response(status_code=204)
