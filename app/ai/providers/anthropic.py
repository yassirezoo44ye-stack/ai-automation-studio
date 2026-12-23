"""
Anthropic (Claude) provider implementation.
All Anthropic-specific API calls are isolated to this file.

Every Anthropic SDK exception is classified into a normalized AIProviderError
before being re-raised so that the registry and gateway can make routing and
HTTP-status decisions without parsing opaque exception messages.
"""
from __future__ import annotations

from typing import Any
from collections.abc import AsyncGenerator

import anthropic as sdk

from app.ai.errors import AIProviderError, AIProviderErrorCode
from app.ai.models import (
    CompletionRequest, CompletionResponse, StreamChunk,
    ToolCall, UsageStats, Message,
)
from app.ai.providers.base import BaseProvider
from app.ai.tool_messages import result_text

# ── Pricing (USD per token) — update when pricing changes ────────────────────
_PRICING: dict[str, tuple[float, float]] = {
    "claude-opus-4-8":             (15.0 / 1e6,  75.0 / 1e6),
    "claude-sonnet-5":             (3.0  / 1e6,  15.0 / 1e6),
    "claude-sonnet-4-6":           (3.0  / 1e6,  15.0 / 1e6),
    "claude-haiku-4-5-20251001":   (0.25 / 1e6,  1.25 / 1e6),
}
_DEFAULT_MODEL = "claude-sonnet-4-6"


def _to_sdk_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """Convert gateway messages to Anthropic SDK format.

    Anthropic has no ``tool`` role: tool results travel as ``tool_result``
    blocks inside a ``user`` turn, right after the assistant turn that holds
    the matching ``tool_use`` blocks (see app/ai/tool_messages.py). Empty
    text blocks and empty assistant turns are rejected by the API, so they
    are dropped here.
    """
    result = []
    for m in messages:
        if m.role == "system":
            continue  # system handled separately
        role = "user" if m.role == "tool" else m.role
        if isinstance(m.content, str):
            if m.role == "tool":
                label = f"Result of tool {m.name}" if m.name else "Tool result"
                result.append({"role": "user", "content": f"{label}:\n{m.content}"})
            elif m.content or role == "user":
                result.append({"role": role, "content": m.content})
            continue
        parts = []
        for part in m.content:
            if part.type == "text":
                if part.text:
                    parts.append({"type": "text", "text": part.text})
            elif part.type == "image_url":
                parts.append({
                    "type":   "image",
                    "source": {"type": "url", "url": part.url},
                })
            elif part.type == "tool_use":
                parts.append({
                    "type":  "tool_use",
                    "id":    part.id,
                    "name":  part.name,
                    "input": part.input,
                })
            elif part.type == "tool_result":
                parts.append({
                    "type":        "tool_result",
                    "tool_use_id": part.tool_use_id,
                    "content":     result_text(part),
                    "is_error":    part.is_error,
                })
        if parts:
            result.append({"role": role, "content": parts})
    return result


def _extract_system(messages: list[Message], override: str | None) -> str | None:
    if override:
        return override
    for m in messages:
        if m.role == "system":
            return m.content if isinstance(m.content, str) else None
    return None


def _to_sdk_tools(tools: list) -> list[dict[str, Any]]:
    return [
        {
            "name":         t.name,
            "description":  t.description,
            "input_schema": t.parameters,
        }
        for t in tools
    ]


def _classify_sdk_error(exc: Exception, provider_id: str) -> AIProviderError:
    """
    Map every Anthropic SDK exception to a normalized AIProviderError.

    Critically, the error message is derived from the structured error body —
    NEVER from raw headers or kwargs that could contain the API key.
    The upstream request_id is preserved for server-side diagnostics.
    """
    request_id: str = getattr(exc, "request_id", "") or ""

    if isinstance(exc, sdk.BadRequestError):
        # HTTP 400 — check for the billing-specific message first.
        body = str(exc)
        if "credit balance is too low" in body or "insufficient_funds" in body:
            return AIProviderError(
                AIProviderErrorCode.BILLING_REQUIRED,
                provider=provider_id,
                message=(
                    "The Anthropic API credit balance is too low to process requests. "
                    "Add credits at console.anthropic.com/plans."
                ),
                retryable=False,
                request_id=request_id,
            )
        return AIProviderError(
            AIProviderErrorCode.INVALID_REQUEST,
            provider=provider_id,
            message=f"Anthropic rejected the request (HTTP 400): {exc}",
            retryable=False,
            request_id=request_id,
        )

    if isinstance(exc, sdk.AuthenticationError):
        return AIProviderError(
            AIProviderErrorCode.AUTHENTICATION_FAILED,
            provider=provider_id,
            message="Anthropic API key is invalid or has been revoked.",
            retryable=False,
            request_id=request_id,
        )

    if isinstance(exc, sdk.RateLimitError):
        return AIProviderError(
            AIProviderErrorCode.RATE_LIMITED,
            provider=provider_id,
            message="Anthropic rate limit exceeded. The request will be retried.",
            retryable=True,
            request_id=request_id,
        )

    if isinstance(exc, (sdk.APITimeoutError,)):
        return AIProviderError(
            AIProviderErrorCode.TIMEOUT,
            provider=provider_id,
            message="Anthropic API request timed out.",
            retryable=True,
            request_id=request_id,
        )

    if isinstance(exc, (sdk.InternalServerError, sdk.OverloadedError)):
        return AIProviderError(
            AIProviderErrorCode.PROVIDER_UNAVAILABLE,
            provider=provider_id,
            message=f"Anthropic service error: {type(exc).__name__}",
            retryable=True,
            request_id=request_id,
        )

    if isinstance(exc, sdk.APIConnectionError):
        return AIProviderError(
            AIProviderErrorCode.PROVIDER_UNAVAILABLE,
            provider=provider_id,
            message="Cannot reach Anthropic API — network or DNS error.",
            retryable=True,
            request_id=request_id,
        )

    # Any other AnthropicError (APIResponseValidationError, etc.)
    if isinstance(exc, sdk.AnthropicError):
        return AIProviderError(
            AIProviderErrorCode.UNKNOWN,
            provider=provider_id,
            message=f"Unexpected Anthropic error ({type(exc).__name__}).",
            retryable=True,
            request_id=request_id,
        )

    # Non-SDK exception (shouldn't reach here normally)
    return AIProviderError(
        AIProviderErrorCode.UNKNOWN,
        provider=provider_id,
        message=f"Unexpected error from Anthropic provider: {type(exc).__name__}",
        retryable=True,
        request_id=request_id,
    )


