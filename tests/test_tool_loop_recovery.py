"""
Tool loop: correct tool round shape, failure recovery and loop summary.

Regression for the bug where every second round of a real tool conversation
failed: the loop sent an empty assistant turn and role="tool" string messages
with no call ids, which Anthropic, OpenAI-compatible APIs and Gemini reject.
No network and no database: the gateway and the tool executor are fakes.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import json

import pytest

from app.ai.models import (
    CompletionRequest, CompletionResponse, Message, StreamChunk, ToolCall, ToolSchema,
)
from app.core.ai.inference.tool_loop import (
    FINAL_ANSWER_NOTE, ToolLoopStats, run_tool_loop, stream_tool_loop,
)
from app.core.ai.tools.executor import ToolResult

_SCHEMA = {"type": "object", "properties": {}}


def _tools(*names):
    return [ToolSchema(name=n, description="d", parameters=_SCHEMA) for n in names]


def _req(*names):
    return CompletionRequest(messages=[Message(role="user", content="hi")], tools=_tools(*names))


class FakeExecutor:
    """Records calls; `fail` names tools that always fail."""

    def __init__(self, fail=(), outputs=None):
        self.fail = set(fail)
        self.outputs = outputs or {}
        self.calls: list[tuple[str, dict, str, set | None]] = []

    async def execute(self, name, args, *, call_id="", user_id=None, allowed_tools=None, **_):
        self.calls.append((name, args, call_id, allowed_tools))
        if allowed_tools is not None and name not in allowed_tools:
            return ToolResult(name, call_id, False, json.dumps({"error": "not offered"}), error="not offered")
        if name in self.fail:
            return ToolResult(name, call_id, False, json.dumps({"error": "boom"}), error="boom")
        return ToolResult(name, call_id, True, self.outputs.get(name, f"{name} ok"))


class ScriptedGateway:
    """Callable gateway returning scripted responses and keeping every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[CompletionRequest] = []

    async def __call__(self, req):
        self.requests.append(req)
        return self.responses.pop(0)


def _tc(i, name, **args):
    return ToolCall(id=f"call_{i}", name=name, arguments=args)


def _parts(msg, kind):
    return [p for p in msg.content if p.type == kind] if isinstance(msg.content, list) else []


# 1
async def test_no_tool_calls_returns_response_untouched():
    gw = ScriptedGateway()
    first = CompletionResponse(content="plain answer")
    stats = ToolLoopStats()
    out = await run_tool_loop(_req("t"), first, gateway=gw, tool_executor=FakeExecutor(), stats=stats)
    assert out.content == "plain answer"
    assert gw.requests == [] and stats.rounds == 0


# 2
async def test_round_sends_tool_use_and_matching_tool_result():
    gw = ScriptedGateway(CompletionResponse(content="الوقت الآن 10"))
    first = CompletionResponse(content="", tool_calls=[_tc(1, "get_time")])
    out = await run_tool_loop(_req("get_time"), first, gateway=gw, tool_executor=FakeExecutor())
    assert out.content == "الوقت الآن 10"
    assistant, tool = gw.requests[0].messages[-2:]
    assert assistant.role == "assistant"
    [use] = _parts(assistant, "tool_use")
    assert (use.id, use.name) == ("call_1", "get_time")
    assert tool.role == "tool"
    [res] = _parts(tool, "tool_result")
    assert res.tool_use_id == "call_1" and res.content == "get_time ok" and res.is_error is False


# 3
async def test_parallel_calls_share_one_result_turn_in_order():
    gw = ScriptedGateway(CompletionResponse(content="done"))
    first = CompletionResponse(content="", tool_calls=[_tc(1, "a"), _tc(2, "b")])
    await run_tool_loop(_req("a", "b"), first, gateway=gw, tool_executor=FakeExecutor())
    tool = gw.requests[0].messages[-1]
    assert [r.tool_use_id for r in _parts(tool, "tool_result")] == ["call_1", "call_2"]


