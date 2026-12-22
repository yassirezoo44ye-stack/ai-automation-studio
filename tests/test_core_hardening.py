"""Regression tests for the core-hardening audit. Each test pins a bug that was
reproduced on the running app first."""
import asyncio
import os
import subprocess
import sys
import time

import pytest

from app.core.jobs.queue import Job, JobQueue, JobStatus, _MemStore
from app.core.workflow.engine import (
    StepStatus, WorkflowBuilder, WorkflowEngine, WorkflowStatus, get_approval_registry,
)


async def _until(check, timeout=10.0):
    """Wait for an async condition instead of guessing a sleep."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


# ── Engine: approvals ────────────────────────────────────────────────────────

def _gated_run(ran: list):
    async def record(**kw):
        ran.append("ran")
    return (WorkflowBuilder("gated")
            .step("gate", "Gate", record, requires_approval=True, timeout_s=5)
            .step("after", "After", record, depends_on=["gate"])
            .step("later", "Later", record, depends_on=["after"])
            .build())


async def test_rejection_stops_every_dependent_step():
    ran: list = []
    run = _gated_run(ran)
    get_approval_registry().reject(f"{run.run_id}:gate")
    await WorkflowEngine().execute(run)
    assert run.status == WorkflowStatus.CANCELLED
    assert "rejected by approver" in run.error
    assert {s.status for s in run.steps.values()} == {StepStatus.SKIPPED}
    assert ran == []


async def test_approval_given_before_the_gate_is_reached_counts():
    ran: list = []
    run = _gated_run(ran)
    get_approval_registry().approve(f"{run.run_id}:gate")
    await asyncio.wait_for(WorkflowEngine().execute(run), 3)
    assert run.status == WorkflowStatus.COMPLETED
    assert len(ran) == 3
    assert not get_approval_registry().was_approved(f"{run.run_id}:gate")   # cleaned up


async def test_step_skipped_by_its_condition_still_runs_dependents():
    ran: list = []

    async def record(**kw):
        ran.append("ran")
    run = (WorkflowBuilder("conditional")
           .step("maybe", "Maybe", record, condition=lambda ctx: False)
           .step("after", "After", record, depends_on=["maybe"])
           .build())
    await WorkflowEngine().execute(run)
    assert run.status == WorkflowStatus.COMPLETED
    assert ran == ["ran"]


# ── Job queue ────────────────────────────────────────────────────────────────

async def test_waiting_approvals_do_not_block_other_jobs():
    queue = JobQueue()
    queue._worker_sem = asyncio.Semaphore(1)
    run, other_ran = _gated_run([]), asyncio.Event()

    async def waits(job):
        await WorkflowEngine().execute(run)

    async def other(job):
        other_ran.set()
    queue.register_handler("waits", waits)
    queue.register_handler("other", other)
    await queue.submit("waits", {})
    approval = f"{run.run_id}:gate"

    async def waiting():
        return approval in get_approval_registry().pending()
    await _until(waiting)
    await queue.submit("other", {})
    await asyncio.wait_for(other_ran.wait(), 4)
    assert run.status == WorkflowStatus.RUNNING      # the gate is still open

    get_approval_registry().approve(approval)

    async def done():
        return run.status == WorkflowStatus.COMPLETED and not queue._worker_sem.locked()
    await _until(done)
    assert queue._worker_sem._value == 1             # slot handed back exactly once


async def test_memory_store_drops_finished_jobs_after_ttl():
    store = _MemStore()
    old = Job(id="old", kind="k", payload={}, status=JobStatus.COMPLETED)
    old.finished_at = time.time() - old.ttl - 1
    fresh = Job(id="fresh", kind="k", payload={}, status=JobStatus.COMPLETED)
    fresh.finished_at = time.time()
    waiting = Job(id="waiting", kind="k", payload={})
    for job in (old, fresh, waiting):
        await store.save(job)
    assert {j.id for j in await store.list_all()} == {"fresh", "waiting"}


# ── Calculator tool ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("expr", ["9**9**9", "2**99999999", "(-9)**(9**9)"])
async def test_calculator_refuses_expressions_that_would_freeze_the_server(expr):
    from app.ai.tools import _calculate
    started = time.monotonic()
    result = _calculate(expr)
    if asyncio.iscoroutine(result):
        result = await result
    assert time.monotonic() - started < 1
    assert len(str(result)) < 500


# ── Journeys on the real app and a real Postgres ─────────────────────────────

def test_journeys():
    """Runs in its own process: the app's services are process-wide and
    keep the first database pool they were given."""
    url = os.environ.get("DATABASE_URL", "")
    if "localhost" not in url and "127.0.0.1" not in url:
        pytest.skip("needs a local Postgres in DATABASE_URL")
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider",
         "tests/core_journeys.py"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0 and "1 passed" in done.stdout, done.stdout[-4000:] + done.stderr[-1000:]
