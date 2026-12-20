"""
Provider wire format for tool rounds (app/ai/tool_messages.py).

Each provider must receive the assistant tool request and the tool results in
the shape its API accepts. No network calls and no API keys.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

import json
from types import SimpleNamespace

from app.ai.models import Message, TextPart, ToolCall
from app.ai.providers.anthropic import _to_sdk_messages as anthropic_messages
from app.ai.providers.gemini import _split_parts, _to_gemini_contents
from app.ai.providers.openai import _to_sdk_messages as openai_messages
from app.ai.tool_messages import (
    StreamedToolCalls, assistant_tool_message, to_openai_chat, tool_names_by_id, tool_results_message,
)
from app.core.ai.providers import groq, openrouter


def _round(text="", *, error=False, result='{"time": "10:00"}'):
    return [
        Message(role="user", content="كم الساعة؟"),
        assistant_tool_message(text, [ToolCall(id="toolu_1", name="get_current_time", arguments={"tz": "Asia/Dubai"})]),
        tool_results_message([("toolu_1", result, error)]),
    ]


# ── Anthropic ────────────────────────────────────────────────────────────────

def test_anthropic_tool_results_travel_in_a_user_turn():
    out = anthropic_messages(_round())
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert out[1]["content"] == [{"type": "tool_use", "id": "toolu_1", "name": "get_current_time",
                                  "input": {"tz": "Asia/Dubai"}}]
    assert out[2]["content"] == [{"type": "tool_result", "tool_use_id": "toolu_1",
                                  "content": '{"time": "10:00"}', "is_error": False}]


def test_anthropic_keeps_round_text_and_marks_errors():
    out = anthropic_messages(_round("Checking", error=True, result='{"error": "boom"}'))
    assert out[1]["content"][0] == {"type": "text", "text": "Checking"}
    assert out[2]["content"][0]["is_error"] is True


def test_anthropic_drops_empty_assistant_turns_and_empty_text_blocks():
    msgs = [
        Message(role="user", content="hi"),
        Message(role="assistant", content=""),
        Message(role="assistant", content=[TextPart(text=""), TextPart(text="ok")]),
    ]
    out = anthropic_messages(msgs)
    assert out == [{"role": "user", "content": "hi"},
                   {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]


def test_anthropic_legacy_tool_string_becomes_user_text():
    out = anthropic_messages([Message(role="tool", content="42", name="calculate")])
    assert out == [{"role": "user", "content": "Result of tool calculate:\n42"}]


# ── OpenAI-compatible (OpenAI, Groq, OpenRouter) ─────────────────────────────

def test_openai_assistant_turn_carries_tool_calls():
    out = to_openai_chat(_round())
    call = out[1]
    assert call["role"] == "assistant" and call["content"] is None
    assert call["tool_calls"] == [{"id": "toolu_1", "type": "function", "function": {
        "name": "get_current_time", "arguments": json.dumps({"tz": "Asia/Dubai"})}}]
    assert out[2] == {"role": "tool", "tool_call_id": "toolu_1", "content": '{"time": "10:00"}'}


def test_openai_each_result_gets_its_own_tool_message():
    msgs = [
        assistant_tool_message("", [ToolCall(id="a", name="x", arguments={}),
                                    ToolCall(id="b", name="y", arguments={})]),
        tool_results_message([("a", "1", False), ("b", "2", True)]),
    ]
    out = to_openai_chat(msgs)
    assert [(m["role"], m.get("tool_call_id")) for m in out[1:]] == [("tool", "a"), ("tool", "b")]


def test_openai_arabic_arguments_are_not_escaped():
    msgs = [assistant_tool_message("", [ToolCall(id="a", name="search", arguments={"q": "مطاعم دبي"})])]
    assert "مطاعم دبي" in to_openai_chat(msgs)[0]["tool_calls"][0]["function"]["arguments"]


def test_openai_plain_and_legacy_messages():
    out = to_openai_chat([
        Message(role="system", content="be brief"),
        Message(role="user", content="hi"),
        Message(role="tool", content="42", name="calculate"),
    ])
    assert out == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"},
                   {"role": "user", "content": "Result of tool calculate:\n42"}]


def test_openai_groq_and_openrouter_share_one_converter():
    msgs = _round("Checking")
    expected = to_openai_chat(msgs)
    assert openai_messages(msgs) == expected
    assert groq._to_messages(msgs) == expected
    assert openrouter._to_messages(msgs) == expected


# ── Gemini ───────────────────────────────────────────────────────────────────

def test_gemini_function_call_and_named_function_response():
    out = _to_gemini_contents(_round())
    assert out[1] == {"role": "model", "parts": [
        {"function_call": {"name": "get_current_time", "args": {"tz": "Asia/Dubai"}}}]}
    assert out[2] == {"role": "user", "parts": [
        {"function_response": {"name": "get_current_time", "response": {"time": "10:00"}}}]}


def test_gemini_non_json_and_error_results_are_wrapped():
    plain = _to_gemini_contents(_round(result="10:00"))[2]["parts"][0]["function_response"]
    assert plain["response"] == {"result": "10:00"}
    err = _to_gemini_contents(_round(error=True, result="timed out"))[2]["parts"][0]["function_response"]
    assert err["response"] == {"error": "timed out"}


def test_gemini_reads_function_calls_without_touching_response_text():
    fc = SimpleNamespace(name="get_current_time", args={"tz": "Asia/Dubai"})
    text, calls = _split_parts([SimpleNamespace(function_call=None, text="ok "),
                                SimpleNamespace(function_call=fc, text="")])
    assert text == "ok "
    assert [(c.name, c.arguments) for c in calls] == [("get_current_time", {"tz": "Asia/Dubai"})]
    assert calls[0].id.startswith("get_current_time_")


def test_tool_names_by_id_maps_every_call():
    assert tool_names_by_id(_round()) == {"toolu_1": "get_current_time"}


# ── Streamed OpenAI-style tool calls ─────────────────────────────────────────

def test_streamed_argument_fragments_are_joined():
    acc = StreamedToolCalls()
    acc.add(0, "call_a", "search", "")
    acc.add(0, None, None, '{"q": "مطا')
    acc.add(0, None, None, 'عم"}')
    [call] = acc.finish()
    assert (call.id, call.name, call.arguments) == ("call_a", "search", {"q": "مطاعم"})


def test_streamed_parallel_calls_keep_their_order():
    acc = StreamedToolCalls()
    acc.add(1, "c2", "b", "{}")
    acc.add(0, "c1", "a", '{"x": 1}')
    assert [(c.id, c.name, c.arguments) for c in acc.finish()] == [("c1", "a", {"x": 1}), ("c2", "b", {})]


def test_streamed_broken_json_gives_empty_arguments_not_a_crash():
    acc = StreamedToolCalls()
    acc.add(None, None, "a", '{"x": ')
    acc.add(5, "nameless", None, "{}")
    [call] = acc.finish()
    assert (call.id, call.arguments) == ("call_0", {})
