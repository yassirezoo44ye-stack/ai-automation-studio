"""
Google Gemini provider implementation.
All Gemini-specific API calls are isolated to this file.
"""
from __future__ import annotations

import base64
import logging
import re
import uuid
from typing import Any
from collections.abc import AsyncGenerator

from app.ai.models import (
    CompletionRequest, CompletionResponse, StreamChunk,
    ToolCall, UsageStats, Message,
)
from app.ai.providers.base import BaseProvider
from app.ai.tool_messages import result_text, tool_names_by_id

log = logging.getLogger(__name__)

_PRICING: dict[str, tuple[float, float]] = {
    "gemini-2.5-pro":      (1.25 / 1e6, 10.0 / 1e6),
    "gemini-2.5-flash":    (0.075/ 1e6, 0.3  / 1e6),
    "gemini-2.0-flash":    (0.1  / 1e6, 0.4  / 1e6),
    "gemini-1.5-pro":      (1.25 / 1e6, 5.0  / 1e6),
    "gemini-1.5-flash":    (0.075/ 1e6, 0.3  / 1e6),
}
_DEFAULT_MODEL = "gemini-2.5-flash"


_DATA_URI_RE = re.compile(r"^data:([^;]+);base64,(.+)$", re.DOTALL)


def _image_part(url: str) -> dict[str, Any]:
    """Convert an image_url string to the Gemini API part dict.

    Supports:
      - data: URIs  → inline_data (base64)
      - https://    → file_data with httpUri (Gemini 2.x supports arbitrary HTTPS)
      - gs://       → file_data with fileUri (Google Cloud Storage)
    """
    m = _DATA_URI_RE.match(url)
    if m:
        mime_type, b64_data = m.group(1), m.group(2)
        # Validate base64 silently; pass the raw string if decoding fails
        try:
            base64.b64decode(b64_data, validate=True)
        except Exception:
            log.warning("gemini: malformed base64 data URI, skipping image part")
            return {}
        return {"inline_data": {"mime_type": mime_type, "data": b64_data}}

    if url.startswith("gs://"):
        return {"file_data": {"file_uri": url}}

    if url.startswith("https://") or url.startswith("http://"):
        # Gemini 2.x file_data accepts arbitrary HTTPS image URLs via httpUri.
        return {"file_data": {"file_uri": url}}

    log.warning("gemini: unsupported image URL scheme, skipping image part: %.80s", url)
    return {}


def _function_response(name: str, text: str, is_error: bool) -> dict[str, Any]:
    """Gemini wants a JSON object as the function response."""
    import json
    try:
        parsed = json.loads(text) if text else {}
    except (ValueError, TypeError):
        parsed = None
    payload: dict[str, Any] = parsed if isinstance(parsed, dict) else {"result": text}
    if is_error and "error" not in payload:
        payload = {"error": text}
    return {"function_response": {"name": name, "response": payload}}


def _to_gemini_contents(messages: list[Message]) -> list[dict[str, Any]]:
    """Convert gateway messages to Gemini ``contents``.

    Tool rounds (app/ai/tool_messages.py) become ``function_call`` parts on
    the model turn and ``function_response`` parts on the following user turn,
    so Gemini sees what it asked for and what came back.
    """
    names = tool_names_by_id(messages)
    contents = []
    for m in messages:
        if m.role == "system":
            continue
        role = "model" if m.role == "assistant" else "user"
        if isinstance(m.content, str):
            if m.role == "tool":
                label = f"Result of tool {m.name}" if m.name else "Tool result"
                parts: list[dict[str, Any]] = [{"text": f"{label}:\n{m.content}"}]
            else:
                parts = [{"text": m.content}]
        else:
            parts = []
            for p in m.content:
                if p.type == "text":
                    if p.text:
                        parts.append({"text": p.text})
                elif p.type == "image_url":
                    img = _image_part(p.url)
                    if img:
                        parts.append(img)
                elif p.type == "tool_use":
                    parts.append({"function_call": {"name": p.name, "args": dict(p.input or {})}})
                elif p.type == "tool_result":
                    name = names.get(p.tool_use_id, p.tool_use_id)
                    parts.append(_function_response(name, result_text(p), p.is_error))
            if not parts:
                parts = [{"text": ""}]
        contents.append({"role": role, "parts": parts})
    return contents


def _split_parts(parts) -> tuple[str, list[ToolCall]]:
    """Text and function calls of a Gemini response or stream chunk.

    ``response.text`` raises ValueError when a candidate holds only a
    function call, which is exactly the tool-calling case, so read the
    parts one by one instead.
    """
    text = ""
    calls: list[ToolCall] = []
    for part in parts or []:
        fc = getattr(part, "function_call", None)
        if fc and getattr(fc, "name", ""):
            calls.append(ToolCall(
                id=f"{fc.name}_{uuid.uuid4().hex[:8]}",
                name=fc.name,
                arguments=dict(fc.args or {}),
            ))
            continue
        piece = getattr(part, "text", "")
        if isinstance(piece, str):
            text += piece
    return text, calls


