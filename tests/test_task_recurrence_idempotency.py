"""Repeated task completion must not create duplicate recurring tasks."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4

from app.routers import tasks


def test_recurring_completion_uses_a_stable_successor(monkeypatch):
    class Connection:
        status = "pending"

        def __init__(self):
            self.successors = set()
            self.inserts = 0

        @asynccontextmanager
        async def transaction(self):
            yield self

        async def fetchval(self, query, *args):
            assert "FOR UPDATE" in query
            return self.status

        async def fetchrow(self, query, *args):
            self.status = args[0]
            if self.status == "done":
                assert "COALESCE(completed_at" in query
            return {
                "status": self.status, "recurrence": "daily",
                "due_date": datetime(2026, 12, 16), "project_id": None,
                "conversation_id": None, "title": "Daily review", "notes": None,
                "priority": "medium", "category": None, "tags": [], "source": "manual",
            }

        async def execute(self, query, *args):
            assert "ON CONFLICT (id) DO NOTHING" in query
            self.inserts += 1
            self.successors.add(args[0])

    conn = Connection()

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield conn

    async def noop(*args):
        return None

    monkeypatch.setattr(tasks, "ensure_tasks_table", noop)
    monkeypatch.setattr(tasks, "owner_email", lambda request: "owner@example.com")
    monkeypatch.setattr(tasks, "plan_organization", noop)
    monkeypatch.setattr(tasks, "validate_task_transition", noop)
    monkeypatch.setattr(tasks, "get_pool", lambda: Pool())
    task_id = str(uuid4())

    async def complete(status):
        await tasks.update_task(task_id, tasks.TaskUpdate(status=status), None)

    async def exercise():
        await complete("done")
        await complete("done")
        assert conn.inserts == 1
        await complete("pending")
        await complete("done")

    asyncio.run(exercise())
    assert conn.inserts == 2
    assert len(conn.successors) == 1
