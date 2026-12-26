"""Render queue: one worker per process, jobs persisted through the store.

Renders are CPU-heavy, so jobs run one at a time. Cancellation is checked
between scenes. A process restart marks running jobs as "interrupted"
(see store.INTERRUPT_SQL); rendering again resumes from the saved state.
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.cinema import acting, pipeline
from app.cinema.resources import probe, release_memory

log = logging.getLogger(__name__)

# Measured on top of the running site, whatever the film's length: a preview
# holds 0.10 GB and a final 720p film 0.19-0.22 GB (also under a hard limit).
MIN_FREE_RAM_GB = {"preview": 0.15, "final": 0.25, "enhanced": 1.2}


def workdir_root() -> Path:
    return Path(os.environ.get("FLOW_VIDEO_WORKDIR") or "/tmp/flow-video")


@dataclass
class Job:
    org: str
    user: str
    project_id: str
    quality: str = "preview"
    only: set[str] | None = None
    status: str = "queued"
    error: str | None = None


@dataclass
class RenderQueue:
    jobs: dict[str, Job] = field(default_factory=dict)
    cancel_flags: set[str] = field(default_factory=set)
    _queue: asyncio.Queue | None = None
    _worker: asyncio.Task | None = None

    def position(self, project_id: str) -> int | None:
        queued = [pid for pid, j in self.jobs.items() if j.status == "queued"]
        return queued.index(project_id) + 1 if project_id in queued else None

    def snapshot(self, org: str, user: str) -> list[dict[str, Any]]:
        return [{"project_id": pid, "status": j.status, "quality": j.quality, "position": self.position(pid),
                 "error": j.error} for pid, j in self.jobs.items() if (j.org, j.user) == (org, user)]

    async def enqueue(self, job: Job, store, llm_factory: Callable[[], Any] | None = None) -> None:
        current = self.jobs.get(job.project_id)
        if current and current.status in ("queued", "running"):
            raise RuntimeError("already in the render queue")
        self.cancel_flags.discard(job.project_id)
        self.jobs[job.project_id] = job
        if self._queue is None:
            self._queue = asyncio.Queue()
        await self._queue.put((job, store))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run())

    def cancel(self, project_id: str) -> bool:
        job = self.jobs.get(project_id)
        if not job or job.status not in ("queued", "running"):
            return False
        self.cancel_flags.add(project_id)
        if job.status == "queued":
            job.status = "cancelled"
        return True

    async def _run(self) -> None:
        assert self._queue is not None
        while not self._queue.empty():
            job, store = await self._queue.get()
            if job.status == "cancelled":
                continue
            await self.execute(job, store)

    @staticmethod
    async def _note(job: Job, store, message: str) -> None:
        got = await store.get(job.org, job.user, job.project_id)
        if got:
            state = got[0]
            state["status"] = "failed"
            state["problem"] = {"code": "acting", "message": message}
            pipeline._event(state, message)
            await store.save(job.org, job.user, state)

    @staticmethod
    async def _fetch_pictures(job: Job, store, state: dict[str, Any], folder: Path) -> None:
        """The owner's pictures live in the database; the render needs them as files."""
        for picture in {p for s in state.get("scenes", []) for p in s.get("pictures") or []}:
            path = folder / f"{picture}.jpg"
            if path.is_file():
                continue
            data = await store.get_picture(job.org, job.user, job.project_id, picture)
            if data:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

    async def execute(self, job: Job, store) -> None:
        job.status = "running"
        try:
            got = await store.get(job.org, job.user, job.project_id)
            if not got:
                job.status, job.error = "failed", "project not found"
                return
            state, _ = got
            await asyncio.to_thread(release_memory)
            host = probe()
            need = MIN_FREE_RAM_GB.get(job.quality, 1.0)
            if host.ram_available_gb and host.ram_available_gb < need:
                state["status"] = "done" if state["versions"] else "failed"   # earlier versions are still good
                state["problem"] = {"code": "low_memory", "quality": job.quality,
                                    "free_gb": host.ram_available_gb, "need_gb": need}
                pipeline._event(state, f"Not enough free memory on this server ({host.ram_available_gb} GB; "
                                       f"{need} GB needed). Nothing was produced.")
                await store.save(job.org, job.user, state)
                job.status, job.error = "failed", "not enough memory"
                return

            async def checkpoint(s):
                await store.save(job.org, job.user, s)

            ctx = pipeline.RenderContext(
                workdir=workdir_root() / job.project_id, checkpoint=checkpoint,
                cancelled=lambda: job.project_id in self.cancel_flags, quality=job.quality,
                load_take=lambda key: store.get_take(job.org, job.user, job.project_id, key),
                save_take=lambda key, data: store.add_take(job.org, job.user, job.project_id, key, data),
                picture_link=lambda pic: (f"{acting.public_base()}/api/cinema/frames/"
                                          f"{acting.frame_token(job.org, job.user, job.project_id, pic)}")
                if acting.public_base() else None)
            await self._fetch_pictures(job, store, state, ctx.workdir / "pictures")
            state = await pipeline.render(state, ctx, only=job.only)
            if state["status"] == "done" and state["versions"]:
                v = state["versions"][-1]
                data = Path(v["path"]).read_bytes()
                try:
                    await store.add_render(job.org, job.user, job.project_id, v["n"], data,
                                           {"duration": v["duration"], "quality": v["quality"]})
                    v["stored"] = True
                except ValueError:
                    v["stored"] = False
                    pipeline._event(state, "The video is too large to keep in the library; download it now.")
                await store.save(job.org, job.user, state)
            job.status = state["status"]
        except pipeline.ApprovalRequired:
            job.status = "awaiting_approval"
        except acting.ActingError as exc:
            job.status, job.error = "failed", str(exc)
            await self._note(job, store, str(exc))
        except Exception as exc:  # noqa: BLE001 — a failed job must never stop the worker
            log.exception("cinema render failed for project %s", job.project_id)
            job.status, job.error = "failed", type(exc).__name__
        finally:
            self.cancel_flags.discard(job.project_id)


QUEUE = RenderQueue()
