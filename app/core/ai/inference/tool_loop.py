"""
Agentic tool loop — extracted from the inference router.

Handles:
- Executing all tool calls in a response
- Sending them back in the provider-neutral tool round shape
  (app/ai/tool_messages.py): the assistant turn with its tool_use parts, then
  one tool turn with every result paired to its call id
- Looping until no more tool calls or max_rounds reached
- Recovering from failures: failed tools are reported to the model as errors,
  an identical call that already failed twice is not run again, and when the
  round budget runs out the model is asked once more, without tools, for a
  final answer instead of returning a dangling tool request
- Logging a one-line summary per loop (rounds, calls, failures, stop reason)
- Streaming variant with interleaved tool execution
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass, field

from app.ai.models import CompletionRequest, CompletionResponse, Message, ToolCall
from app.ai.tool_messages import assistant_tool_message, tool_results_message
from app.core.ai.tools.executor import ToolResult, executor as default_executor

log = logging.getLogger(__name__)

_MAX_ROUNDS = 8
# An identical call (same tool, same arguments) that has already failed this
# many times is answered with an error instead of being run again.
_MAX_IDENTICAL_FAILURES = 2

FINAL_ANSWER_NOTE = (
    "Tool budget for this request is used up. Do not call any more tools. "
    "Answer the user now with what the tool results above show, and say "
    "plainly if something could not be completed."
)


@dataclass
class ToolLoopStats:
    """What happened in one loop, for logs and tests."""
    rounds: int = 0
    tool_calls: int = 0
    failures: int = 0
    skipped_repeats: int = 0
    stop_reason: str = "no_tool_calls"   # no_tool_calls | max_rounds
    tools_used: list[str] = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)

    def summary(self) -> dict:
        data = asdict(self)
        data.pop("started")
        data["duration_ms"] = round((time.perf_counter() - self.started) * 1000, 1)
        return data


def _call_key(tc: ToolCall) -> str:
    try:
        args = json.dumps(tc.arguments or {}, sort_keys=True, default=str)
    except (TypeError, ValueError):
        args = repr(tc.arguments)
    return f"{tc.name}:{args}"


async def _run_round(
    tool_calls: list[ToolCall],
    *,
    tool_exec,
    user_id: str | None,
    allowed_tools: set[str],
    failures: dict[str, int],
    stats: ToolLoopStats,
    org_id: str | None = None,
) -> list[tuple[ToolCall, ToolResult]]:
    """Execute one round of calls, with the repeated-failure guard."""
    done: list[tuple[ToolCall, ToolResult]] = []
    for tc in tool_calls:
        stats.tool_calls += 1
        stats.tools_used.append(tc.name)
        key = _call_key(tc)
        if failures.get(key, 0) >= _MAX_IDENTICAL_FAILURES:
            stats.skipped_repeats += 1
            stats.failures += 1
            msg = (
                f"Not run: this exact call to '{tc.name}' already failed "
                f"{failures[key]} times. Change the arguments, use another "
                "tool, or answer without it."
            )
            done.append((tc, ToolResult(
                tool_name=tc.name, call_id=tc.id, success=False,
                output=json.dumps({"error": msg}), error=msg,
            )))
            continue
        result: ToolResult = await tool_exec.execute(
            tc.name, tc.arguments,
            call_id=tc.id, user_id=user_id,
            allowed_tools=allowed_tools, org_id=org_id,
        )
        if not result.success:
            failures[key] = failures.get(key, 0) + 1
            stats.failures += 1
        log.debug(
            "tool_loop: executed %s -> %s (%.0fms)",
            tc.name, "ok" if result.success else "error", result.duration_ms,
        )
        done.append((tc, result))
    return done


def _round_messages(text: str, executed: list[tuple[ToolCall, ToolResult]]) -> list[Message]:
    return [
        assistant_tool_message(text, [tc for tc, _ in executed]),
        tool_results_message([
            (tc.id, res.to_message_content(), not res.success) for tc, res in executed
        ]),
    ]


def _final_answer_request(req: CompletionRequest) -> CompletionRequest:
    return req.model_copy(update={
        "messages": list(req.messages) + [Message(role="user", content=FINAL_ANSWER_NOTE)],
        "tools": None,
    })


async def _log_summary(stats: ToolLoopStats) -> None:
    """Log the loop and publish it to the AI event bus for telemetry."""
    summary = stats.summary()
    log.info("tool_loop.summary %s", json.dumps(summary, ensure_ascii=False))
    from app.core.ai.events.bus import bus
    from app.core.ai.events.events import ToolLoopFinished
    await bus.emit(ToolLoopFinished(
        rounds=summary["rounds"], tool_calls=summary["tool_calls"],
        failures=summary["failures"], skipped_repeats=summary["skipped_repeats"],
        stop_reason=summary["stop_reason"], duration_ms=summary["duration_ms"],
    ))


async def run_tool_loop(
    request:     CompletionRequest,
    response:    CompletionResponse,
    *,
    gateway,            # AIGateway or callable (request) → CompletionResponse
    user_id:     str | None = None,
    org_id:      str | None = None,
    max_rounds:  int            = _MAX_ROUNDS,
    tool_executor=None,
    stats:       ToolLoopStats | None = None,
) -> CompletionResponse:
    """
    Given a first response that contains tool_calls, execute them and continue
    calling the AI until a final answer is produced (no more tool calls) or
    max_rounds is exhausted.

    Returns the final CompletionResponse.
    """
    tool_exec = tool_executor or default_executor
    stats = stats if stats is not None else ToolLoopStats()
    current_req  = request
    current_resp = response
    # The exact tools offered to the model for this request — a
    # tool_call naming anything else (hallucinated, prompt-injected, or
    # simply never offered) must not execute, or the caller's tool
    # exposure is effectively "every registered tool platform-wide"
    # regardless of what request.tools actually declared.
    allowed_tools = {t.name for t in (request.tools or [])}
    failures: dict[str, int] = {}

    async def call(req: CompletionRequest) -> CompletionResponse:
        if callable(gateway):
            return await gateway(req)
        # Every round of the tool loop is a real completion call — must
        # be quota-checked/usage-recorded like the first one, not just
        # the outer call that triggered the loop.
        return await gateway.complete(req, user_id=user_id, org_id=org_id)

    for _round in range(max_rounds):
        if not current_resp.tool_calls:
            break
        stats.rounds += 1
        executed = await _run_round(
            current_resp.tool_calls, tool_exec=tool_exec, user_id=user_id,
            allowed_tools=allowed_tools, failures=failures, stats=stats,
            org_id=org_id,
        )
        current_req = current_req.model_copy(update={
            "messages": list(current_req.messages) + _round_messages(current_resp.content, executed),
            "conversation_id": (
                current_resp.conversation_id or current_req.conversation_id
            ),
        })
        current_resp = await call(current_req)

    if current_resp.tool_calls:
        # Budget spent and the model still wants tools: one last call with
        # tools switched off so the user gets an answer, not a dangling
        # tool request with empty content.
        stats.stop_reason = "max_rounds"
        current_resp = await call(_final_answer_request(current_req))
        if current_resp.tool_calls:
            current_resp = current_resp.model_copy(update={"tool_calls": []})

    await _log_summary(stats)
    return current_resp


def _delta_text(chunk) -> str:
    if isinstance(chunk, dict):
        return (chunk.get("text") or "") if chunk.get("type") == "delta" else ""
    if getattr(chunk, "type", None) == "delta":
        return getattr(chunk, "text", None) or ""
    return ""


def _tool_call_of(chunk) -> ToolCall | None:
    if isinstance(chunk, dict):
        if chunk.get("type") == "tool_call" and chunk.get("tool_call"):
            tc = chunk["tool_call"]
            return tc if isinstance(tc, ToolCall) else ToolCall(**tc)
        return None
    if getattr(chunk, "type", None) == "tool_call" and getattr(chunk, "tool_call", None):
        return chunk.tool_call
    return None


async def stream_tool_loop(
    request:    CompletionRequest,
    *,
    gateway,             # AIGateway or callable
    user_id:    str | None = None,
    org_id:     str | None = None,
    max_rounds: int            = _MAX_ROUNDS,
    tool_executor=None,
    stats:      ToolLoopStats | None = None,
) -> AsyncGenerator[dict, None]:
    """
    Streaming variant of the tool loop.

    Yields raw dicts (not StreamChunk) so they can be forwarded directly as SSE.
    Between stream segments, tool calls are executed synchronously.
    """
    from app.ai.models import StreamChunk

    tool_exec     = tool_executor or default_executor
    stats         = stats if stats is not None else ToolLoopStats()
    current_req   = request
    allowed_tools = {t.name for t in (request.tools or [])}
    failures: dict[str, int] = {}

    def open_stream(req: CompletionRequest):
        if callable(gateway):
            return gateway(req)
        return gateway.stream(req, user_id=user_id, org_id=org_id)

    async def pass_through(req: CompletionRequest, calls: list[ToolCall], text: list[str]):
        async for chunk in open_stream(req):
            yield chunk.model_dump() if isinstance(chunk, StreamChunk) else chunk
            text.append(_delta_text(chunk))
            tc = _tool_call_of(chunk)
            if tc is not None:
                calls.append(tc)

    pending: list[ToolCall] = []
    round_text: list[str] = []
    async for out in pass_through(current_req, pending, round_text):
        yield out

    # Tool execution rounds
    for _round in range(max_rounds - 1):
        if not pending:
            break
        stats.rounds += 1
        executed = await _run_round(
            pending, tool_exec=tool_exec, user_id=user_id,
            allowed_tools=allowed_tools, failures=failures, stats=stats,
            org_id=org_id,
        )
        for tc, result in executed:
            yield {
                "type":      "tool_result",
                "tool_name": tc.name,
                "result":    result.output,
                "success":   result.success,
            }
        current_req = current_req.model_copy(update={
            "messages": list(current_req.messages) + _round_messages("".join(round_text), executed),
        })
        pending, round_text = [], []
        async for out in pass_through(current_req, pending, round_text):
            yield out

    if pending:
        # Same recovery as run_tool_loop: answer without tools.
        stats.stop_reason = "max_rounds"
        ignored: list[ToolCall] = []
        async for out in pass_through(_final_answer_request(current_req), ignored, []):
            if not (isinstance(out, dict) and out.get("type") == "tool_call"):
                yield out

    await _log_summary(stats)
