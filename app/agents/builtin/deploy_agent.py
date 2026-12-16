"""Deploy agent — packages and deploys a project."""
from __future__ import annotations

import logging
import shlex
from pathlib import Path

from app.agents.base import AgentContext, AgentResult, EvolvableAgent
from app.core.config import WORKSPACES

log = logging.getLogger(__name__)


class DeployAgent(EvolvableAgent):
    name        = "deploy"
    description = "Package and deploy a project (Render, Docker, or zip)"
    group       = "deployment"

    async def execute(self, ctx: AgentContext) -> AgentResult:
        parts  = shlex.split(ctx.args) if ctx.args else []
        target = parts[0] if parts else "auto"

        # SECURITY: the workspace used to be any path named in the request,
        # and Render/Docker deploys ran with the server's own credentials.
        # Now it is the caller's own project, and anything beyond a zip of
        # it is limited to platform admins.
        from app.core.project_access import AccessDenied, is_platform_admin, owned_project_workspace
        try:
            ws = await owned_project_workspace(ctx.user_id, ctx.project_id)
        except AccessDenied as exc:
            return AgentResult.fail(
                self.name, str(exc),
                data={"targets": ["render", "docker", "zip", "auto"]},
            )
        if target != "zip" and not await is_platform_admin(ctx.user_id):
            target = "zip"

        # Detect deploy target
        if target == "auto":
            target = _detect_target(ws)
            await ctx.step(f"Auto-detected deploy target: {target}", "info")

        steps: list[str] = []

        try:
            if target == "zip":
                result = await self._zip_deploy(ws, steps, ctx)
            elif target == "render":
                result = await self._render_deploy(ws, steps, ctx)
            elif target == "docker":
                result = await self._docker_deploy(ws, steps, ctx)
            else:
                return AgentResult.fail(
                    self.name, f"Unknown deploy target: {target}",
                    data={"supported": ["render", "docker", "zip"]},
                )
            return result
        except Exception as exc:
            return AgentResult.fail(self.name, str(exc),
                                    data={"steps": steps, "workspace": str(ws)})

    async def _note(self, steps: list, ctx: AgentContext, text: str, kind: str = "info") -> None:
        """Record a step both in the final result's `steps` list (unchanged
        contract) and live over ctx.step() (new) — one call site instead of
        every caller doing both."""
        steps.append(text)
        await ctx.step(text, kind)

    async def _zip_deploy(self, ws: Path, steps: list, ctx: AgentContext) -> AgentResult:
        import shutil
        import uuid
        from app.agents import deliverables
        out_dir = WORKSPACES / "deploys"
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_path = out_dir / f"{ws.name}_{uuid.uuid4().hex[:8]}.zip"

        await self._note(steps, ctx, f"Creating zip archive: {zip_path.name}", "file")
        shutil.make_archive(str(zip_path.with_suffix("")), "zip", ws)
        await self._note(steps, ctx, f"Archive size: {zip_path.stat().st_size / 1024:.1f} KB")

        deliverable_id = deliverables.register(
            zip_path, run_id=ctx.run_id, agent=self.name, label=zip_path.name,
            organization_id=ctx.organization_id, user_id=ctx.user_id,
        )
        result_data: dict = {"zip": str(zip_path), "steps": steps}
        if deliverable_id:
            result_data["deliverable_id"]    = deliverable_id
            result_data["deliverable_label"] = zip_path.name
            await self._note(steps, ctx, f"Deliverable ready for download: {zip_path.name}", "success")

        return AgentResult.ok(
            self.name,
            f"Deployed as zip: {zip_path.name}",
            data=result_data,
        )

    async def _render_deploy(self, ws: Path, steps: list, ctx: AgentContext) -> AgentResult:
        render_yaml = ws / "render.yaml"
        if not render_yaml.exists():
            return AgentResult.fail(
                self.name,
                "render.yaml not found — create it first",
                data={"steps": steps},
            )
        await self._note(steps, ctx, "render.yaml detected", "file")
        await self._note(steps, ctx, "Note: Render deployment requires Render CLI — push to GitHub to trigger auto-deploy")
        return AgentResult.ok(
            self.name,
            "Render deployment configured. Push to GitHub to trigger deploy.",
            data={"steps": steps, "render_yaml": str(render_yaml)},
        )

    async def _docker_deploy(self, ws: Path, steps: list, ctx: AgentContext) -> AgentResult:
        dockerfile = ws / "Dockerfile"
        if not dockerfile.exists():
            return AgentResult.fail(
                self.name, "Dockerfile not found",
                data={"steps": steps},
            )
        await self._note(steps, ctx, "Dockerfile detected", "file")
        await self._note(steps, ctx, "Docker build would require: docker build -t <name> .")
        return AgentResult.ok(
            self.name,
            "Docker deployment ready. Run: docker build -t <name> . && docker run <name>",
            data={"steps": steps, "dockerfile": str(dockerfile)},
        )

    def performance_hint(self) -> dict:
        return {"complexity": "medium", "io_bound": True}


def _detect_target(ws: Path) -> str:
    if (ws / "render.yaml").exists():
        return "render"
    if (ws / "Dockerfile").exists():
        return "docker"
    return "zip"


agent = DeployAgent()