# 4
async def test_assistant_text_of_the_round_is_kept():
    gw = ScriptedGateway(CompletionResponse(content="done"))
    first = CompletionResponse(content="Let me check.", tool_calls=[_tc(1, "a")])
    await run_tool_loop(_req("a"), first, gateway=gw, tool_executor=FakeExecutor())
    assistant = gw.requests[0].messages[-2]
    assert [p.text for p in _parts(assistant, "text")] == ["Let me check."]


# 5
async def test_failed_tool_is_reported_as_error_and_loop_continues():
    gw = ScriptedGateway(CompletionResponse(content="I could not fetch it."))
    first = CompletionResponse(content="", tool_calls=[_tc(1, "fetch")])
    stats = ToolLoopStats()
    out = await run_tool_loop(_req("fetch"), first, gateway=gw,
                              tool_executor=FakeExecutor(fail={"fetch"}), stats=stats)
    [res] = _parts(gw.requests[0].messages[-1], "tool_result")
    assert res.is_error is True and "boom" in res.content
    assert out.content == "I could not fetch it." and stats.failures == 1


# 6
async def test_identical_failing_call_is_not_run_a_third_time():
    ex = FakeExecutor(fail={"fetch"})
    again = lambda i: CompletionResponse(content="", tool_calls=[_tc(i, "fetch", url="x")])  # noqa: E731
    gw = ScriptedGateway(again(2), again(3), CompletionResponse(content="gave up"))
    stats = ToolLoopStats()
    out = await run_tool_loop(_req("fetch"), again(1), gateway=gw, tool_executor=ex, stats=stats)
    assert len(ex.calls) == 2                      # third identical call skipped
    assert stats.skipped_repeats == 1 and out.content == "gave up"
    [res] = _parts(gw.requests[2].messages[-1], "tool_result")
    assert res.is_error and "already failed 2 times" in res.content


# 7
async def test_changed_arguments_are_allowed_after_failures():
    ex = FakeExecutor(fail={"fetch"})
    gw = ScriptedGateway(
        CompletionResponse(content="", tool_calls=[_tc(2, "fetch", url="x")]),
        CompletionResponse(content="", tool_calls=[_tc(3, "fetch", url="y")]),
        CompletionResponse(content="ok"),
    )
    first = CompletionResponse(content="", tool_calls=[_tc(1, "fetch", url="x")])
    await run_tool_loop(_req("fetch"), first, gateway=gw, tool_executor=ex)
    assert [c[1]["url"] for c in ex.calls] == ["x", "x", "y"]


# 8
async def test_only_offered_tools_are_allowed():
    ex = FakeExecutor()
    gw = ScriptedGateway(CompletionResponse(content="done"))
    first = CompletionResponse(content="", tool_calls=[_tc(1, "admin_delete")])
    await run_tool_loop(_req("safe"), first, gateway=gw, tool_executor=ex)
    assert ex.calls[0][3] == {"safe"}
    [res] = _parts(gw.requests[0].messages[-1], "tool_result")
    assert res.is_error is True


# 9
async def test_budget_exhausted_asks_for_final_answer_without_tools():
    loop_resp = CompletionResponse(content="", tool_calls=[_tc(9, "a")])
    gw = ScriptedGateway(loop_resp, loop_resp, CompletionResponse(content="final from results"))
    stats = ToolLoopStats()
    out = await run_tool_loop(_req("a"), loop_resp, gateway=gw, tool_executor=FakeExecutor(),
                              max_rounds=2, stats=stats)
    final_req = gw.requests[-1]
    assert final_req.tools is None
    assert final_req.messages[-1].content == FINAL_ANSWER_NOTE
    assert out.content == "final from results" and out.tool_calls == []
    assert stats.stop_reason == "max_rounds" and stats.rounds == 2


# 10
async def test_tool_calls_on_final_answer_are_dropped():
    loop_resp = CompletionResponse(content="", tool_calls=[_tc(1, "a")])
    gw = ScriptedGateway(loop_resp, CompletionResponse(content="partial", tool_calls=[_tc(2, "a")]))
    out = await run_tool_loop(_req("a"), loop_resp, gateway=gw, tool_executor=FakeExecutor(), max_rounds=1)
    assert out.tool_calls == [] and out.content == "partial"


