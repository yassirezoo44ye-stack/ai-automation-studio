"""
Wire format for the tool-calling round trip, shared by every provider.

A tool round is always two gateway messages:

1. ``assistant`` — the model's own text (if any) plus one ``ToolUsePart`` per
   tool call it made. Providers reject a tool result whose call they never
   saw (Anthropic: ``tool_result`` without a matching ``tool_use``; OpenAI:
   ``role=tool`` without a preceding ``tool_calls`` entry).
2. ``tool`` — one ``ToolResultPart`` per call, carrying the call id so each
   provider can pair it with its call.

Before this module the tool loops sent ``Message(role="assistant",
content="")`` followed by ``Message(role="tool", content=<str>)``. Anthropic
has no ``tool`` role and refuses empty assistant text, OpenAI-compatible APIs
require ``tool_call_id``, and Gemini dropped both — so every second round of
a real tool conversation failed. Only the offline dev mock ever passed.
"""
from __future__ import annotations

import json
from typing import Any

from app.ai.models import Message, TextPart, ToolCall, ToolResultPart, ToolUsePart


def assistant_tool_message(text: str | None, tool_calls: list[ToolCall]) -> Message:
    """The assistant turn that requested ``tool_calls``."""
    parts: list[Any] = []
    if text:
        parts.append(TextPart(text=text))
    for tc in tool_calls:
        parts.append(ToolUsePart(id=tc.id, name=tc.name, input=dict(tc.arguments or {})))
    return Message(role="assistant", content=parts)


def tool_results_message(results: list[tuple[str, str, bool]]) -> Message:
    """One message holding every result of a round: ``(call_id, content, is_error)``."""
    return Message(role="tool", content=[
        ToolResultPart(tool_use_id=call_id, content=content or "", is_error=is_error)
        for call_id, content, is_error in results
    ])


def tool_names_by_id(messages: list[Message]) -> dict[str, str]:
    """Map every tool_use id seen in ``messages`` to its tool name."""
    names: dict[str, str] = {}
    for m in messages:
        if isinstance(m.content, list):
            for p in m.content:
                if p.type == "tool_use":
                    names[p.id] = p.name
    return names


def result_text(part: ToolResultPart) -> str:
    if isinstance(part.content, str):
        return part.content
    return "".join(p.text for p in part.content)


def to_openai_chat(messages: list[Message]) -> list[dict[str, Any]]:
    """Convert gateway messages to the OpenAI Chat Completions shape.

    Used by every OpenAI-compatible provider (OpenAI, Groq, OpenRouter).
    System messages pass through unchanged; callers still prepend
    ``request.system`` themselves.
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m.content, str):
            if m.role == "tool":
                # Legacy shape with no call id: no OpenAI-compatible API
                # accepts it, so keep the information as plain user text.
                label = f"Result of tool {m.name}" if m.name else "Tool result"
                out.append({"role": "user", "content": f"{label}:\n{m.content}"})
            else:
                out.append({"role": m.role, "content": m.content})
            continue

        if m.role == "assistant":
            text = "".join(p.text for p in m.content if p.type == "text")
            calls = [
                {
                    "id": p.id,
                    "type": "function",
                    "function": {"name": p.name, "arguments": json.dumps(p.input, ensure_ascii=False)},
                }
                for p in m.content if p.type == "tool_use"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            elif not text:
                msg["content"] = ""
            out.append(msg)
            continue

        parts: list[dict[str, Any]] = []
        for p in m.content:
            if p.type == "tool_result":
                out.append({"role": "tool", "tool_call_id": p.tool_use_id, "content": result_text(p)})
            elif p.type == "text":
                parts.append({"type": "text", "text": p.text})
            elif p.type == "image_url":
                parts.append({"type": "image_url", "image_url": {"url": p.url}})
        if parts:
            out.append({"role": "user" if m.role == "tool" else m.role, "content": parts})
    return out


class StreamedToolCalls:
    """Rebuilds tool calls from OpenAI-style streaming deltas.

    OpenAI-compatible APIs stream a call in pieces keyed by ``index``: the
    first piece carries the id and name, later pieces only fragments of the
    JSON arguments. Reading the first piece alone (as the OpenAI stream did)
    gave every streamed call empty arguments.
    """

    def __init__(self) -> None:
        self._calls: dict[int, dict[str, Any]] = {}

    def add(self, index: int | None, call_id: str | None = None,
            name: str | None = None, arguments: str | None = None) -> None:
        slot = self._calls.setdefault(index or 0, {"id": "", "name": "", "args": []})
        if call_id:
            slot["id"] = call_id
        if name:
            slot["name"] = name
        if arguments:
            slot["args"].append(arguments)

    def finish(self) -> list[ToolCall]:
        calls = []
        for index in sorted(self._calls):
            slot = self._calls[index]
            if not slot["name"]:
                continue
            raw = "".join(slot["args"]).strip()
            try:
                args = json.loads(raw) if raw else {}
            except ValueError:
                args = {}
            calls.append(ToolCall(
                id=slot["id"] or f"call_{index}",
                name=slot["name"],
                arguments=args if isinstance(args, dict) else {},
            ))
        return calls