def _response_parts(resp) -> list:
    try:
        return list(resp.candidates[0].content.parts) if resp.candidates else []
    except (AttributeError, IndexError):
        return list(getattr(resp, "parts", None) or [])


def _to_gemini_tools(tools: list) -> list[dict[str, Any]]:
    return [{
        "function_declarations": [
            {
                "name":        t.name,
                "description": t.description,
                "parameters":  t.parameters,
            }
            for t in tools
        ]
    }]


class GeminiProvider(BaseProvider):
    provider_id = "gemini"

    def _env_key(self) -> str:
        return "GEMINI_API_KEY"

    def _get_client(self):  # type: ignore[return]
        try:
            import google.generativeai as genai  # type: ignore[import]
            genai.configure(api_key=self._api_key())
            return genai
        except ImportError as e:
            raise RuntimeError(
                "google-generativeai package not installed. "
                "Run: pip install google-generativeai"
            ) from e

    def default_model(self) -> str:
        return _DEFAULT_MODEL

    def cost_per_token(self, model: str) -> tuple[float, float]:
        for prefix, pricing in _PRICING.items():
            if model.startswith(prefix):
                return pricing
        return _PRICING[_DEFAULT_MODEL]

    def _build_config(self, request: CompletionRequest) -> dict[str, Any]:
        cfg: dict[str, Any] = {
            "max_output_tokens": request.max_tokens,
            "temperature":       request.temperature,
        }
        if request.top_p is not None:
            cfg["top_p"] = request.top_p
        return cfg

    def _extract_system(self, messages: list[Message], override: str | None) -> str | None:
        if override:
            return override
        for m in messages:
            if m.role == "system":
                return m.content if isinstance(m.content, str) else None
        return None

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        import google.generativeai as genai  # type: ignore[import]
        from google.generativeai.types import GenerationConfig  # type: ignore[import]

        genai.configure(api_key=self._api_key())
        model_name = self.resolve_model(request.model)

        system = self._extract_system(request.messages, request.system)
        model = genai.GenerativeModel(
            model_name=model_name,
            system_instruction=system,
            generation_config=GenerationConfig(**self._build_config(request)),
            tools=_to_gemini_tools(request.tools) if request.tools else None,
        )

        contents = _to_gemini_contents(request.messages)
        resp = await model.generate_content_async(contents)

        content_text, tool_calls = _split_parts(_response_parts(resp))

        meta = resp.usage_metadata
        input_tokens  = meta.prompt_token_count     if meta else 0
        output_tokens = meta.candidates_token_count if meta else 0
        cost = self.calculate_cost(model_name, input_tokens, output_tokens)

        return CompletionResponse(
            id=f"gemini-{id(resp)}",
            content=content_text,
            tool_calls=tool_calls,
            finish_reason=str(resp.candidates[0].finish_reason) if resp.candidates else "stop",
            usage=UsageStats(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=input_tokens + output_tokens,
                cost_usd=cost,
                provider=self.provider_id,
                model=model_name,
            ),
        )

    async def stream(
        self, request: CompletionRequest
    ) -> AsyncGenerator[StreamChunk, None]:
        import google.generativeai as genai  # type: ignore[import]
        from google.generativeai.types import GenerationConfig  # type: ignore[import]

        genai.configure(api_key=self._api_key())
        model_name = self.resolve_model(request.model)
        system = self._extract_system(request.messages, request.system)

        model = genai.GenerativeModel(
            model_name=model_name,
            system_instruction=system,
            generation_config=GenerationConfig(**self._build_config(request)),
            tools=_to_gemini_tools(request.tools) if request.tools else None,
        )

        contents = _to_gemini_contents(request.messages)
        input_tokens = output_tokens = 0

        async for chunk in await model.generate_content_async(contents, stream=True):
            text, calls = _split_parts(_response_parts(chunk))
            if text:
                yield StreamChunk(type="delta", text=text)
            for call in calls:
                yield StreamChunk(type="tool_call", tool_call=call)
            if chunk.usage_metadata:
                meta = chunk.usage_metadata
                input_tokens  = meta.prompt_token_count     or input_tokens
                output_tokens = meta.candidates_token_count or output_tokens

        cost = self.calculate_cost(model_name, input_tokens, output_tokens)
        yield StreamChunk(
            type="usage",
            usage=UsageStats(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=input_tokens + output_tokens,
                cost_usd=cost,
                provider=self.provider_id,
                model=model_name,
            ),
        )
        yield StreamChunk(type="done")
