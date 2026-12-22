"""Video Factory queue worker: runs renders outside the web process.

    VIDEO_FACTORY_EXECUTION=worker      # on the API: only queue renders
    python -m app.video_factory.worker_loop   # on a worker host (see Dockerfile.native-worker)

Jobs are claimed atomically, so several workers can poll the same database.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal

import asyncpg

from app.video_factory.pipeline import NATIVE_TIMEOUT_S, VideoFactory
from app.video_factory.schema import init_schema

log = logging.getLogger("video_factory.worker")
POLL_S = float(os.getenv("VIDEO_WORKER_POLL_S", "3"))


async def serve(stop: asyncio.Event) -> None:
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=4)
    async with pool.acquire() as conn:
        await init_schema(conn)
    vf = VideoFactory(pool)
    # A render longer than (scenes x native timeout) cannot still be alive.
    recovered = await vf.recover_stale(older_than_s=NATIVE_TIMEOUT_S * 12)
    if recovered:
        log.warning("marked %d stale running jobs as failed", recovered)
    while not stop.is_set():
        nxt = await vf.next_queued()
        if nxt is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_S)
            except asyncio.TimeoutError:
                pass
            continue
        owner, jid = nxt
        try:
            res = await vf.run_job(owner, jid)
            log.info("job %s → %s", jid, res["status"])
        except Exception as exc:          # lost the claim race (409) or DB hiccup: keep polling
            log.info("job %s skipped: %s", jid, exc)
    await pool.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    stop = asyncio.Event()
    loop = asyncio.new_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    loop.run_until_complete(serve(stop))


if __name__ == "__main__":
    main()
