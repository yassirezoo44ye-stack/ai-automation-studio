"""A run must never report "completed" without executing a step.

Covers the gap found on production: the Automation page's template buttons
started runs without a definition, and the handler marked them "completed"
with zero steps in ~2 ms.
"""
import asyncio
import uuid
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from tests.test_automation_scheduler import (
    _definition_pool, _persistence_patches, _final_status_update,
)


def _job(org_id: str, definition_id: str | None):
    return {
        "organization_id": org_id,
        "run_id": str(uuid.uuid4()),
        "definition_id": definition_id,
        "context": {},
        "triggered_by": "manual",
    }


class TestNoHollowSuccess(unittest.TestCase):

    def _run(self, pool, job):
        from app.core.workflow.automation_scheduler import _handle_automation_run
        p1, p2, p3 = _persistence_patches()

        async def _t():
            with patch("app.core.db.get_pool", return_value=pool), p1, p2, p3:
                await _handle_automation_run(job)
        asyncio.run(_t())

    def test_run_without_definition_fails(self):
        pool, conn = _definition_pool({"steps": []})
        self._run(pool, _job(str(uuid.uuid4()), None))
        status, error = _final_status_update(conn)
        self.assertEqual(status, "failed")
        self.assertIn("no_definition", error)

    def test_definition_without_steps_fails(self):
        pool, conn = _definition_pool({"steps": []})
        self._run(pool, _job(str(uuid.uuid4()), str(uuid.uuid4())))
        status, error = _final_status_update(conn)
        self.assertEqual(status, "failed")
        self.assertIn("empty_definition", error)

    def test_definition_with_noop_step_still_completes(self):
        pool, conn = _definition_pool({"steps": [{"id": "s1", "kind": "noop"}]})
        self._run(pool, _job(str(uuid.uuid4()), str(uuid.uuid4())))
        status, error = _final_status_update(conn)
        self.assertEqual(status, "completed")
        self.assertIsNone(error)


class TestTriggerRunRequiresDefinition(unittest.TestCase):

    def test_missing_definition_rejected_before_anything_is_stored(self):
        from app.core.workflow.automation_api import trigger_run, RunCreate
        ctx = MagicMock(org_id=str(uuid.uuid4()), user_id=str(uuid.uuid4()))
        pool = MagicMock()
        queue = MagicMock(); queue.submit = AsyncMock()

        async def _t():
            with patch("app.core.workflow.automation_api.get_pool", return_value=pool), \
                 patch("app.core.jobs.get_job_queue", return_value=queue):
                return await trigger_run(RunCreate(name="sequential"), ctx)

        with self.assertRaises(HTTPException) as cm:
            asyncio.run(_t())
        self.assertEqual(cm.exception.status_code, 422)
        self.assertIn("definition_required", cm.exception.detail)
        pool.acquire.assert_not_called()
        queue.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
