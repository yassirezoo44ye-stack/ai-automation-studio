"""Built-in demo templates on the Automation page must really run.

Before: the four template buttons posted only a name, so the server stored
a "bare run" with no steps that finished instantly and showed nothing.
"""
from __future__ import annotations

import asyncio
import unittest
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.workflow.builtin_templates import BUILTIN_TEMPLATES, get_builtin_template

_ALLOWED_KINDS = {"noop", "delay", "approval"}


class _AsyncCM:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *_):
        pass


def _pool():
    conn = AsyncMock()
    conn.execute = AsyncMock(return_value="UPDATE 1")
    conn.fetchrow = AsyncMock(return_value=None)
    pool = MagicMock()
    pool.acquire = MagicMock(side_effect=lambda: _AsyncCM(conn))
    return pool, conn


def _final_status(conn) -> tuple:
    for c in conn.execute.call_args_list:
        if "SET status=$2" in c.args[0]:
            return c.args[2], c.args[3]
    raise AssertionError("final status UPDATE not issued")


def _template_job(kind: str) -> dict:
    return {
        "organization_id": str(uuid.uuid4()),
        "run_id": str(uuid.uuid4()),
        "definition_id": None,
        "template": kind,
        "context": {},
        "triggered_by": "manual",
    }


def _no_sleep():
    """Cap demo delays at 0s so runs finish instantly but still yield."""
    return patch("app.core.workflow.automation_scheduler.MAX_DELAY_SECONDS", 0.0)


class TestTemplateDefinitions(unittest.TestCase):

    def test_four_templates_match_the_page(self):
        self.assertEqual(set(BUILTIN_TEMPLATES), {"sequential", "parallel", "approval", "saga"})

    def test_templates_have_no_side_effects(self):
        for kind, tpl in BUILTIN_TEMPLATES.items():
            kinds = {s.get("kind", "noop") for s in tpl["steps"]}
            self.assertTrue(kinds <= _ALLOWED_KINDS, f"{kind} uses {kinds - _ALLOWED_KINDS}")

    def test_get_returns_copy(self):
        tpl = get_builtin_template("sequential")
        tpl["steps"].clear()
        self.assertTrue(BUILTIN_TEMPLATES["sequential"]["steps"])
        self.assertIsNone(get_builtin_template("rm -rf"))


class TestDelayStep(unittest.TestCase):

    def test_delay_is_capped(self):
        from app.core.workflow.automation_scheduler import (
            MAX_DELAY_SECONDS,
            _make_step_fn,
        )
        fn = _make_step_fn("delay", {"id": "d", "args": {"seconds": 9999}})
        sleep = AsyncMock()
        with patch("app.core.workflow.automation_scheduler.asyncio.sleep", new=sleep):
            result = asyncio.run(fn())
        sleep.assert_awaited_once_with(MAX_DELAY_SECONDS)
        self.assertEqual(result["seconds"], MAX_DELAY_SECONDS)

    def test_bad_delay_value_falls_back(self):
        from app.core.workflow.automation_scheduler import _make_step_fn
        fn = _make_step_fn("delay", {"id": "d", "args": {"seconds": "abc"}})
        with patch("app.core.workflow.automation_scheduler.asyncio.sleep", new=AsyncMock()):
            self.assertEqual(asyncio.run(fn())["seconds"], 1.0)


