"""
AgentRuntime — reusable base for all AI agents.

Every agent owns:
- provider / model preference
- system prompt
- registered tools
- memory scope
- execution policy (max rounds, timeout)
- permissions

Future agents inherit AgentRuntime and override hooks.

Usage::

    class ResearchAgent(AgentRuntime):
        async def on_tool_result(self, result: ToolResult) -> str | None:
            # post-process tool results
            return result.output

    agent  = ResearchAgent(config=AgentConfig(name="researcher", ...))
    result = await agent.run("Find the latest AI papers")
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any
from collections.abc import AsyncGenerator

from app.ai.models import (
    CompletionRequest, CompletionResponse, Message, ToolSchema,
)
from app.ai.tool_messages import assistant_tool_message, tool_results_message
from app.core.ai.skills import compose_skill_system, DEFAULT_AGENT_SKILLS
from app.core.ai.tools.executor import ToolResult, executor as default_executor
from app.core.ai.memory.types import MemoryType
import contextlib

log = logging.getLogger(__name__)


@dataclass
class AgentConfig:
    name:            str
    system_prompt:   str          = ""
    provider_id:     str | None = None
    model:           str | None = None
    max_tokens:      int           = 4096
    temperature:     float         = 0.7
    max_rounds:      int           = 8         # agentic loop limit
    timeout_s:       float         = 120.0
    memory_type:     MemoryType    = MemoryType.agent
    tools:           list[str]     = field(default_factory=list)   # tool names to enable
    memory_enabled:  bool          = False
    conversation_id: str | None = None
    agent_id:        str | None = None
    skill_ids:       list[str] | None = None  # None: built-in defaults; []: disable
    metadata:        dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentRunResult:
    success:      bool
    content:      str
    tool_calls:   list[dict] = field(default_factory=list)
    rounds:       int        = 0
    error:        str | None = None
    conversation_id: str | None = None
    usage:        dict | None = None


class AgentRuntime:
    """
    Base agent execution runtime.

    Subclass to override hooks and add domain-specific behaviour.
    All AI calls go through the platform registry — no direct provider imports.
    """

    def __init__(
        self,
        config: AgentConfig,
        pool=None,
        executor=None,
    ) -> None:
        self.config   = config
        self._pool    = pool
        self._executor = executor or default_executor
        self._run_id   = str(uuid.uuid4())

    # ── Hooks (override in subclasses) ────────────────────────────────────────

    async def on_start(self, prompt: str) -> str:
        """Called with the user prompt before the first LLM call. Return enriched prompt."""
        return prompt

    async def on_tool_result(self, result: ToolResult) -> str | None:
        """Called after each tool execution. Return a comment to inject or None."""
        return None

    async def on_response(self, response: CompletionResponse) -> None:
        """Called with each LLM response before continuing the loop."""

    async def on_complete(self, result: AgentRunResult) -> None:
        """Called when the agent run finishes (success or error)."""

    # ── Primary API ───────────────────────────────────────────────────────────

    async def run(
        self,
        prompt: str,
        *,
        user_id: str | None = None,
        org_id: str | None = None,
    ) -> AgentRunResult:
        """
        Run the agent until done or max_rounds reached.
        Returns a structured AgentRunResult.
        """
        from app.core.ai.registry.registry import platform_registry
        from app.ai.models import ProviderID

        prompt = await self.on_start(prompt)

        # Resolve tools
        tool_schemas: list[ToolSchema] = []
        if self.config.tools:
            from app.ai.tools import tool_available_to_org
            for name in self.config.tools:
                schema = self._executor.get_schema(name)
                # Never offer another organization's plugin tool; the
                # executor refuses it too (org_id below).
                if schema and tool_available_to_org(name, org_id):
                    tool_schemas.append(schema)

        # config.tools declares what this agent MAY use — that alone was
        # only ever advisory (it just shapes what's offered to the
        # provider). A returned tool_calls entry is re-checked against it
        # via allowed_tools= below before execution, since a hallucinated
        # or prompt-injected tool_call could otherwise name ANY tool in
        # the platform-wide registry, including another org's plugin.
        allowed_tools = set(self.config.tools)

        messages: list[Message] = [Message(role="user", content=prompt)]
        system = compose_skill_system(
            self.config.system_prompt or None,
            self.config.skill_ids if self.config.skill_ids is not None
            else DEFAULT_AGENT_SKILLS.get(self.config.name, ()),
        )
        all_tool_calls: list[dict] = []
        last_response: CompletionResponse | None = None
        rounds = 0

        try:
            for round_num in range(self.config.max_rounds):
                rounds = round_num + 1

                provider_enum = None
                if self.config.provider_id:
                    with contextlib.suppress(ValueError):
                        provider_enum = ProviderID(self.config.provider_id)

                req = CompletionRequest(
                    messages=messages,
                    system=system,
                    provider=provider_enum,
                    model=self.config.model,
                    max_tokens=self.config.max_tokens,
                    temperature=self.config.temperature,
                    tools=tool_schemas or None,
                    timeout=self.config.timeout_s,
                    memory_enabled=self.config.memory_enabled,
                    conversation_id=self.config.conversation_id,
                )

                resp, provider_used = await platform_registry.complete_with_events(
                    req, request_id=self._run_id
                )
                last_response = resp
                await self.on_response(resp)

                # No tool calls → done
                if not resp.tool_calls:
                    break

                # Execute tool calls. The assistant turn must carry its
                # tool_use parts and the results their call ids, or the
                # provider rejects the next round (app/ai/tool_messages.py).
                results: list[tuple[str, str, bool]] = []
                comments: list[Message] = []

                for tc in resp.tool_calls:
                    all_tool_calls.append(tc.model_dump())
                    result = await self._executor.execute(
                        tc.name, tc.arguments,
                        call_id=tc.id, user_id=user_id,
                        allowed_tools=allowed_tools, org_id=org_id,
                    )
                    comment = await self.on_tool_result(result)
                    results.append((tc.id, result.to_message_content(), not result.success))
                    if comment:
                        comments.append(Message(role="user", content=comment))

                messages = messages + [
                    assistant_tool_message(resp.content, resp.tool_calls),
                    tool_results_message(results),
                    *comments,
                ]

            result = AgentRunResult(
                success=True,
                content=last_response.content if last_response else "",
                tool_calls=all_tool_calls,
                rounds=rounds,
                conversation_id=self.config.conversation_id,
                usage=last_response.usage.model_dump() if last_response else None,
            )

        except Exception as exc:
            log.error("AgentRuntime[%s] failed: %s", self.config.name, exc)
            result = AgentRunResult(
                success=False,
                content="",
                rounds=rounds,
                error=str(exc),
            )

        await self.on_complete(result)
        return result

    async def stream(
        self,
        prompt: str,
        *,
        user_id: str | None = None,
        org_id: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """
        Streaming variant — yields SSE-compatible dicts.
        Tool calls are still executed server-side between stream segments.
        """
        from app.core.ai.registry.registry import platform_registry
        from app.ai.models import ProviderID

        prompt = await self.on_start(prompt)
        messages: list[Message] = [Message(role="user", content=prompt)]
        system = compose_skill_system(
            self.config.system_prompt or None,
            self.config.skill_ids if self.config.skill_ids is not None
            else DEFAULT_AGENT_SKILLS.get(self.config.name, ()),
        )

        tool_schemas: list[ToolSchema] = []
        if self.config.tools:
            from app.ai.tools import tool_available_to_org
            for name in self.config.tools:
                schema = self._executor.get_schema(name)
                # Never offer another organization's plugin tool; the
                # executor refuses it too (org_id below).
                if schema and tool_available_to_org(name, org_id):
                    tool_schemas.append(schema)
        allowed_tools = set(self.config.tools)

        for _round_num in range(self.config.max_rounds):
            provider_enum = None
            if self.config.provider_id:
                with contextlib.suppress(ValueError):
                    provider_enum = ProviderID(self.config.provider_id)

            req = CompletionRequest(
                messages=messages,
                system=system,
                provider=provider_enum,
                model=self.config.model,
                max_tokens=self.config.max_tokens,
                temperature=self.config.temperature,
                tools=tool_schemas or None,
                timeout=self.config.timeout_s,
            )

            accumulated_tools = []
            round_text = ""
            async for chunk in platform_registry.stream_with_events(req):
                yield chunk.model_dump()
                if chunk.type == "delta" and chunk.text:
                    round_text += chunk.text
                if chunk.type == "tool_call" and chunk.tool_call:
                    accumulated_tools.append(chunk.tool_call)

            if not accumulated_tools:
                break

            # Execute tool calls and continue
            results: list[tuple[str, str, bool]] = []
            for tc in accumulated_tools:
                result = await self._executor.execute(
                    tc.name, tc.arguments, call_id=tc.id, user_id=user_id,
                    allowed_tools=allowed_tools, org_id=org_id,
                )
                yield {"type": "tool_result", "tool_name": tc.name, "result": result.output}
                results.append((tc.id, result.to_message_content(), not result.success))

            messages = messages + [
                assistant_tool_message(round_text, accumulated_tools),
                tool_results_message(results),
            ]
