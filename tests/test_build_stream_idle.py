"""Regression coverage for App Builder SSE during provider silence."""

import asyncio
import json
from contextvars import ContextVar

import pytest
from fastapi import HTTPException

from app.routers.build import _parse_build_plan, _sse, _stream_build_events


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


@pytest.mark.parametrize("response", ['{"pages": ["Audit"]', "[]", "null"])
def test_invalid_build_plan_returns_safe_gateway_error(response):
    with pytest.raises(HTTPException) as error:
        _parse_build_plan(response)
    assert error.value.status_code == 502
    assert error.value.detail == "The AI provider returned an invalid build plan. Please retry."


def test_build_plan_preserves_valid_pages_and_normalizes_optional_lists():
    plan = _parse_build_plan('{"pages": ["Audit"], "agents": null}')
    assert plan["pages"] == ["Audit"]
    assert plan["agents"] == []
    assert plan["workflows"] == []
