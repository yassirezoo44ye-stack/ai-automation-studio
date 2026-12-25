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


REPORT = {"findings": [{"severity": "info", "area": "auth", "note": "ok"}], "overall": "pass", "rls_covered": True}


def _verify(*answers):
    pipeline = SaasFactoryPipeline.__new__(SaasFactoryPipeline)
    pipeline._gw = MagicMock(complete=AsyncMock(side_effect=[SimpleNamespace(content=a) for a in answers]))
    return pipeline, pipeline._phase_verifying("p", ORG, "u", "idea", {"BUILDING": {"app_id": APP}})


def test_cut_off_security_review_is_asked_again_with_more_room():
    pipeline, run = _verify("```json\n" + json.dumps(REPORT)[:60], json.dumps(REPORT))
    assert asyncio.run(run)["overall"] == "pass"
    first, retry = (c.args[0] for c in pipeline._gw.complete.await_args_list)
    assert retry.max_tokens > first.max_tokens


def test_security_review_cut_off_twice_still_stops_the_project():
    _, run = _verify('{"findings": [', '{"findings": [')
    with pytest.raises(RuntimeError, match="unparseable"):
        asyncio.run(run)


@pytest.mark.parametrize("report", [
    {**REPORT, "overall": "fail"},
    {**REPORT, "findings": [{"severity": "critical", "area": "auth", "note": "x"}]},
    {**REPORT, "overall": "unknown"},
])
def test_a_readable_security_verdict_is_never_asked_again(report):
    pipeline, run = _verify(json.dumps(report), json.dumps(REPORT))
    with pytest.raises(RuntimeError):
        asyncio.run(run)
    assert pipeline._gw.complete.await_count == 1
