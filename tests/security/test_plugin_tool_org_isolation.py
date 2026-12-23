"""
Security Regression — a plugin tool runs only for its installing organization.

A plugin tool executes in its installation's sandbox with that
installation's config and secrets. The allowed_tools check alone is built
from the request (an agent's configured tool names), so org B could list
org A's plugin tool by name and run it. ToolExecutor now refuses a plugin
tool unless the caller's org owns the installation; built-ins stay shared.
"""
from __future__ import annotations

import uuid

import pytest

from app.core.ai.tools.executor import ToolExecutor


def _register_plugin_tool(owner: str):
    from app.ai.models import ToolSchema
    from app.ai.tools import register_tool

    name = f"plugin_probe_{uuid.uuid4().hex[:8]}"
    calls: list[dict] = []

    async def fn(**kwargs):
        calls.append(kwargs)
        return "ran"

    register_tool(
        ToolSchema(name=name, description="d", parameters={"type": "object", "properties": {}}),
        fn, owner=owner,
    )
    return name, calls


@pytest.fixture
def installation():
    """A loaded plugin installation owned by org A."""
    from app.sandbox import get_sandbox_manager

    manager = get_sandbox_manager()
    installation_id = str(uuid.uuid4())
    org_a = str(uuid.uuid4())
    manager._org_ids[installation_id] = org_a
    try:
        yield installation_id, org_a
    finally:
        manager._org_ids.pop(installation_id, None)


class TestPluginToolOrgIsolation:
    @pytest.mark.asyncio
    async def test_other_org_cannot_run_plugin_tool_even_when_allowed(self, installation):
        from app.ai.tools import unregister_tool

        installation_id, _org_a = installation
        name, calls = _register_plugin_tool(installation_id)
        try:
            result = await ToolExecutor().execute(
                name, {}, allowed_tools={name}, org_id=str(uuid.uuid4()),
            )
            assert result.success is False
            assert "another organization" in (result.error or "")
            assert calls == []
        finally:
            unregister_tool(name)

    @pytest.mark.asyncio
    async def test_owning_org_runs_its_plugin_tool(self, installation):
        from app.ai.tools import unregister_tool

        installation_id, org_a = installation
        name, calls = _register_plugin_tool(installation_id)
        try:
            result = await ToolExecutor().execute(name, {}, allowed_tools={name}, org_id=org_a)
            assert result.success is True
            assert calls == [{}]
        finally:
            unregister_tool(name)

    @pytest.mark.asyncio
    async def test_plugin_tool_refused_without_caller_org(self, installation):
        from app.ai.tools import unregister_tool

        installation_id, _org_a = installation
        name, calls = _register_plugin_tool(installation_id)
        try:
            result = await ToolExecutor().execute(name, {}, allowed_tools={name})
            assert result.success is False
            assert calls == []
        finally:
            unregister_tool(name)

    @pytest.mark.asyncio
    async def test_plugin_tool_refused_when_installation_not_loaded(self):
        from app.ai.tools import unregister_tool

        name, calls = _register_plugin_tool(str(uuid.uuid4()))
        try:
            result = await ToolExecutor().execute(
                name, {}, allowed_tools={name}, org_id=str(uuid.uuid4()),
            )
            assert result.success is False
            assert calls == []
        finally:
            unregister_tool(name)

    @pytest.mark.asyncio
    async def test_builtin_tool_still_runs_for_any_org(self):
        result = await ToolExecutor().execute(
            "calculate", {"expression": "2 + 3"},
            allowed_tools={"calculate"}, org_id=str(uuid.uuid4()),
        )
        assert result.success is True
        assert "5" in result.output

    def test_other_orgs_plugin_tool_is_not_offered(self, installation):
        from app.ai.tools import tool_available_to_org, unregister_tool

        installation_id, org_a = installation
        name, _ = _register_plugin_tool(installation_id)
        try:
            assert tool_available_to_org(name, org_a) is True
            assert tool_available_to_org(name, str(uuid.uuid4())) is False
            assert tool_available_to_org(name, None) is False
            assert tool_available_to_org("calculate", None) is True
        finally:
            unregister_tool(name)