def _build_kwargs(request: CompletionRequest, model: str) -> dict[str, Any]:
    system = _extract_system(request.messages, request.system)
    kwargs: dict[str, Any] = {
        "model":      model,
        "max_tokens": request.max_tokens,
        "messages":   _to_sdk_messages(request.messages),
    }
    if system:
        kwargs["system"] = system
    if request.temperature is not None:
        kwargs["temperature"] = request.temperature
    if request.top_p is not None:
        kwargs["top_p"] = request.top_p
    if request.tools:
        kwargs["tools"] = _to_sdk_tools(request.tools)
    return kwargs


class AnthropicProvider(BaseProvider):
    provider_id = "anthropic"

    def _client(self) -> sdk.AsyncAnthropic:
        return sdk.AsyncAnthropic(api_key=self._api_key())

    def default_model(self) -> str:
        return _DEFAULT_MODEL

    def cost_per_token(self, model: str) -> tuple[float, float]:
        for prefix, pricing in _PRICING.items():
            if model.startswith(prefix):
                return pricing
        return _PRICING[_DEFAULT_MODEL]

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        model = self.resolve_model(request.model)
        client = self._client()
        kwargs = _build_kwargs(request, model)
        # Some deployed SDK versions (and all extended-thinking models) reject
        # temperature / top_p on messages.create().  Mirror the stream() workaround:
        # omit both and let the API use its own defaults (temperature=1.0).
        kwargs.pop("temperature", None)
        kwargs.pop("top_p", None)

        try:
            msg = await client.messages.create(**kwargs)
        except sdk.AnthropicError as exc:
            raise _classify_sdk_error(exc, self.provider_id) from exc
        except TypeError as exc:
            # Safety net: SDK validated a kwarg at the Python level (not an HTTP
            # error), so AnthropicError was never raised.  Treat as invalid request.
            raise AIProviderError(
                AIProviderErrorCode.INVALID_REQUEST,
                provider=self.provider_id,
                message=f"Anthropic SDK rejected request parameters: {exc}",
                retryable=False,
            ) from exc

        content_text = ""
        tool_calls: list[ToolCall] = []

        for block in msg.content:
            if hasattr(block, "text"):
                content_text += block.text
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id, name=block.name, arguments=block.input
                ))

        usage = UsageStats(
            input_tokens=msg.usage.input_tokens,
            output_tokens=msg.usage.output_tokens,
            total_tokens=msg.usage.input_tokens + msg.usage.output_tokens,
            cost_usd=self.calculate_cost(model, msg.usage.input_tokens, msg.usage.output_tokens),
            provider=self.provider_id,
            model=model,
        )
        return CompletionResponse(
            id=msg.id,
            content=content_text,
            tool_calls=tool_calls,
            finish_reason=msg.stop_reason or "stop",
            usage=usage,
        )

    async def stream(
        self, request: CompletionRequest
    ) -> AsyncGenerator[StreamChunk, None]:
        model = self.resolve_model(request.model)
        client = self._client()
        kwargs = _build_kwargs(request, model)
        # Neither messages.stream() nor messages.create() accepts temperature /
        # top_p in all deployed SDK versions (extended-thinking models also reject
        # them).  Both paths pop these keys; _build_kwargs() is kept unchanged so
        # callers can still express a preference and we strip it here safely.
        kwargs.pop("temperature", None)
        kwargs.pop("top_p", None)

        input_tokens = 0
        output_tokens = 0

        try:
            async with client.messages.stream(**kwargs) as stream:
                async for text in stream.text_stream:
                    yield StreamChunk(type="delta", text=text)
                    output_tokens += 1  # approximate; exact count below

                final = await stream.get_final_message()
                input_tokens  = final.usage.input_tokens
                output_tokens = final.usage.output_tokens

                # Emit any tool calls from final message
                for block in final.content:
                    if block.type == "tool_use":
                        yield StreamChunk(
                            type="tool_call",
                            tool_call=ToolCall(
                                id=block.id, name=block.name, arguments=block.input
                            ),
                        )
        except sdk.AnthropicError as exc:
            raise _classify_sdk_error(exc, self.provider_id) from exc

        cost = self.calculate_cost(model, input_tokens, output_tokens)
        yield StreamChunk(
            type="usage",
            usage=UsageStats(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=input_tokens + output_tokens,
                cost_usd=cost,
                provider=self.provider_id,
                model=model,
            ),
        )
        yield StreamChunk(type="done")
