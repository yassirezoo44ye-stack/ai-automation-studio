"""Build agent — runs the build phase for a project."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.agents.base import AgentContext, AgentPermissions, AgentResult, EvolvableAgent

log = logging.getLogger(__name__)

_BUILD_COMMANDS: dict[str, list[str]] = {
    "package.json"    : ["npm", "run", "build"],
    "pyproject.toml"  : ["python", "-m", "build"],
    "Makefile"        : ["make", "build"],
    "requirements.txt": ["echo", "Python project — no build step required"],
}


class BuildAgent(EvolvableAgent):
    name        = "build"
    description = "Build a project (auto-detects build tool)"
    group       = "execution"

    @property
    def permissions(self) -> AgentPermissions:
        # execute() itself already enforces a 300s subprocess.run timeout
        # (see below) — run()'s own asyncio.wait_for wrapper must not cut
        # this off earlier at the generic 30s default, or every build
        # would spuriously report "timed out" the instant the (already
        # complete) subprocess call returns control to the event loop.
        return AgentPermissions(can_execute_subprocess=True, max_execution_seconds=310.0)

    async def execute(self, ctx: AgentContext) -> AgentResult:
        # SECURITY: this ran the project's own build script (npm run build,
        # make build…) directly on the server, in any directory the request
        # named. A path from the request is no longer used: the workspace is
        # the caller's own project, and because the script itself is user
        # code running outside a sandbox, only platform admins may run it.
        # Everyone else runs projects through `run`, which uses the sandbox.
        from app.core.project_access import AccessDenied, is_platform_admin, owned_project_workspace
        try:
            ws = await owned_project_workspace(ctx.user_id, ctx.project_id)
        except AccessDenied as exc:
            return AgentResult.fail(self.name, str(exc))
        if not await is_platform_admin(ctx.user_id):
            return AgentResult.fail(
                self.name,
                "Building on the server is limited to platform admins. Use `run` to build and run your project in the sandbox.",
            )

        await ctx.step(f"Detecting build system in {ws.name}…", "info")
        cmd = _detect_build_cmd(ws)
        if cmd is None:
            return AgentResult.fail(
                self.name,
                f"No build system detected in {ws.name}. "
                f"Supported: {', '.join(_BUILD_COMMANDS.keys())}",
            )

        try:
            await ctx.step(f"Running: {' '.join(cmd)}", "terminal", command=cmd)
            # asyncio subprocess, not subprocess.run — a sync call here
            # blocks the entire event loop (every request on this server)
            # for up to 300 seconds while a build runs.
            from app.core.child_env import child_env
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=ws, env=child_env(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(), timeout=300,
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return AgentResult.fail(self.name, "Build timed out after 300s",
                                        data={"workspace": str(ws), "command": cmd})
            stdout  = (stdout_b or b"").decode("utf-8", errors="replace")
            stderr  = (stderr_b or b"").decode("utf-8", errors="replace")
            success = proc.returncode == 0
            output  = stdout + stderr
            await ctx.step(
                "Build succeeded" if success else f"Build exited {proc.returncode}",
                "info" if success else "error",
            )
            return AgentResult(
                agent   = self.name,
                success = success,
                output  = output[-2000:] if output else "Build complete",
                data    = {
                    "workspace"  : str(ws),
                    "command"    : cmd,
                    "exit_code"  : proc.returncode,
                    "stdout_tail": stdout[-1000:],
                    "stderr_tail": stderr[-500:],
                },
                error = f"Build exited {proc.returncode}" if not success else None,
            )
        except Exception as exc:
            return AgentResult.fail(self.name, str(exc))

    def performance_hint(self) -> dict:
        return {"complexity": "medium", "io_bound": True, "timeout_s": 300}


def _detect_build_cmd(ws: Path) -> list[str] | None:
    for filename, cmd in _BUILD_COMMANDS.items():
        if (ws / filename).exists():
            return cmd
    return None


agent = BuildAgent()
