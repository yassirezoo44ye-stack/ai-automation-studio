"""
Evaluation and monitoring of agent tool loops.

Every loop publishes ToolLoopFinished; TelemetryService turns those and the
per-tool ToolFinished events into rates that /api/ai/diagnostics reports.
Each test uses its own TelemetryService and removes its bus handlers.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import json

import pytest

from app.ai.models import CompletionRequest, CompletionResponse, Message, ToolCall, ToolSchema
from app.core.ai.events.bus import bus
from app.core.ai.events.events import ToolFinished, ToolLoopFinished
from app.core.ai.inference.tool_loop import run_tool_loop, stream_tool_loop
from app.core.ai.telemetry.service import TelemetryService
from app.core.ai.tools.executor import ToolResult


@pytest.fixture
def tele():
    svc = TelemetryService()
    yield svc
    bus.unsubscribe(ToolFinished, svc._on_tool_finished)
    bus.unsubscribe(ToolLoopFinished, svc._on_tool_loop_finished)
    for cls, handler in [
        ("PromptStarted", svc._on_prompt_started), ("PromptCompleted", svc._on_prompt_completed),
        ("StreamStarted", svc._on_stream_started), ("StreamEnded", svc._on_stream_ended),
    ]:
        from app.core.ai.events import events as ev
        bus.unsubscribe(getattr(ev, cls), handler)


@pytest.fixture
def captured():
    seen: list[ToolLoopFinished] = []

    async def grab(event):
        seen.append(event)

    bus.subscribe(ToolLoopFinished, grab)
    yield seen
    bus.unsubscribe(ToolLoopFinished, grab)


class Exec:
    def __init__(self, fail=()):
        self.fail = set(fail)

    async def execute(self, name, args, *, call_id="", user_id=None, allowed_tools=None, **_):
        ok = name not in self.fail
        return ToolResult(name, call_id, ok, "ok" if ok else json.dumps({"error": "x"}), error=None if ok else "x")


def _req(*names):
    return CompletionRequest(
        messages=[Message(role="user", content="q")],
        tools=[ToolSchema(name=n, description="d", parameters={"type": "object", "properties": {}}) for n in names],
    )


def _gw(*responses):
    queue = list(responses)

    async def call(_req):
        return queue.pop(0)
    return call


def _calls(*names):
    return CompletionResponse(content="", tool_calls=[ToolCall(id=f"{n}{i}", name=n, arguments={}) for i, n in enumerate(names)])


# 1
async def test_clean_loop_publishes_one_event(captured):
    await run_tool_loop(_req("a"), _calls("a"), gateway=_gw(CompletionResponse(content="ok")), tool_executor=Exec())
    [event] = captured
    assert (event.rounds, event.tool_calls, event.failures, event.stop_reason) == (1, 1, 0, "no_tool_calls")


# 2
async def test_round_limit_is_published(captured):
    await run_tool_loop(_req("a"), _calls("a"), gateway=_gw(_calls("a"), CompletionResponse(content="final")),
                        tool_executor=Exec(), max_rounds=1)
    assert captured[0].stop_reason == "max_rounds"


# 3
async def test_failures_and_skips_are_published(captured):
    gw = _gw(_calls("a"), _calls("a"), CompletionResponse(content="done"))
    await run_tool_loop(_req("a"), _calls("a"), gateway=gw, tool_executor=Exec(fail={"a"}))
    event = captured[0]
    assert (event.failures, event.skipped_repeats) == (3, 1)


# 4
async def test_streaming_loop_publishes_too(captured):
    from app.ai.models import StreamChunk

    rounds = [
        [StreamChunk(type="tool_call", tool_call=ToolCall(id="1", name="a", arguments={}))],
        [StreamChunk(type="delta", text="ok")],
    ]

    def gw(_req):
        chunks = rounds.pop(0)

        async def gen():
            for c in chunks:
                yield c
        return gen()

    _ = [c async for c in stream_tool_loop(_req("a"), gateway=gw, tool_executor=Exec())]
    assert captured[0].rounds == 1 and captured[0].tool_calls == 1


# 5
async def test_agent_loop_stats_start_empty(tele):
    stats = tele.agent_loop_stats()
    assert stats["loops"] == 0 and stats["tool_failure_rate"] == 0.0 and stats["round_limit_rate"] == 0.0


# 6
async def test_agent_loop_stats_aggregate_events(tele):
    await bus.emit(ToolLoopFinished(rounds=2, tool_calls=4, failures=1, duration_ms=100.0))
    await bus.emit(ToolLoopFinished(rounds=4, tool_calls=4, failures=3, skipped_repeats=1,
                                    stop_reason="max_rounds", duration_ms=300.0))
    stats = tele.agent_loop_stats()
    assert stats == {
        "loops": 2, "avg_rounds": 3.0, "avg_duration_ms": 200.0, "tool_calls": 8,
        "tool_failure_rate": 0.5, "skipped_repeats": 1, "hit_round_limit": 1, "round_limit_rate": 0.5,
    }


# 7
async def test_tool_stats_count_failures_per_tool(tele):
    await bus.emit(ToolFinished(tool_name="search_web", success=True, latency_ms=120.0))
    await bus.emit(ToolFinished(tool_name="search_web", success=False, latency_ms=80.0, error="timeout"))
    await bus.emit(ToolFinished(tool_name="calculate", success=True))
    stats = tele.tool_stats()
    assert stats["search_web"] == {"calls": 2, "failed": 1, "error_rate": 0.5,
                                   "avg_latency_ms": 100.0, "max_latency_ms": 120.0}
    assert stats["calculate"]["calls"] == 1 and stats["calculate"]["avg_latency_ms"] == 0.0


# 8
async def test_reset_clears_loop_and_tool_stats(tele):
    await bus.emit(ToolLoopFinished(rounds=1, tool_calls=1))
    await bus.emit(ToolFinished(tool_name="a", success=False))
    tele.reset_counters()
    assert tele.agent_loop_stats()["loops"] == 0 and tele.tool_stats() == {}


# 9
async def test_latency_history_is_bounded(tele):
    for i in range(1200):
        await bus.emit(ToolFinished(tool_name="a", success=True, latency_ms=float(i + 1)))
    assert len(tele._tool_latencies["a"]) <= 1000
    assert tele.tool_stats()["a"]["calls"] == 1200


# 10
async def test_end_to_end_loop_feeds_telemetry(tele):
    await run_tool_loop(_req("a", "b"), _calls("a", "b"), gateway=_gw(CompletionResponse(content="ok")),
                        tool_executor=Exec(fail={"b"}))
    stats = tele.agent_loop_stats()
    assert stats["loops"] == 1 and stats["tool_calls"] == 2 and stats["tool_failure_rate"] == 0.5


# 11
async def test_diagnostics_report_includes_agent_loops(tele, monkeypatch):
    import app.core.ai.telemetry.service as tsvc
    from app.core.ai.services.diagnostics import AIDiagnostics

    monkeypatch.setattr(tsvc, "telemetry", tele)
    await bus.emit(ToolLoopFinished(rounds=1, tool_calls=1))
    report = await AIDiagnostics().report()
    assert report.metrics["agent_loops"]["loops"] == 1


# 12
async def test_a_failing_subscriber_never_breaks_the_loop(captured):
    async def broken(_event):
        raise RuntimeError("subscriber bug")

    bus.subscribe(ToolLoopFinished, broken)
    try:
        out = await run_tool_loop(_req("a"), _calls("a"), gateway=_gw(CompletionResponse(content="ok")),
                                  tool_executor=Exec())
    finally:
        bus.unsubscribe(ToolLoopFinished, broken)
    assert out.content == "ok" and len(captured) == 1