class TestTemplateRuns(unittest.TestCase):

    def _run(self, kind: str):
        from app.core.workflow.automation_scheduler import _handle_automation_run
        pool, conn = _pool()
        upsert_steps = AsyncMock()
        approval = AsyncMock()

        async def _t():
            with patch("app.core.db.get_pool", return_value=pool), _no_sleep(), \
                 patch("app.core.workflow.persistence.upsert_run", new=AsyncMock()), \
                 patch("app.core.workflow.persistence.upsert_steps_bulk", new=upsert_steps), \
                 patch("app.core.workflow.persistence.create_approval_request", new=approval):
                await _handle_automation_run(_template_job(kind))

        asyncio.run(_t())
        return conn, upsert_steps, approval

    def test_sequential_runs_every_step(self):
        conn, upsert_steps, _ = self._run("sequential")
        self.assertEqual(_final_status(conn), ("completed", None))
        steps = upsert_steps.await_args.args[2]
        self.assertEqual(set(steps), {"fetch", "process", "store"})
        self.assertTrue(all(s.status.value == "completed" for s in steps.values()))

    def test_parallel_and_saga_complete(self):
        for kind in ("parallel", "saga"):
            conn, upsert_steps, _ = self._run(kind)
            self.assertEqual(_final_status(conn), ("completed", None), kind)
            self.assertEqual(len(upsert_steps.await_args.args[2]),
                             len(BUILTIN_TEMPLATES[kind]["steps"]))

    def test_saga_steps_carry_compensation(self):
        from app.core.workflow.automation_scheduler import _make_compensation_fn
        self.assertEqual(asyncio.run(_make_compensation_fn({"id": "charge"})()),
                         {"kind": "compensation", "step": "charge"})

    def test_unknown_template_fails_run(self):
        conn, _, _ = self._run("does-not-exist")
        status, error = _final_status(conn)
        self.assertEqual(status, "failed")
        self.assertIn("Unknown workflow template", error)

    def test_approval_template_creates_pending_approval(self):
        """The human-in-the-loop template must stop at a real approval gate."""
        from app.core.workflow.automation_scheduler import _handle_automation_run
        from app.core.workflow.engine import get_approval_registry
        pool, conn = _pool()
        approval = AsyncMock()
        job = _template_job("approval")

        async def _t():
            with patch("app.core.db.get_pool", return_value=pool), _no_sleep(), \
                 patch("app.core.workflow.persistence.upsert_run", new=AsyncMock()), \
                 patch("app.core.workflow.persistence.upsert_steps_bulk", new=AsyncMock()), \
                 patch("app.core.workflow.persistence.create_approval_request", new=approval):
                task = asyncio.create_task(_handle_automation_run(job))
                for _ in range(50):
                    await asyncio.sleep(0)
                self.assertFalse(task.done(), "run must wait for the human gate")
                approval.assert_awaited_once_with(job["organization_id"], job["run_id"], "review")
                get_approval_registry().approve(f"{job['run_id']}:review")
                await asyncio.wait_for(task, timeout=5)

        asyncio.run(_t())
        self.assertEqual(_final_status(conn), ("completed", None))


class TestTriggerRunTemplate(unittest.TestCase):
    """POST /api/automation-runs forwards a known template and rejects others."""

    def _call(self, body):
        from app.core.workflow.automation_api import RunCreate, trigger_run
        pool, _ = _pool()
        queue = MagicMock()
        queue.submit = AsyncMock()
        ctx = MagicMock(org_id=str(uuid.uuid4()), user_id=str(uuid.uuid4()))

        async def _t():
            with patch("app.core.workflow.automation_api.get_pool", return_value=pool), \
                 patch("app.core.jobs.get_job_queue", return_value=queue):
                return await trigger_run(RunCreate(**body), ctx)

        return asyncio.run(_t()), queue

    def test_known_template_is_forwarded(self):
        out, queue = self._call({"name": "parallel", "template": "parallel"})
        self.assertEqual(out["status"], "pending")
        self.assertEqual(queue.submit.await_args.kwargs["payload"]["template"], "parallel")

    def test_unknown_template_is_rejected(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as cm:
            self._call({"template": "nope"})
        self.assertEqual(cm.exception.status_code, 422)

    def test_definition_wins_over_template(self):
        _, queue = self._call({"definition_id": str(uuid.uuid4()), "template": "nope"})
        self.assertIsNone(queue.submit.await_args.kwargs["payload"]["template"])


if __name__ == "__main__":
    unittest.main()
