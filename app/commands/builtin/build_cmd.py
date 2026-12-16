"""
build — package a project as a downloadable ZIP.

Usage:
    build --project=<id>      (the caller's own project; archive goes to dist/)

Wraps the existing package-build pipeline.
"""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from app.core.source_export import source_files
from app.commands.context import CommandContext
from app.commands.result import CommandResult


async def build_handler(ctx: CommandContext) -> CommandResult:
    # The caller's own project only; a path in the request is never used,
    # and the archive always goes to the shared dist folder (no --output).
    from app.core.project_access import AccessDenied, owned_project_workspace
    try:
        ws = await owned_project_workspace(ctx.user_id, ctx.project_id)
    except AccessDenied as exc:
        return CommandResult.fail(
            "build", str(exc), exc.code,
            suggestions=["Usage: build --project=<id>"],
        )

    output_dir = ws.parent / "dist"
    output_dir.mkdir(parents=True, exist_ok=True)

    zip_name = f"{ws.name}-{int(time.time())}.zip"
    zip_path = output_dir / zip_name

    try:
        tmp_base = Path(tempfile.mkdtemp())
        copy_root = tmp_base / ws.name
        copy_root.mkdir()
        for item in source_files(ws):
            target = copy_root / item.relative_to(ws)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)

        archive = shutil.make_archive(str(zip_path.with_suffix("")), "zip", tmp_base, ws.name)
        shutil.rmtree(tmp_base, ignore_errors=True)

        size_mb = round(Path(archive).stat().st_size / 1024 / 1024, 2)
        return CommandResult.ok(
            "build",
            output=f"✓ Built {zip_name} ({size_mb} MB) → {archive}",
            data={"zip_path": archive, "size_mb": size_mb, "workspace": str(ws)},
        )
    except Exception as exc:
        return CommandResult.fail("build", f"Build failed: {exc}", "BUILD_FAILED")


def register(registry) -> None:
    registry.register(
        "build",
        build_handler,
        description="Package a project as a ZIP archive",
        aliases=["package", "zip"],
        group="execution",
        usage="build --project=<id>",
    )
