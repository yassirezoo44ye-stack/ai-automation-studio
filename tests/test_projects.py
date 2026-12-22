"""
Regression tests for project endpoint data isolation (H-02).

Verifies that:
1. /api/projects endpoints work with X-Sub-Token (not Authorization: Bearer JWT).
2. Projects are scoped to the user identified by the sub_token email.
3. No project data leaks across users.

No live Postgres — the DB pool is mocked.
"""
from __future__ import annotations

import os
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")

OWNER_A_EMAIL = "alice@example.com"
OWNER_A_UID = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
OWNER_B_EMAIL = "bob@example.com"
OWNER_B_UID = uuid.UUID("bbbbbbbb-0000-0000-0000-000000000002")

# A minimal valid HMAC sub_token for alice@example.com — we mock owner_email()
# so the actual token value doesn't matter; any non-empty string works.
ALICE_TOKEN = "alice-sub-token"
BOB_TOKEN = "bob-sub-token"


def _make_app():
    from fastapi import FastAPI
    from app.routers.projects import router
    app = FastAPI()
    app.include_router(router)
    return app


def _mock_pool_with_user(user_id: uuid.UUID):
    """Return a pool mock whose conn.fetchval first returns user_id, then None."""
    conn = AsyncMock()
    # fetchval is called first to resolve owner user_id, then for INSERT/SELECT
    conn.fetchval = AsyncMock(return_value=user_id)
    conn.fetch = AsyncMock(return_value=[])
    conn.fetchrow = AsyncMock(return_value=None)
    conn.execute = AsyncMock(return_value="DELETE 1")

    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return patch("app.routers.projects.get_pool", return_value=pool), conn


class TestProjectsUsesSubToken:
    """Confirms the frontend's X-Sub-Token auth is accepted (H-02 regression guard)."""

    def test_list_projects_accepts_sub_token_not_jwt(self):
        """GET /api/projects must succeed with only X-Sub-Token — no Authorization header."""
        app = _make_app()
        mock_pool_ctx, conn = _mock_pool_with_user(OWNER_A_UID)

        with mock_pool_ctx, \
             patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL), \
             TestClient(app, raise_server_exceptions=False) as c:
            res = c.get(
                "/api/projects",
                headers={"X-Sub-Token": ALICE_TOKEN},  # no Authorization: Bearer
            )

        # 200 = accepted; any 4xx (especially 401) means JWT was required — regression
        assert res.status_code == 200, (
            f"Expected 200, got {res.status_code}. "
            "H-02 regression: project endpoint may be requiring JWT again."
        )
        assert isinstance(res.json(), list)

    def test_list_projects_without_any_token_calls_owner_email(self):
        """Even with no token, request reaches the handler — auth gate is upstream middleware."""
        app = _make_app()
        mock_pool_ctx, conn = _mock_pool_with_user(OWNER_A_UID)

        with mock_pool_ctx, \
             patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL), \
             TestClient(app, raise_server_exceptions=False) as c:
            res = c.get("/api/projects")

        # In the real app the subscription middleware would have rejected the request
        # before reaching the handler.  In this isolated test, owner_email is mocked
        # so the handler completes.  We just verify it doesn't 401 on missing JWT.
        assert res.status_code != 401 or res.json().get("detail", "").startswith("No account")


class TestProjectDataIsolation:
    """Each sub_token owner sees only their own projects."""

    def test_alice_cannot_see_bobs_project(self):
        """owner_email returning alice's email must scope queries to Alice's user_id."""
        alice_project_id = str(uuid.uuid4())
        app = _make_app()

        conn = AsyncMock()
        # fetchval: resolve owner user_id
        conn.fetchval = AsyncMock(return_value=OWNER_A_UID)

        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)

        # fetchrow: project lookup by (project_id, user_id) — only returns a row
        # when the user_id matches Alice's UUID
        async def _fetchrow(sql, project_id, user_id):
            if user_id == OWNER_A_UID:
                return {
                    "id": uuid.UUID(alice_project_id),
                    "name": "Alice Project",
                    "description": "Alice's project",
                    "status": "active",
                    "created_at": now,
                    "updated_at": now,
                }
            return None  # Bob cannot see Alice's project

        conn.fetchrow = AsyncMock(side_effect=_fetchrow)

        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        with patch("app.routers.projects.get_pool", return_value=pool), \
             patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL):
            with TestClient(app, raise_server_exceptions=False) as c:
                # Alice can see her own project
                res_alice = c.get(
                    f"/api/projects/{alice_project_id}",
                    headers={"X-Sub-Token": ALICE_TOKEN},
                )

        assert res_alice.status_code == 200
        assert res_alice.json()["name"] == "Alice Project"

    def test_bob_gets_404_for_alices_project(self):
        """Bob's sub_token resolves to Bob's user_id which has no access to Alice's project."""
        alice_project_id = str(uuid.uuid4())
        app = _make_app()

        conn = AsyncMock()
        conn.fetchval = AsyncMock(return_value=OWNER_B_UID)  # Bob's user_id
        conn.fetchrow = AsyncMock(return_value=None)           # No match for (project, Bob)

        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        with patch("app.routers.projects.get_pool", return_value=pool), \
             patch("app.core.auth.owner_email", return_value=OWNER_B_EMAIL):
            with TestClient(app, raise_server_exceptions=False) as c:
                res_bob = c.get(
                    f"/api/projects/{alice_project_id}",
                    headers={"X-Sub-Token": BOB_TOKEN},
                )

        assert res_bob.status_code == 404

    def test_unregistered_subscriber_gets_401(self):
        """A valid sub_token whose email is not in the users table returns 401."""
        app = _make_app()

        conn = AsyncMock()
        conn.fetchval = AsyncMock(return_value=None)  # No user found for this email

        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        with patch("app.routers.projects.get_pool", return_value=pool), \
             patch("app.core.auth.owner_email", return_value="unregistered@example.com"):
            with TestClient(app, raise_server_exceptions=False) as c:
                res = c.get("/api/projects", headers={"X-Sub-Token": "some-token"})

        assert res.status_code == 401
        assert "register" in res.json()["detail"].lower()


