"""What makes an app build "ready" or "partial"."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.saas_factory.pipeline import SaasFactoryPipeline
from app.services.app_builder import AppBuilderService

APP = "11111111-1111-4111-8111-111111111111"
ORG = "22222222-2222-4222-8222-222222222222"


def _pool(**conn_methods):
    conn = MagicMock()
    for name, value in conn_methods.items():
        setattr(conn, name, value)
    ctx = MagicMock(__aenter__=AsyncMock(return_value=conn), __aexit__=AsyncMock(return_value=False))
    return MagicMock(acquire=MagicMock(return_value=ctx))


@pytest.mark.parametrize("integrations, schema_error, expected", [
    ([], None, "ready"),
    (["slack", "figma"], None, "ready"),  # advice, not a failure
    ([], RuntimeError("db"), "partial"),
    (["slack"], RuntimeError("db"), "partial"),
])
def test_only_unfinished_work_makes_a_build_partial(integrations, schema_error, expected):
    svc = AppBuilderService.__new__(AppBuilderService)
    svc._pool = _pool(fetchval=AsyncMock(return_value=None))
    svc._update_build_progress = AsyncMock()
    svc._provision_schema = AsyncMock(return_value=1, side_effect=schema_error)
    svc._create_design_canvas = AsyncMock(return_value="canvas")
    svc._record_version = AsyncMock()
    svc._update_build_result = AsyncMock()
    spec = SimpleNamespace(
        name="App", description="d", entities=[], pages=[], roles=[],
        workflows=[], agents=[], integrations=integrations)
    asyncio.run(svc._run_build_pipeline(
        APP, spec, {}, ORG, "u", "", False, job=SimpleNamespace(id="j", progress=0, append_log=lambda _: None)))

    _, status, _, warnings = svc._update_build_result.await_args.args
    assert status == expected
    # The suggestions are still saved for the user.
    assert sum("suggested" in w for w in warnings) == len(integrations)


@pytest.mark.parametrize("saved", [json.dumps(["Database setup incomplete: x"]), ["Database setup incomplete: x"]])
def test_failed_project_says_what_was_unfinished(saved):
    pipeline = SaasFactoryPipeline.__new__(SaasFactoryPipeline)
    pipeline._pool = _pool(fetchrow=AsyncMock(return_value={"build_warnings": saved}))
    with pytest.raises(RuntimeError, match="build_partial — Database setup incomplete: x"):
        asyncio.run(pipeline._phase_testing("p", ORG, "u", "idea", {
            "BUILDING": {"app_id": APP, "build_status": "partial"}}))
