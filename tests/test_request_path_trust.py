"""No command or agent turns a path from the request into a filesystem path.

Covers the CodeQL "uncontrolled data used in path expression" findings in
app/commands/runner.py and app/execution/platform/artifacts.py, and the same
pattern in build/deploy/inspect commands and the build/deploy agents: any
signed-in user could name another tenant's project or any server directory.
"""
import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.base import AgentContext
from app.commands.context import CommandContext

UID = str(uuid.uuid4())


def run(coro):
    return asyncio.run(coro)


def _ctx(**kw):
    base = dict(command="x", user_id=UID)
    base.update(kw)
    return CommandContext(**base)


# ── Runner ────────────────────────────────────────────────────────────────

def test_runner_ignores_workspace_paths_from_the_request(tmp_path):
    from app.commands.registry import CommandRegistry
    from app.commands.runner import CommandRunner

    seen = {}

    async def handler(ctx):
        seen["ctx"] = ctx
        from app.commands.result import CommandResult
        return CommandResult.ok("probe", output="ok")

    registry = CommandRegistry()
    registry.register("probe", handler, description="", usage="")
    runner = CommandRunner(registry)
    run(runner.execute_parsed("probe", [str(tmp_path)], {"workspace": "/etc", "project": "p1"}, user_id=UID))
    assert seen["ctx"].workspace is None
    assert seen["ctx"].project_id == "p1"


# ── build / deploy / inspect commands ─────────────────────────────────────

def test_build_without_a_project_does_nothing_even_with_a_path(tmp_path):
    from app.commands.builtin.build_cmd import build_handler

    (tmp_path / "secret.txt").write_text("x")
    result = run(build_handler(_ctx(command="build", args=[str(tmp_path)], flags={"output": str(tmp_path / "out")})))
    assert not result.success
    assert result.error_code == "MISSING_PROJECT"
    assert not (tmp_path / "out").exists()


def test_build_without_identity_is_refused():
    from app.commands.builtin.build_cmd import build_handler

    result = run(build_handler(_ctx(command="build", user_id=None, project_id="p1")))
    assert result.error_code == "UNAUTHENTICATED"


def test_build_zips_the_callers_own_project_into_dist(tmp_path):
    from app.commands.builtin import build_cmd

    ws = tmp_path / "workspaces" / "proj1"
    ws.mkdir(parents=True)
    (ws / "index.html").write_text("<h1>hi</h1>")
    with patch("app.core.project_access.owned_project_workspace", AsyncMock(return_value=ws)) as owned:
        result = run(build_cmd.build_handler(_ctx(command="build", project_id="proj1",
                                                  flags={"output": str(tmp_path / "elsewhere")})))
    owned.assert_awaited_once_with(UID, "proj1")
    assert result.success, result.output
    assert result.data["zip_path"].startswith(str(tmp_path / "workspaces" / "dist"))
    assert not (tmp_path / "elsewhere").exists()


def test_inspect_workspace_needs_an_owned_project(tmp_path):
    from app.commands.builtin.inspect_cmd import _inspect_workspace

    result = run(_inspect_workspace(_ctx(command="inspect", args=["workspace", "/etc"])))
    assert not result.success
    assert "/etc" not in result.output


def test_inspect_execution_only_shows_the_callers_own(monkeypatch):
    from app.commands.builtin.inspect_cmd import _inspect_execution
    from app.routers import runtime_api

    monkeypatch.setitem(runtime_api._executions, "exec-mine", {"owner_uid": UID})
    monkeypatch.setitem(runtime_api._executions, "exec-theirs", {"owner_uid": str(uuid.uuid4())})

    theirs = run(_inspect_execution(_ctx(command="inspect", args=["execution", "exec-theirs"])))
    missing = run(_inspect_execution(_ctx(command="inspect", args=["execution", "../../etc"])))
    assert theirs.error_code == missing.error_code == "NOT_FOUND"
    assert theirs.output == missing.output

    with patch("app.execution.platform.artifacts._ARTIFACT_ROOT", __import__("pathlib").Path("/nonexistent-root")):
        mine = run(_inspect_execution(_ctx(command="inspect", args=["execution", "exec-mine"])))
    assert mine.success


@pytest.mark.parametrize("bad", ["../x", "a/b", "..", "", "a\\b", "x" * 101])
def test_artifact_system_rejects_ids_that_are_not_one_path_segment(tmp_path, bad):
    from app.execution.platform.artifacts import ArtifactSystem

    with pytest.raises(ValueError):
        ArtifactSystem(bad, root=tmp_path)


# ── build / deploy agents ─────────────────────────────────────────────────

def _agent_ctx(**kw):
    base = dict(input="x", args="", kernel=None, memory=None, run_id="r1", user_id=UID, project_id="proj1")
    base.update(kw)
    ctx = AgentContext(**base)
    ctx.step = AsyncMock()
    return ctx


def test_build_agent_ignores_request_paths_and_needs_admin(tmp_path):
    from app.agents.builtin.build_agent import BuildAgent

    ws = tmp_path / "proj1"
    ws.mkdir()
    (ws / "package.json").write_text("{}")
    spawn = AsyncMock()
    with patch("app.core.project_access.owned_project_workspace", AsyncMock(return_value=ws)), \
         patch("app.core.project_access.is_platform_admin", AsyncMock(return_value=False)), \
         patch("asyncio.create_subprocess_exec", spawn):
        result = run(BuildAgent().execute(_agent_ctx(args="/etc", workspace="/etc")))
    assert not result.success
    assert "admin" in result.output.lower()
    spawn.assert_not_called()


def test_build_agent_without_project_is_refused():
    from app.agents.builtin.build_agent import BuildAgent

    result = run(BuildAgent().execute(_agent_ctx(project_id=None, args="/etc")))
    assert not result.success


def test_deploy_agent_uses_the_owned_project_and_only_zips_for_non_admins(tmp_path):
    from app.agents.builtin.deploy_agent import DeployAgent

    ws = tmp_path / "proj1"
    ws.mkdir()
    agent = DeployAgent()
    zipped = AsyncMock(return_value=None)
    rendered = AsyncMock(return_value=None)
    with patch("app.core.project_access.owned_project_workspace", AsyncMock(return_value=ws)), \
         patch("app.core.project_access.is_platform_admin", AsyncMock(return_value=False)), \
         patch.object(agent, "_zip_deploy", zipped), patch.object(agent, "_render_deploy", rendered):
        run(agent.execute(_agent_ctx(args="render")))
    rendered.assert_not_called()
    assert zipped.await_args.args[0] == ws