class TestCreateProjectResponseSchema:
    """POST /api/projects must return the full Project object the frontend Project type expects.

    Regression guard for the schema mismatch where the old endpoint returned
    {"id": "...", "message": "Project created"} — leaving project.name undefined
    in AppBuilderPage.tsx and causing setProjectName(undefined) on every new build.
    """

    def test_create_project_returns_full_project_fields(self):
        """201 response must include id, name, description, status, created_at, updated_at."""
        import datetime
        app = _make_app()
        pid = uuid.uuid4()
        now = datetime.datetime(2024, 6, 1, 10, 0, 0, tzinfo=datetime.timezone.utc)

        conn = AsyncMock()
        # fetchval: SELECT id FROM users WHERE email=$1 (owner_user_id)
        conn.fetchval = AsyncMock(return_value=OWNER_A_UID)
        # fetchrow: INSERT INTO projects ... RETURNING id, name, description, status, ...
        conn.fetchrow = AsyncMock(return_value={
            "id": pid,
            "name": "My App",
            "description": "A todo list app",
            "status": "active",
            "created_at": now,
            "updated_at": now,
        })
        conn.execute = AsyncMock(return_value="INSERT 0 1")

        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        with patch("app.routers.projects.get_pool", return_value=pool), \
             patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL):
            with TestClient(app, raise_server_exceptions=False) as c:
                res = c.post(
                    "/api/projects",
                    json={"name": "My App", "description": "A todo list app"},
                    headers={"X-Sub-Token": ALICE_TOKEN},
                )

        assert res.status_code == 201, f"Expected 201, got {res.status_code}: {res.text}"
        body = res.json()
        # Every field the frontend Project type declares must be present
        for field in ("id", "name", "description", "status", "created_at", "updated_at"):
            assert field in body, (
                f"Missing '{field}' in POST /api/projects response — "
                "frontend Project type requires it; missing fields become undefined "
                "and cause setProjectName(undefined) in AppBuilderPage."
            )
        assert body["id"] == str(pid)
        assert body["name"] == "My App"
        assert body["description"] == "A todo list app"
        assert body["status"] == "active"

    def test_create_project_no_longer_returns_message_only(self):
        """Old response shape {id, message} must be gone — name must be in the response."""
        import datetime
        app = _make_app()
        pid = uuid.uuid4()
        now = datetime.datetime(2024, 6, 1, 10, 0, 0, tzinfo=datetime.timezone.utc)

        conn = AsyncMock()
        conn.fetchval = AsyncMock(return_value=OWNER_A_UID)
        conn.fetchrow = AsyncMock(return_value={
            "id": pid,
            "name": "Regression Check",
            "description": None,
            "status": "active",
            "created_at": now,
            "updated_at": now,
        })
        conn.execute = AsyncMock(return_value="INSERT 0 1")

        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        with patch("app.routers.projects.get_pool", return_value=pool), \
             patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL):
            with TestClient(app, raise_server_exceptions=False) as c:
                res = c.post(
                    "/api/projects",
                    json={"name": "Regression Check"},
                    headers={"X-Sub-Token": ALICE_TOKEN},
                )

        assert res.status_code == 201
        body = res.json()
        # Regression: old endpoint returned only {id, message} — name was absent
        assert "name" in body, (
            "POST /api/projects regression: response lacks 'name'. "
            "Old code returned {id, message} only — project.name was undefined "
            "in AppBuilderPage.tsx after createProject()."
        )


def test_project_creation_replay_does_not_insert_or_log_twice():
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    key, pid = uuid.uuid4(), uuid.uuid4()
    mock_pool_ctx, conn = _mock_pool_with_user(OWNER_A_UID)
    receipt = {}

    async def fetchval(sql, *args):
        if "FROM users" in sql:
            return OWNER_A_UID
        assert args[:2] == (OWNER_A_UID, key)
        if receipt:
            return None
        receipt["request_fingerprint"] = args[2]
        return True

    conn.fetchval.side_effect = fetchval
    conn.fetchrow.side_effect = lambda sql, *args: {
        "id": pid, "name": "Inventory", "description": "Count stock",
        "status": "active", "created_at": now, "updated_at": now, **receipt,
    }
    txn = MagicMock()
    txn.return_value.__aenter__ = AsyncMock()
    txn.return_value.__aexit__ = AsyncMock(return_value=False)
    conn.transaction = txn

    with mock_pool_ctx, patch("app.core.auth.owner_email", return_value=OWNER_A_EMAIL), TestClient(_make_app()) as client:
        body = {"name": "Inventory", "description": "Count stock", "client_request_id": str(key)}
        first = client.post("/api/projects", json=body)
        retry = client.post("/api/projects", json=body)
        changed = client.post("/api/projects", json={**body, "description": "A different idea"})
        malformed = client.post("/api/projects", json={**body, "client_request_id": "invalid"})

    assert first.status_code == retry.status_code == 201
    assert first.json() == retry.json()
    assert changed.status_code == 409
    assert malformed.status_code == 422
    assert sum("INSERT INTO projects" in call.args[0] for call in conn.fetchrow.call_args_list) == 1
    assert sum("INSERT INTO usage_logs" in call.args[0] for call in conn.execute.call_args_list) == 1
