"""Flow Video Factory pipeline.

Idea → Script → Storyboard → Characters → Scenes → Motion → Voice → Editing
→ Quality Review → Export

State lives in Postgres, files under VIDEO_FACTORY_DIR/<org>/<user>/. A job
can stop anywhere (crash, cancel, provider outage, waiting for approval) and
`start_render` again continues from what is already done: scenes whose clip
exists and passes QA are reused, only the rest are rendered.

One service plays the production roles (director, cinematographer, editor,
quality reviewer, cost optimiser) as ordered steps — separate agents would
add calls and cost without adding capability for this workload.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException

from app.native_video import PIPELINE_VERSION as NATIVE_PIPELINE_VERSION
from app.video_factory import quality as qa
from app.video_factory import recordings, renderer
from app.video_factory.engines import ENGINE_VERSION
from app.video_factory.providers import (NoEligibleProvider, ProviderGateway, ProviderUnavailable,
                                         get_gateway, native_model_version)
from app.video_factory.storyboard import ASPECT_SIZES, Scene, Storyboard, scene_cache_key

log = logging.getLogger(__name__)

STAGES = ("idea", "script", "storyboard", "characters", "scenes", "motion", "voice",
          "editing", "quality_review", "export")
MAX_SCENE_ATTEMPTS = 3
MIN_PROMPT_ALIGNMENT = float(os.getenv("VIDEO_MIN_PROMPT_ALIGNMENT", "0.22"))
NATIVE_TIMEOUT_S = int(os.getenv("NATIVE_SCENE_TIMEOUT_S", "1800"))
_native_lock: asyncio.Semaphore | None = None


def _native_slot() -> asyncio.Semaphore:
    """One native render per process: two would not fit in a 7 GB host."""
    global _native_lock
    if _native_lock is None:
        _native_lock = asyncio.Semaphore(int(os.getenv("NATIVE_CONCURRENCY", "1")))
    return _native_lock
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_PROJECT_RECORDINGS = 40
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def default_root() -> Path:
    from app.core.config import WORKSPACES
    return Path(os.getenv("VIDEO_FACTORY_DIR") or (Path(WORKSPACES) / "video_factory"))


class JobCancelled(Exception):
    pass


class NativeCrash(RuntimeError):
    """An engine error that retrying with another seed would only repeat."""


class AwaitingApproval(Exception):
    def __init__(self, approval_id: str, amount: float):
        self.approval_id, self.amount = approval_id, amount
        super().__init__(f"approval {approval_id} needed for ${amount:.2f}")


@dataclass
class Owner:
    org_id: uuid.UUID
    user_id: uuid.UUID


FaultHook = Callable[[str, str, int], None]   # (stage, scene_id, attempt) → may raise


class VideoFactory:
    def __init__(self, pool, *, root: Path | None = None, gateway: ProviderGateway | None = None,
                 fault_hook: FaultHook | None = None):
        self.pool = pool
        self.root = Path(root or default_root())
        self.gateway = gateway or get_gateway()
        self.fault_hook = fault_hook

    # ── paths ────────────────────────────────────────────────────────────────
    def _owner_dir(self, owner: Owner) -> Path:
        return self.root / str(owner.org_id) / str(owner.user_id)

    def _project_dir(self, owner: Owner, project_id: uuid.UUID) -> Path:
        return self._owner_dir(owner) / "projects" / str(project_id)

    def _asset_path(self, owner: Owner, kind: str, file_name: str) -> Path:
        return self._owner_dir(owner) / f"{kind}s" / file_name

    def _cache_dir(self, owner: Owner) -> Path:
        return self._owner_dir(owner) / "cache"

    # ── projects ─────────────────────────────────────────────────────────────
    async def create_project(self, owner: Owner, *, title: str, idea: str = "", format: str = "cinematic",
                             aspect: str = "9:16", language: str = "ar", budget_usd: float = 0.0) -> dict:
        pid = uuid.uuid4()
        async with self.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO video_projects (id, organization_id, user_id, title, idea, format,
                   aspect, language, budget_usd) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                pid, owner.org_id, owner.user_id, title, idea, format, aspect, language,
                Decimal(str(budget_usd)))
        return await self.get_project(owner, pid)

    async def _project_row(self, conn, owner: Owner, pid: uuid.UUID, *, lock: bool = False):
        row = await conn.fetchrow(
            "SELECT * FROM video_projects WHERE id=$1 AND organization_id=$2 AND user_id=$3" +
            (" FOR UPDATE" if lock else ""),
            pid, owner.org_id, owner.user_id)
        if not row:
            raise HTTPException(404, "Video project not found")
        return row

    async def get_project(self, owner: Owner, pid: uuid.UUID) -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                row = await self._project_row(conn, owner, pid)
                scenes = await conn.fetch(
                    "SELECT scene_id, position, status, provider_id, attempts, qa, cost_usd, last_error, "
                    "clip_file IS NOT NULL AS has_clip FROM video_scenes WHERE project_id=$1 ORDER BY position", pid)
                jobs = await conn.fetch(
                    "SELECT id, status, stage, quality, error, created_at, finished_at, log "
                    "FROM video_jobs WHERE project_id=$1 ORDER BY created_at DESC LIMIT 10", pid)
                versions = await conn.fetch(
                    "SELECT id, version, seconds, bytes, quality, cost_usd, sha256, created_at, report "
                    "FROM video_versions WHERE project_id=$1 ORDER BY version DESC", pid)
                approvals = await conn.fetch(
                    "SELECT id, kind, amount_usd, detail, status, created_at FROM video_approvals "
                    "WHERE project_id=$1 ORDER BY created_at DESC LIMIT 10", pid)
                voices = await self._recording_rows(conn, owner, pid)
        result = _project_dict(row, scenes, jobs, versions, approvals)
        result["voice_recordings"] = self._recording_metadata(row, voices)
        return result

    async def list_projects(self, owner: Owner) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT id, title, format, aspect, stage, status, budget_usd, spent_usd, updated_at,
                          (SELECT COUNT(*) FROM video_versions v WHERE v.project_id=p.id) AS versions
                   FROM video_projects p WHERE organization_id=$1 AND user_id=$2
                   ORDER BY updated_at DESC LIMIT 100""", owner.org_id, owner.user_id)
        return [_jsonable(dict(r)) for r in rows]

    async def set_storyboard(self, owner: Owner, pid: uuid.UUID, board: Storyboard) -> dict:
        """Script + Storyboard stages. Scenes whose rendered inputs did not change keep their clips."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await self._project_row(conn, owner, pid, lock=True)
                await self._ensure_no_active_job(conn, pid)
                voices = await self._recording_rows(conn, owner, pid)
                # Validate unchanged active recordings against edited transitions.
                self._effective_voice_board(board, voices)
                # Narration edits or deleted scenes must not auto-attach old speech.
                for voice in voices:
                    scene = next((s for s in board.scenes if s.id == voice["scene_id"]), None)
                    if scene is None or voice["narration_sha"] != recordings.narration_hash(scene.narration):
                        await conn.execute("UPDATE video_voice_recordings SET enabled=FALSE WHERE project_id=$1 "
                                           "AND scene_id=$2 AND organization_id=$3 AND user_id=$4",
                                           pid, voice["scene_id"], owner.org_id, owner.user_id)
                old = json.loads(row["storyboard"]) if row["storyboard"] else None
                old_scenes = {s["id"]: s for s in (old or {}).get("scenes", [])}
                await conn.execute(
                    """UPDATE video_projects SET storyboard=$2::jsonb, storyboard_rev=storyboard_rev+1,
                       title=$3, language=$4, format=$5, aspect=$6, stage='storyboard',
                       status='draft', updated_at=NOW() WHERE id=$1""",
                    pid, board.model_dump_json(), board.title, board.language, board.format, board.aspect)
                keep = [s.id for s in board.scenes]
                await conn.execute("DELETE FROM video_scenes WHERE project_id=$1 AND NOT (scene_id = ANY($2))",
                                   pid, keep)
                for pos, scene in enumerate(board.scenes):
                    changed = old_scenes.get(scene.id) != scene.model_dump()
                    await conn.execute(
                        """INSERT INTO video_scenes (project_id, organization_id, scene_id, position)
                           VALUES ($1,$2,$3,$4)
                           ON CONFLICT (project_id, scene_id) DO UPDATE SET position=EXCLUDED.position,
                             status = CASE WHEN $5 THEN 'pending' ELSE video_scenes.status END,
                             attempts = CASE WHEN $5 THEN 0 ELSE video_scenes.attempts END,
                             updated_at=NOW()""",
                        pid, owner.org_id, scene.id, pos, changed)
        return await self.get_project(owner, pid)

    # ── private voice library ────────────────────────────────────────────────
    async def _recording_rows(self, conn, owner: Owner, pid: uuid.UUID, *, audio: bool = False):
        return await conn.fetch(
            "SELECT scene_id, narration_sha, duration_ms, enabled, updated_at" + (", audio" if audio else "") +
            " FROM video_voice_recordings WHERE project_id=$1 AND organization_id=$2 AND user_id=$3",
            pid, owner.org_id, owner.user_id)

    @staticmethod
    def _active_recordings(board: Storyboard, rows) -> dict:
        by_id = {r["scene_id"]: r for r in rows if r["enabled"]}
        return {s.id: by_id[s.id] for s in board.scenes if s.narration.strip() and s.id in by_id
                and by_id[s.id]["narration_sha"] == recordings.narration_hash(s.narration)}

    @classmethod
    def _effective_voice_board(cls, board: Storyboard, rows) -> Storyboard:
        active = cls._active_recordings(board, rows)
        try:
            return recordings.effective_board(board, {sid: r["duration_ms"] for sid, r in active.items()})
        except recordings.RecordingError as exc:
            raise HTTPException(exc.status, str(exc)) from None

    @classmethod
    def _recording_metadata(cls, row, rows) -> list[dict]:
        if not row["storyboard"]:
            return []
        board = Storyboard.model_validate_json(row["storyboard"])
        active = cls._active_recordings(board, rows)
        effective = cls._effective_voice_board(board, rows)
        by_id = {r["scene_id"]: r for r in rows}
        attached = [{"scene_id": s.id, "duration_ms": by_id[s.id]["duration_ms"], "enabled": s.id in active,
                 "can_enable": bool(s.narration.strip()) and by_id[s.id]["narration_sha"] == recordings.narration_hash(s.narration),
                 "effective_seconds": s.seconds, "updated_at": by_id[s.id]["updated_at"].isoformat()}
                for s in effective.scenes if s.id in by_id]
        visible = {s.id for s in board.scenes if s.narration.strip()}
        return [v for v in attached if v["scene_id"] in visible] + [
            {"scene_id": r["scene_id"], "duration_ms": r["duration_ms"], "enabled": False, "can_enable": False,
             "effective_seconds": None, "updated_at": r["updated_at"].isoformat()}
            for r in rows if r["scene_id"] not in visible]

    @staticmethod
    def _recording_board(row, revision: int) -> Storyboard:
        if not row["storyboard"]:
            raise HTTPException(409, "Write the storyboard first")
        if row["storyboard_rev"] != revision:
            raise HTTPException(409, "Storyboard changed; reload before editing recordings")
        return Storyboard.model_validate_json(row["storyboard"])

    async def upload_recordings(self, owner: Owner, pid: uuid.UUID, *, data: bytes,
                                revision: int, scene_id: str | None = None) -> dict:
        async with self.pool.acquire() as conn:
            row = await self._project_row(conn, owner, pid)
            board = self._recording_board(row, revision)
            await self._ensure_no_active_job(conn, pid)
        targets = [(i, s) for i, s in enumerate(board.scenes) if s.narration.strip()
                   and (scene_id is None or scene_id == s.id)]
        if not targets:
            raise HTTPException(404 if scene_id is not None else 409, "No spoken line to record")
        try:
            pieces = await asyncio.to_thread(recordings.prepare_recordings, data, expected=len(targets), split=scene_id is None)
            for (i, _), piece in zip(targets, pieces):
                recordings.effective_seconds(board, i, piece.duration_ms)
        except recordings.RecordingError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                current = await self._project_row(conn, owner, pid, lock=True)
                self._recording_board(current, revision)
                await self._ensure_no_active_job(conn, pid)
                existing = {v["scene_id"] for v in await self._recording_rows(conn, owner, pid)}
                if len(existing | {s.id for _, s in targets}) > MAX_PROJECT_RECORDINGS:
                    raise HTTPException(409, "Private library is full; remove an unused recording first")
                for (_, scene), piece in zip(targets, pieces):
                    await conn.execute(
                        """INSERT INTO video_voice_recordings(project_id, organization_id, user_id, scene_id,
                           narration_sha, audio, duration_ms) VALUES ($1,$2,$3,$4,$5,$6,$7)
                           ON CONFLICT (project_id, scene_id) DO UPDATE SET narration_sha=EXCLUDED.narration_sha,
                           audio=EXCLUDED.audio, duration_ms=EXCLUDED.duration_ms, enabled=TRUE, updated_at=NOW()
                           WHERE video_voice_recordings.organization_id=$2 AND video_voice_recordings.user_id=$3""",
                        pid, owner.org_id, owner.user_id, scene.id, recordings.narration_hash(scene.narration),
                        piece.wav, piece.duration_ms)
                await self._recording_changed(conn, pid)
        return await self.get_project(owner, pid)

    async def delete_recording(self, owner: Owner, pid: uuid.UUID, scene_id: str, *, revision: int) -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await self._project_row(conn, owner, pid, lock=True)
                self._recording_board(row, revision)
                await self._ensure_no_active_job(conn, pid)
                deleted = await conn.execute("DELETE FROM video_voice_recordings WHERE project_id=$1 "
                                             "AND organization_id=$2 AND user_id=$3 AND scene_id=$4",
                                             pid, owner.org_id, owner.user_id, scene_id)
                if not deleted.endswith("1"):
                    raise HTTPException(404, "Recording not found")
                await self._recording_changed(conn, pid)
        return await self.get_project(owner, pid)

    async def set_recording_enabled(self, owner: Owner, pid: uuid.UUID, scene_id: str, *,
                                    revision: int, enabled: bool) -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await self._project_row(conn, owner, pid, lock=True)
                board = self._recording_board(row, revision)
                await self._ensure_no_active_job(conn, pid)
                voice = next((v for v in await self._recording_rows(conn, owner, pid) if v["scene_id"] == scene_id), None)
                if voice is None:
                    raise HTTPException(404, "Recording not found")
                if enabled:
                    scene = next((s for s in board.scenes if s.id == scene_id and s.narration.strip()), None)
                    if scene is None or voice["narration_sha"] != recordings.narration_hash(scene.narration):
                        raise HTTPException(409, "Narration changed; upload a new recording")
                    self._effective_voice_board(board, [{**dict(voice), "enabled": True}])
                await conn.execute("UPDATE video_voice_recordings SET enabled=$4, updated_at=NOW() "
                                   "WHERE project_id=$1 AND organization_id=$2 AND user_id=$3 AND scene_id=$5",
                                   pid, owner.org_id, owner.user_id, enabled, scene_id)
                await self._recording_changed(conn, pid)
        return await self.get_project(owner, pid)

    async def _recording_changed(self, conn, pid: uuid.UUID) -> None:
        await conn.execute("UPDATE video_projects SET storyboard_rev=storyboard_rev+1, stage='storyboard', "
                           "status='draft', last_error=NULL, updated_at=NOW() WHERE id=$1", pid)

    async def recording_audio(self, owner: Owner, pid: uuid.UUID, scene_id: str) -> bytes:
        async with self.pool.acquire() as conn:
            await self._project_row(conn, owner, pid)
            audio = await conn.fetchval("SELECT audio FROM video_voice_recordings WHERE project_id=$1 "
                                        "AND organization_id=$2 AND user_id=$3 AND scene_id=$4",
                                        pid, owner.org_id, owner.user_id, scene_id)
        if audio is None:
            raise HTTPException(404, "Recording not found")
        return audio

    async def generate_script(self, owner: Owner, pid: uuid.UUID, *, scenes: int = 5,
                              seconds: float = 30.0) -> dict:
        """Scriptwriter step: ask the configured AI provider for a storyboard from the idea.

        Plates must already exist in the user's Scene Library; the model may only
        reference those names. Raises 503 when no AI provider is configured.
        """
        from app.ai.models import CompletionRequest, Message
        from app.core.ai.inference.engine import InferenceEngine
        async with self.pool.acquire() as conn:
            row = await self._project_row(conn, owner, pid)
            plates = [r["name"] for r in await conn.fetch(
                "SELECT name FROM video_assets WHERE organization_id=$1 AND user_id=$2 AND kind='plate'",
                owner.org_id, owner.user_id)]
            chars = [r["name"] for r in await conn.fetch(
                "SELECT name FROM video_assets WHERE organization_id=$1 AND user_id=$2 AND kind='character'",
                owner.org_id, owner.user_id)]
        if not plates:
            raise HTTPException(409, "Add at least one background plate to the Scene Library first")
        schema_hint = json.dumps(Storyboard.model_json_schema())[:6000]
        prompt = (f"Idea: {row['idea'] or row['title']}\nLanguage: {row['language']}\n"
                  f"Format: {row['format']}, aspect {row['aspect']}.\n"
                  f"Write an ORIGINAL storyboard of {scenes} connected scenes totalling about "
                  f"{seconds:.0f} seconds. Use only these plate names: {plates}. "
                  f"Use only these character ids: {chars}. Return JSON only, matching this schema:\n"
                  f"{schema_hint}")
        req = CompletionRequest(messages=[Message(role="user", content=prompt)], max_tokens=4000,
                                temperature=0.8, system="You are a film director and scriptwriter. "
                                "Never copy existing works, characters or brands.")
        try:
            resp = await InferenceEngine(pool=self.pool).complete(
                req, user_id=str(owner.user_id), org_id=str(owner.org_id), auto_tools=False)
        except RuntimeError as exc:
            raise HTTPException(503, f"No AI provider available for script writing: {exc}") from None
        raw = resp.content.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        try:
            board = Storyboard.model_validate_json(raw)
        except Exception as exc:
            raise HTTPException(502, f"AI returned an invalid storyboard: {str(exc)[:300]}") from None
        bad = [s.plate for s in board.scenes if s.plate and s.plate not in plates]
        bad += [c for c in board.character_ids() if c not in chars]
        if bad:
            raise HTTPException(502, f"AI referenced unknown assets: {sorted(set(bad))}")
        async with self.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO video_cost_ledger (project_id, organization_id, provider_id, item, cost_usd)
                   VALUES ($1,$2,$3,'script',$4)""",
                pid, owner.org_id, resp.usage.provider or "ai", Decimal(str(resp.usage.cost_usd or 0)))
            await conn.execute("UPDATE video_projects SET spent_usd=spent_usd+$2 WHERE id=$1",
                               pid, Decimal(str(resp.usage.cost_usd or 0)))
        return await self.set_storyboard(owner, pid, board)

    # ── asset libraries (characters, plates) ─────────────────────────────────
    async def add_asset(self, owner: Owner, *, kind: str, name: str, data: bytes,
                        description: str = "") -> dict:
        if kind not in ("character", "plate"):
            raise HTTPException(400, "kind must be character or plate")
        if not data or len(data) > MAX_ASSET_BYTES:
            raise HTTPException(413, "Asset must be 1 byte to 8 MB")
        is_png = data.startswith(PNG_MAGIC)
        if not (is_png or data.startswith(JPEG_MAGIC)):
            raise HTTPException(415, "Only PNG or JPEG images are accepted")
        if kind == "character" and not is_png:
            raise HTTPException(415, "Characters must be PNG with transparency")
        sha = hashlib.sha256(data).hexdigest()
        file_name = f"{sha[:24]}.{'png' if is_png else 'jpg'}"
        path = self._asset_path(owner, kind, file_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, data)
        aid = uuid.uuid4()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """INSERT INTO video_assets (id, organization_id, user_id, kind, name, description,
                   file_name, sha256, bytes) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                   ON CONFLICT (organization_id, user_id, kind, name) DO UPDATE SET
                     description=EXCLUDED.description, file_name=EXCLUDED.file_name,
                     sha256=EXCLUDED.sha256, bytes=EXCLUDED.bytes, created_at=NOW()
                   RETURNING id, kind, name, description, sha256, bytes, created_at""",
                aid, owner.org_id, owner.user_id, kind, name, description, file_name, sha, len(data))
        return _jsonable(dict(row))

    async def create_character(self, owner: Owner, *, name: str, prompt: str, seed: int = 0) -> dict:
        """Character Engine: draw an original character reference with the native engine
        and add it to the Character Library (usable as identity in generated scenes)."""
        rec = self.gateway.get("flow_native")
        if rec is None or rec.status != "ready":
            raise HTTPException(409, "Native generation is not enabled on this server"
                                     + (f": {rec.status_detail}" if rec else ""))
        work = self._owner_dir(owner) / "tmp" / f"char-{uuid.uuid4().hex[:8]}"
        work.mkdir(parents=True, exist_ok=True)
        out = work / "ref.png"
        (work / "job.json").write_text(json.dumps({"prompt": prompt, "out": str(out), "seed": seed}))
        try:
            async with _native_slot():
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "app.native_video.worker", "character-ref", str(work / "job.json"),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                try:
                    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=NATIVE_TIMEOUT_S)
                except asyncio.TimeoutError:
                    proc.kill()
                    raise HTTPException(504, "Character generation timed out") from None
            if proc.returncode != 0 or not out.is_file():
                raise HTTPException(502, "Character generation failed")
            facts = json.loads([ln for ln in stdout.decode().splitlines() if ln.startswith("{")][-1])
            asset = await self.add_asset(owner, kind="character", name=name, data=out.read_bytes(),
                                         description=f"Generated: {prompt[:300]}")
            return {**asset, "generate_s": facts.get("generate_s")}
        finally:
            await asyncio.to_thread(shutil.rmtree, work, True)

    async def list_assets(self, owner: Owner, kind: str | None = None) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT id, kind, name, description, sha256, bytes, created_at FROM video_assets
                   WHERE organization_id=$1 AND user_id=$2 AND ($3::text IS NULL OR kind=$3)
                   ORDER BY kind, name""", owner.org_id, owner.user_id, kind)
        return [_jsonable(dict(r)) for r in rows]

    async def asset_file(self, owner: Owner, asset_id: uuid.UUID) -> Path:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT kind, file_name FROM video_assets WHERE id=$1 AND organization_id=$2 AND user_id=$3",
                asset_id, owner.org_id, owner.user_id)
        if not row:
            raise HTTPException(404, "Asset not found")
        return self._asset_path(owner, row["kind"], row["file_name"])

    async def _asset_map(self, conn, owner: Owner, kind: str) -> dict[str, tuple[Path, str]]:
        rows = await conn.fetch(
            "SELECT name, file_name, sha256 FROM video_assets WHERE organization_id=$1 AND user_id=$2 AND kind=$3",
            owner.org_id, owner.user_id, kind)
        return {r["name"]: (self._asset_path(owner, kind, r["file_name"]), r["sha256"]) for r in rows}

    # ── jobs ─────────────────────────────────────────────────────────────────
    async def _ensure_no_active_job(self, conn, pid: uuid.UUID) -> None:
        if await conn.fetchval("SELECT 1 FROM video_jobs WHERE project_id=$1 AND status IN ('queued','running')", pid):
            raise HTTPException(409, "A render is already running for this project")

    async def start_render(self, owner: Owner, pid: uuid.UUID, *, quality: str = "final") -> uuid.UUID:
        if quality not in ("preview", "final"):
            raise HTTPException(400, "quality must be preview or final")
        jid = uuid.uuid4()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await self._project_row(conn, owner, pid, lock=True)
                if not row["storyboard"]:
                    raise HTTPException(409, "Write the storyboard first")
                await self._ensure_no_active_job(conn, pid)
                try:
                    await conn.execute(
                        """INSERT INTO video_jobs (id, project_id, organization_id, user_id, quality)
                           VALUES ($1,$2,$3,$4,$5)""", jid, pid, owner.org_id, owner.user_id, quality)
                except Exception as exc:  # unique partial index → already running
                    if "video_jobs_one_active" in str(exc):
                        raise HTTPException(409, "A render is already running for this project") from None
                    raise
                await conn.execute("UPDATE video_projects SET status='queued', last_error=NULL, updated_at=NOW() "
                                   "WHERE id=$1", pid)
        return jid

    async def cancel(self, owner: Owner, pid: uuid.UUID) -> bool:
        async with self.pool.acquire() as conn:
            await self._project_row(conn, owner, pid)
            res = await conn.execute(
                "UPDATE video_jobs SET cancel_requested=TRUE WHERE project_id=$1 AND status IN ('queued','running')", pid)
        return res.endswith("1")

    async def invalidate_scene(self, owner: Owner, pid: uuid.UUID, scene_id: str) -> None:
        """Edit one scene: only it is re-rendered on the next run."""
        async with self.pool.acquire() as conn:
            await self._project_row(conn, owner, pid)
            await self._ensure_no_active_job(conn, pid)
            res = await conn.execute(
                "UPDATE video_scenes SET status='pending', attempts=0, clip_file=NULL, cache_key=NULL, "
                "qa=NULL, last_error=NULL, updated_at=NOW() WHERE project_id=$1 AND scene_id=$2", pid, scene_id)
        if not res.endswith("1"):
            raise HTTPException(404, "Scene not found")

    async def decide_approval(self, owner: Owner, pid: uuid.UUID, approval_id: uuid.UUID, approve: bool) -> dict:
        async with self.pool.acquire() as conn:
            await self._project_row(conn, owner, pid)
            row = await conn.fetchrow(
                """UPDATE video_approvals SET status=$3, decided_by=$4, decided_at=NOW()
                   WHERE id=$1 AND project_id=$2 AND status='pending' RETURNING id, status, amount_usd""",
                approval_id, pid, "approved" if approve else "rejected", owner.user_id)
        if not row:
            raise HTTPException(404, "Pending approval not found")
        return _jsonable(dict(row))

    async def _log(self, conn, jid: uuid.UUID, msg: str, **data: Any) -> None:
        entry = {"msg": msg, **data}
        await conn.execute("UPDATE video_jobs SET log = log || $2::jsonb WHERE id=$1", jid, json.dumps([entry]))

    async def _stage(self, jid: uuid.UUID, pid: uuid.UUID, stage: str) -> None:
        async with self.pool.acquire() as conn:
            if await conn.fetchval("SELECT cancel_requested FROM video_jobs WHERE id=$1", jid):
                raise JobCancelled()
            await conn.execute("UPDATE video_jobs SET stage=$2 WHERE id=$1", jid, stage)
            await conn.execute("UPDATE video_projects SET stage=$2, updated_at=NOW() WHERE id=$1", pid, stage)

    async def run_job(self, owner: Owner, jid: uuid.UUID) -> dict:
        """Execute a queued job to completion, approval wait, cancel or failure."""
        async with self.pool.acquire() as conn:
            # Atomic claim: with several workers polling, exactly one wins each job.
            job = await conn.fetchrow(
                """UPDATE video_jobs SET status='running', started_at=NOW()
                   WHERE id=$1 AND organization_id=$2 AND user_id=$3 AND status='queued' RETURNING *""",
                jid, owner.org_id, owner.user_id)
            if not job:
                raise HTTPException(409, "Job is not queued")
            await conn.execute("UPDATE video_projects SET status='rendering' WHERE id=$1", job["project_id"])
        pid = job["project_id"]
        try:
            result = await self._produce(owner, pid, jid, job["quality"])
            final_status, err, pstatus = "succeeded", None, "ready"
        except AwaitingApproval as exc:
            result = {"awaiting_approval": exc.approval_id, "amount_usd": exc.amount}
            final_status, err, pstatus = "awaiting_approval", str(exc), "awaiting_approval"
        except JobCancelled:
            result, final_status, err, pstatus = {}, "cancelled", "cancelled by user", "draft"
        except Exception as exc:  # recorded, never swallowed silently
            log.exception("video job %s failed", jid)
            result, final_status, err, pstatus = {}, "failed", str(exc)[:1000], "failed"
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE video_jobs SET status=$2, error=$3, finished_at=NOW() WHERE id=$1",
                               jid, final_status, err)
            await conn.execute("UPDATE video_projects SET status=$2, last_error=$3, updated_at=NOW() WHERE id=$1",
                               pid, pstatus, err)
        return {"job_id": str(jid), "status": final_status, "error": err, **result}

    # ── queue workers ────────────────────────────────────────────────────────
    async def next_queued(self) -> tuple[Owner, uuid.UUID] | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT id, organization_id, user_id FROM video_jobs "
                                      "WHERE status='queued' ORDER BY created_at LIMIT 1")
        return (Owner(row["organization_id"], row["user_id"]), row["id"]) if row else None

    async def recover_stale(self, older_than_s: int) -> int:
        """Jobs left 'running' by a worker that died: fail them so the project can resume."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """UPDATE video_jobs SET status='failed', finished_at=NOW(),
                          error='worker stopped during this render; render again to resume'
                   WHERE status='running' AND started_at < NOW() - make_interval(secs => $1)
                   RETURNING project_id""", older_than_s)
            for r in rows:
                await conn.execute("UPDATE video_projects SET status='failed', last_error=$2 WHERE id=$1",
                                   r["project_id"], "worker stopped during this render; render again to resume")
        return len(rows)

    # ── production ───────────────────────────────────────────────────────────
    async def _produce(self, owner: Owner, pid: uuid.UUID, jid: uuid.UUID, quality: str) -> dict:
        async with self.pool.acquire() as conn:
            prow = await self._project_row(conn, owner, pid)
            board = Storyboard.model_validate_json(prow["storyboard"])
            voice_rows = await self._recording_rows(conn, owner, pid, audio=True)
            recorded = self._active_recordings(board, voice_rows)
            board = self._effective_voice_board(board, voice_rows)
            chars = await self._asset_map(conn, owner, "character")
            plates = await self._asset_map(conn, owner, "plate")
        size = ASPECT_SIZES[quality][board.aspect]
        async with self.pool.acquire() as conn:
            # Scene status describes this run; finished clips are found again via the cache.
            await conn.execute("UPDATE video_scenes SET status='queued', updated_at=NOW() WHERE project_id=$1", pid)
        work = self._project_dir(owner, pid) / quality
        work.mkdir(parents=True, exist_ok=True)

        # Characters: every referenced character/plate must be in the library.
        await self._stage(jid, pid, "characters")
        missing = sorted({c for c in board.character_ids() if c not in chars} |
                         {s.plate for s in board.scenes if s.plate and s.plate not in plates})
        if missing:
            raise RuntimeError(f"Missing library assets: {missing}")

        # Scenes + Motion (camera/character motion is part of each scene render).
        await self._stage(jid, pid, "scenes")
        clips, continuity, scene_costs = [], [], Decimal("0")
        for scene in board.scenes:
            clip, cost = await self._ensure_scene(owner, pid, jid, scene, board, size, quality,
                                                  chars, plates, work)
            clips.append(clip)
            scene_costs += cost
            continuity.append({"id": scene.id, "assets": {c.character_id: chars[c.character_id][1]
                                                          for c in scene.characters}})
        await self._stage(jid, pid, "motion")

        # Voice
        await self._stage(jid, pid, "voice")
        voices: dict[str, Path] = {}
        generated = [s for s in board.scenes if s.narration.strip() and s.id not in recorded]
        if generated:
            if not renderer.tts_available():
                raise RuntimeError("Narration needs a voice engine (espeak-ng or a Piper voice) on the server")
        fits = {}
        # Recordings are durable in PostgreSQL; only temporary PCM copies are
        # materialized for FFmpeg, with no text-to-speech or tempo changes.
        with tempfile.TemporaryDirectory(prefix="recorded-", dir=work) as directory:
            for i, scene in enumerate(board.scenes):
                if scene.id in recorded:
                    record = recorded[scene.id]
                    path = Path(directory) / f"{scene.id}.wav"
                    await asyncio.to_thread(path.write_bytes, record["audio"])
                    voices[scene.id] = path
                    fits[scene.id] = {"seconds": record["duration_ms"] / 1000, "tempo": 1.0, "source": "recorded"}
                elif scene.narration.strip():
                    voices[scene.id], fits[scene.id] = await self._voice(
                        owner, scene, board.language, renderer.narration_slot(board, i), work)
                    fits[scene.id]["source"] = "generated"
            if fits:
                async with self.pool.acquire() as conn:
                    await self._log(conn, jid, "voices ready", fit=fits)
            # Editing
            await self._stage(jid, pid, "editing")
            soundtrack = await asyncio.to_thread(renderer.mix_soundtrack, board, voices, work / "soundtrack.wav")
        captions = await asyncio.to_thread(renderer.write_captions, board, size, work / "captions.ass")
        out = work / f"export-{jid.hex[:8]}.mp4"
        credits = sorted({c for c in (renderer.voice_engine(board.language)[2],) if c and generated})
        if any(s.mode == "t2v" for s in board.scenes):
            credits.append("Generated with open models: AnimateDiff-Lightning, DreamShaper 8 (CreativeML OpenRAIL-M)")
        await asyncio.to_thread(renderer.compose, board, clips, soundtrack, out, size=size, captions=captions,
                                fonts_dir=os.getenv("VIDEO_FACTORY_FONTS_DIR"), credits=credits)

        # Quality review
        await self._stage(jid, pid, "quality_review")
        report = {
            "audio": await asyncio.to_thread(qa.check_audio, soundtrack),
            "export": await asyncio.to_thread(qa.check_export, out, seconds=board.total_seconds(), size=size),
            "continuity": qa.check_continuity(continuity, {k: v[1] for k, v in chars.items()}),
        }
        failed = {k: v["problems"] for k, v in report.items() if not v["ok"]}
        report["credits"] = credits
        report["voice_engine"] = ("mixed" if recorded and generated else "recorded" if recorded else
                                  renderer.voice_engine(board.language)[0] if generated else None)
        report["voice_sources"] = fits
        if failed:
            raise RuntimeError(f"Quality review failed: {failed}")

        # Export (versioned)
        await self._stage(jid, pid, "export")
        sha = await asyncio.to_thread(_sha256_file, out)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                ver = await conn.fetchval("SELECT COALESCE(MAX(version),0)+1 FROM video_versions WHERE project_id=$1", pid)
                final_name = f"v{ver}-{quality}.mp4"
                await asyncio.to_thread(shutil.move, str(out), str(work.parent / final_name))
                await asyncio.to_thread(renderer.write_vtt, board, work.parent / final_name.replace(".mp4", ".vtt"))
                vid = uuid.uuid4()
                await conn.execute(
                    """INSERT INTO video_versions (id, project_id, organization_id, version, file_name, sha256,
                       seconds, bytes, quality, cost_usd, report) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb)""",
                    vid, pid, owner.org_id, ver, final_name, sha, Decimal(str(report["export"]["duration"])),
                    report["export"]["bytes"], quality, scene_costs, json.dumps(report))
                await self._log(conn, jid, "exported", version=ver, sha256=sha)
        return {"version": ver, "version_id": str(vid), "sha256": sha, "cost_usd": float(scene_costs),
                "seconds": report["export"]["duration"], "report": report}

    async def _voice(self, owner: Owner, scene: Scene, language: str, slot: float,
                     work: Path) -> tuple[Path, dict]:
        """Narration from the voice cache, fitted to this scene's slot (copy per job)."""
        engine = renderer.voice_engine(language)[0]
        key = hashlib.sha256(f"{engine}|{language}|{scene.narration}".encode()).hexdigest()[:32]
        raw = self._cache_dir(owner) / f"voice-{key}.wav"
        if not raw.is_file():
            raw.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(renderer.synthesize_voice, scene.narration, language=language, out=raw)
        fitted = work / f"voice-{scene.id}.wav"
        await asyncio.to_thread(shutil.copyfile, raw, fitted)
        fit = await asyncio.to_thread(renderer.fit_voice, fitted, slot)
        return fitted, fit

    async def _ensure_scene(self, owner, pid, jid, scene: Scene, board: Storyboard, size, quality,
                            chars, plates, work: Path) -> tuple[Path, Decimal]:
        async with self.pool.acquire() as conn:
            srow = await conn.fetchrow("SELECT * FROM video_scenes WHERE project_id=$1 AND scene_id=$2",
                                       pid, scene.id)
            prow = await conn.fetchrow("SELECT budget_usd, spent_usd FROM video_projects WHERE id=$1", pid)
        asset_hashes = {f"char:{c.character_id}": chars[c.character_id][1] for c in scene.characters}
        if scene.plate:
            asset_hashes["plate"] = plates[scene.plate][1]
        exclude: set[str] = set()
        attempts = srow["attempts"] if srow else 0   # lifetime total, for the record
        tries = 0                                    # this job's tries (the retry limit)
        while True:
            if tries >= MAX_SCENE_ATTEMPTS:
                raise RuntimeError(f"Scene {scene.id} failed {tries} times in this run; "
                                   "edit it or try again later")
            async with self.pool.acquire() as conn:
                if await conn.fetchval("SELECT cancel_requested FROM video_jobs WHERE id=$1", jid):
                    raise JobCancelled()
            budget_left = float(prow["budget_usd"] - prow["spent_usd"])
            try:
                provider, rejected = self.gateway.select(needs=scene.needs, seconds=scene.seconds,
                                                         quality=quality, budget_left_usd=budget_left,
                                                         exclude=exclude)
            except NoEligibleProvider as exc:
                raise RuntimeError(str(exc)) from None
            engine = ENGINE_VERSION + (f"+native:{native_model_version()}:{NATIVE_PIPELINE_VERSION}"
                                      if provider.id == "flow_native" else "")
            key = scene_cache_key(scene, provider_id=provider.id, quality=quality, aspect=board.aspect,
                                  asset_hashes=asset_hashes, engine_version=engine)
            cached = self._cache_dir(owner) / f"scene-{key[:40]}.mp4"
            # Reuse: this project's clip, or any identical render in the user's cache.
            if cached.is_file():
                check = await asyncio.to_thread(qa.check_clip, cached, seconds=scene.seconds, size=size)
                prev = json.loads(srow["qa"]) if srow and srow["qa"] and srow["cache_key"] == key else {}
                if isinstance(prev, dict) and prev.get("native"):
                    check["native"] = prev["native"]     # keep the measurements of the render being reused
                if check["ok"]:
                    await self._record_scene(pid, owner, jid, scene, provider.id, key, cached, check,
                                             Decimal("0"), item="cache_hit", attempts=attempts)
                    return cached, Decimal("0")
            cost = Decimal(str(round((provider.cost_per_second_usd or 0) * scene.seconds, 4)))
            if cost > 0:
                await self._require_spend_approval(owner, pid, jid, scene, provider.id, cost)
            attempts += 1
            tries += 1
            async with self.pool.acquire() as conn:
                await conn.execute(
                    "UPDATE video_scenes SET status='rendering', provider_id=$3, attempts=$4, updated_at=NOW() "
                    "WHERE project_id=$1 AND scene_id=$2", pid, scene.id, provider.id, attempts)
                await self._log(conn, jid, "render scene", scene=scene.id, provider=provider.id,
                                attempt=attempts, rejected=rejected)
            tmp = work / f"{scene.id}.tmp.mp4"
            try:
                if self.fault_hook:
                    self.fault_hook("scene", scene.id, tries)
                native = await self._render_with(provider.id, scene, plates, chars, tmp, size, tries=tries)
                check = await asyncio.to_thread(qa.check_clip, tmp, seconds=scene.seconds, size=size)
                if native:
                    check["native"] = native
                    align = native.get("prompt_alignment")
                    if align is not None and align < MIN_PROMPT_ALIGNMENT:
                        check["ok"] = False
                        check["problems"].append(f"prompt alignment {align:.3f} < {MIN_PROMPT_ALIGNMENT}")
                if not check["ok"]:
                    raise renderer.RenderError("QA: " + "; ".join(check["problems"]))
            except ProviderUnavailable as exc:
                self.gateway.mark_unhealthy(provider.id, str(exc))
                exclude.add(provider.id)
                await self._scene_failed(pid, jid, scene.id, f"provider {provider.id} unavailable: {exc}")
                continue
            except renderer.RenderError as exc:
                await self._scene_failed(pid, jid, scene.id, str(exc))
                continue
            cached.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.move, str(tmp), str(cached))
            await self._record_scene(pid, owner, jid, scene, provider.id, key, cached, check, cost,
                                     item="scene_render", attempts=attempts)
            return cached, cost

    async def _render_with(self, provider_id: str, scene: Scene, plates, chars, out: Path, size,
                           *, tries: int = 1) -> dict | None:
        if provider_id == "flow_local":
            await asyncio.to_thread(renderer.render_scene, scene, plate=plates[scene.plate][0],
                                    characters={k: v[0] for k, v in chars.items()}, out=out, size=size)
            return None
        if provider_id == "flow_native":
            return await self._render_native(scene, plates, chars, out, size, tries)
        # Remote adapters register here once implemented and verified.
        raise ProviderUnavailable(f"no adapter for {provider_id}")

    async def _render_native(self, scene: Scene, plates, chars, out: Path, size, tries: int) -> dict:
        """Run the scene in the native worker process (torch never loads in the web process).

        A retry uses the next seed, so a failed generation is not repeated identically.
        """
        work = out.parent / f"{out.stem}-native"
        work.mkdir(parents=True, exist_ok=True)
        portrait = size[1] >= size[0]
        job = {
            "mode": "t2v" if scene.mode == "t2v" else "i2v",
            "prompt": scene.prompt or scene.title, "negative": scene.negative_prompt,
            "seed": scene.seed + tries - 1, "frames": 16 if scene.mode == "t2v" else 60,
            "gen_size": [288, 512] if portrait else [512, 288],
            "image": str(plates[scene.plate][0]) if scene.plate else None,
            # Character identity (IP-Adapter visual memory) for generated scenes.
            "character_ref": (str(chars[scene.characters[0].character_id][0])
                              if scene.mode == "t2v" and scene.characters else None),
            "ip_scale": float(os.getenv("VIDEO_IDENTITY_STRENGTH", "0.40")),   # measured: see docs/NATIVE_VIDEO.md
            "upscale": scene.mode == "t2v", "interpolate": 6 if scene.mode == "t2v" else 1,
            "seconds": scene.seconds, "size": list(size), "camera": scene.camera,
            "camera_strength": min(scene.camera_strength, 0.6), "parallax_strength": scene.camera_strength,
            "lighting": scene.lighting, "flicker": scene.flicker, "out": str(out), "work": str(work),
        }
        (work / "job.json").write_text(json.dumps(job))
        async with _native_slot():
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "app.native_video.worker", "scene", str(work / "job.json"),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=NATIVE_TIMEOUT_S)
            except asyncio.TimeoutError:
                proc.kill()
                raise NativeCrash(f"native worker timed out after {NATIVE_TIMEOUT_S}s (not retried)") from None
        lines = [ln for ln in stdout.decode(errors="replace").splitlines() if ln.startswith("{")]
        try:
            report = json.loads(lines[-1])
        except (IndexError, ValueError):
            raise NativeCrash(f"native worker died (exit {proc.returncode}; -9 usually means out of memory)") from None
        if not report.get("ok"):
            err = report.get("error", "native worker failed")
            if report.get("kind") == "resources" or "not built" in err:
                raise ProviderUnavailable(err)
            # A crash is deterministic for the same inputs: another seed would repeat it and
            # burn minutes of compute. Stop the job; resume after the cause is fixed.
            raise NativeCrash(f"native engine error (not retried): {err}")
        await asyncio.to_thread(shutil.rmtree, work, True)
        return report

    async def _require_spend_approval(self, owner, pid, jid, scene, provider_id, cost: Decimal) -> None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT id, status FROM video_approvals WHERE project_id=$1 AND kind='spend'
                   AND detail->>'scene_id'=$2 AND detail->>'provider_id'=$3 AND amount_usd=$4
                   ORDER BY created_at DESC LIMIT 1""", pid, scene.id, provider_id, cost)
            if row and row["status"] == "approved":
                return
            if row and row["status"] == "pending":
                raise AwaitingApproval(str(row["id"]), float(cost))
            aid = uuid.uuid4()
            await conn.execute(
                """INSERT INTO video_approvals (id, project_id, organization_id, kind, amount_usd, detail)
                   VALUES ($1,$2,$3,'spend',$4,$5::jsonb)""",
                aid, pid, owner.org_id, cost,
                json.dumps({"scene_id": scene.id, "provider_id": provider_id, "seconds": scene.seconds}))
        raise AwaitingApproval(str(aid), float(cost))

    async def _scene_failed(self, pid, jid, scene_id: str, error: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE video_scenes SET status='failed', last_error=$3, updated_at=NOW() "
                               "WHERE project_id=$1 AND scene_id=$2", pid, scene_id, error[:500])
            await self._log(conn, jid, "scene failed", scene=scene_id, error=error[:300])

    async def _record_scene(self, pid, owner, jid, scene, provider_id, key, clip: Path, check, cost: Decimal,
                            *, item: str, attempts: int) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """UPDATE video_scenes SET status='done', provider_id=$3, cache_key=$4, clip_file=$5,
                       qa=$6::jsonb, cost_usd=$7, attempts=$8, last_error=NULL, updated_at=NOW()
                       WHERE project_id=$1 AND scene_id=$2""",
                    pid, scene.id, provider_id, key, clip.name, json.dumps(check), cost, attempts)
                await conn.execute(
                    """INSERT INTO video_cost_ledger (project_id, organization_id, job_id, scene_id, provider_id,
                       item, seconds, cost_usd) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                    pid, owner.org_id, jid, scene.id, provider_id, item, Decimal(str(scene.seconds)), cost)
                if cost:
                    await conn.execute("UPDATE video_projects SET spent_usd=spent_usd+$2 WHERE id=$1", pid, cost)
                await self._log(conn, jid, "scene ready", scene=scene.id, via=item, provider=provider_id)

    async def version_file(self, owner: Owner, pid: uuid.UUID, version: int) -> Path:
        async with self.pool.acquire() as conn:
            await self._project_row(conn, owner, pid)
            row = await conn.fetchrow("SELECT file_name, quality FROM video_versions WHERE project_id=$1 AND version=$2",
                                      pid, version)
        if not row:
            raise HTTPException(404, "Version not found")
        path = self._project_dir(owner, pid) / row["file_name"]
        if not path.is_file():
            raise HTTPException(410, "Video file is no longer on this server; render again")
        return path

    async def captions_file(self, owner: Owner, pid: uuid.UUID, version: int) -> Path:
        video = await self.version_file(owner, pid, version)
        vtt = video.with_suffix(".vtt")
        if not vtt.is_file():
            raise HTTPException(404, "No captions for this version")
        return vtt

    async def costs(self, owner: Owner, pid: uuid.UUID) -> dict:
        async with self.pool.acquire() as conn:
            row = await self._project_row(conn, owner, pid)
            items = await conn.fetch(
                """SELECT item, provider_id, COUNT(*) AS n, SUM(seconds) AS seconds, SUM(cost_usd) AS cost_usd
                   FROM video_cost_ledger WHERE project_id=$1 GROUP BY item, provider_id ORDER BY item""", pid)
        return {"budget_usd": float(row["budget_usd"]), "spent_usd": float(row["spent_usd"]),
                "items": [_jsonable(dict(r)) for r in items]}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _jsonable(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, Decimal):
            v = float(v)
        elif isinstance(v, uuid.UUID):
            v = str(v)
        elif hasattr(v, "isoformat"):
            v = v.isoformat()
        elif isinstance(v, str) and k in ("qa", "log", "report", "detail", "storyboard"):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        out[k] = v
    return out


def _project_dict(row, scenes, jobs, versions, approvals) -> dict:
    d = _jsonable(dict(row))
    d.pop("user_id", None)
    d["scenes"] = [_jsonable(dict(s)) for s in scenes]
    d["jobs"] = [_jsonable(dict(j)) for j in jobs]
    d["versions"] = [_jsonable(dict(v)) for v in versions]
    d["approvals"] = [_jsonable(dict(a)) for a in approvals]
    d["stages"] = list(STAGES)
    return d