# 11
async def test_gateway_object_gets_user_and_org_on_every_round():
    seen = []

    class Gw:
        async def complete(self, req, *, user_id=None, org_id=None):
            seen.append((user_id, org_id))
            return CompletionResponse(content="ok")

    first = CompletionResponse(content="", tool_calls=[_tc(1, "a")])
    await run_tool_loop(_req("a"), first, gateway=Gw(), user_id="u1", org_id="o1",
                        tool_executor=FakeExecutor())
    assert seen == [("u1", "o1")]


# 12
async def test_summary_counts_rounds_calls_and_tools():
    gw = ScriptedGateway(
        CompletionResponse(content="", tool_calls=[_tc(2, "b")]),
        CompletionResponse(content="done"),
    )
    stats = ToolLoopStats()
    first = CompletionResponse(content="", tool_calls=[_tc(1, "a"), _tc(3, "b")])
    await run_tool_loop(_req("a", "b"), first, gateway=gw, tool_executor=FakeExecutor(), stats=stats)
    summary = stats.summary()
    assert summary["rounds"] == 2 and summary["tool_calls"] == 3
    assert summary["tools_used"] == ["a", "b", "b"] and summary["stop_reason"] == "no_tool_calls"
    assert summary["duration_ms"] >= 0


# ── Streaming ────────────────────────────────────────────────────────────────

class ScriptedStream:
    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.requests: list[CompletionRequest] = []

    def __call__(self, req):
        self.requests.append(req)
        chunks = self.rounds.pop(0)

        async def gen():
            for c in chunks:
                yield c
        return gen()


async def _drain(agen):
    return [c async for c in agen]


# 13
async def test_stream_round_trip_sends_text_and_tool_use():
    gw = ScriptedStream(
        [StreamChunk(type="delta", text="Checking"),
         StreamChunk(type="tool_call", tool_call=_tc(1, "a")),
         StreamChunk(type="done")],
        [StreamChunk(type="delta", text="All good"), StreamChunk(type="done")],
    )
    out = await _drain(stream_tool_loop(_req("a"), gateway=gw, tool_executor=FakeExecutor()))
    assert {"type": "tool_result", "tool_name": "a", "result": "a ok", "success": True} in out
    assistant, tool = gw.requests[1].messages[-2:]
    assert [p.text for p in _parts(assistant, "text")] == ["Checking"]
    assert _parts(assistant, "tool_use")[0].id == "call_1"
    assert _parts(tool, "tool_result")[0].tool_use_id == "call_1"
    assert any(c.get("text") == "All good" for c in out)


# 14
async def test_stream_budget_exhausted_ends_with_answer_and_no_tool_calls():
    call_round = [StreamChunk(type="tool_call", tool_call=_tc(1, "a")), StreamChunk(type="done")]
    gw = ScriptedStream(
        call_round, call_round,
        [StreamChunk(type="delta", text="final"),
         StreamChunk(type="tool_call", tool_call=_tc(2, "a")),
         StreamChunk(type="done")],
    )
    stats = ToolLoopStats()
    out = await _drain(stream_tool_loop(_req("a"), gateway=gw, tool_executor=FakeExecutor(),
                                        max_rounds=2, stats=stats))
    assert gw.requests[-1].tools is None
    assert gw.requests[-1].messages[-1].content == FINAL_ANSWER_NOTE
    # Only the two budgeted rounds' tool calls reach the client; the one the
    # model tried during the final answer is filtered out.
    assert sum(1 for c in out if c.get("type") == "tool_call") == 2
    assert [c["text"] for c in out if c.get("type") == "delta"] == ["final"]
    assert stats.stop_reason == "max_rounds"


# 15
async def test_stream_accepts_plain_dict_chunks():
    gw = ScriptedStream(
        [{"type": "tool_call", "tool_call": {"id": "c1", "name": "a", "arguments": {}}}],
        [{"type": "delta", "text": "ok"}],
    )
    out = await _drain(stream_tool_loop(_req("a"), gateway=gw, tool_executor=FakeExecutor()))
    assert out[-1] == {"type": "delta", "text": "ok"}
    assert _parts(gw.requests[1].messages[-1], "tool_result")[0].tool_use_id == "c1"


if __name__ == "__main__":
    pytest.main([__file__])
