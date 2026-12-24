"""Regression coverage for App Builder SSE during provider silence."""

import asyncio
import json
from contextvars import ContextVar

from app.routers.build import _sse, _stream_build_events


def frame_type(frame):
    return json.loads(frame.removeprefix("data: "))["type"]


def test_heartbeat_keeps_build_open_without_reordering_events():
    async def run():
        release = asyncio.Event()
        context = ContextVar("build_context")

        async def source():
            token = context.set("active")
            try:
                yield _sse("status", message="waiting")
                await release.wait()
                assert context.get() == "active"
                yield _sse("file", path="app.py", content="pass")
                yield _sse("done")
            finally:
                context.reset(token)

        stream = _stream_build_events(
            source(), heartbeat_interval=0.005, idle_timeout=2,
        )
        try:
            assert frame_type(await anext(stream)) == "status"
            assert frame_type(await anext(stream)) == "heartbeat"
            release.set()
            remaining = [frame_type(frame) async for frame in stream]
            assert [kind for kind in remaining if kind != "heartbeat"] == ["file", "done"]
        finally:
            await stream.aclose()

    asyncio.run(run())


def test_idle_timeout_reports_failure_and_closes_source():
    async def run():
        closed = asyncio.Event()

        async def source():
            try:
                yield _sse("status", message="waiting")
                await asyncio.Future()
            finally:
                closed.set()

        frames = [
            frame_type(frame)
            async for frame in _stream_build_events(
                source(), heartbeat_interval=0.005, idle_timeout=0.03,
            )
        ]
        assert frames[0] == "status"
        assert frames[-1] == "error"
        assert "done" not in frames
        assert closed.is_set()

    asyncio.run(run())


def test_disconnect_cancels_pending_build():
    async def run():
        closed = asyncio.Event()

        async def source():
            try:
                yield _sse("status", message="waiting")
                await asyncio.Future()
            finally:
                closed.set()

        stream = _stream_build_events(
            source(), heartbeat_interval=0.005, idle_timeout=2,
        )
        try:
            assert frame_type(await anext(stream)) == "status"
            assert frame_type(await anext(stream)) == "heartbeat"
        finally:
            await stream.aclose()
        assert closed.is_set()

    asyncio.run(run())


def test_slow_but_progressing_build_is_not_stopped():
    async def run():
        async def source():
            for _ in range(6):
                await asyncio.sleep(0.03)
                yield _sse("heartbeat")
            yield _sse("done")

        frames = [frame_type(f) async for f in _stream_build_events(
            source(), heartbeat_interval=0.01, idle_timeout=0.12)]
        assert frames[-1] == "done"
        assert "error" not in frames

    asyncio.run(run())
