"""Persistence for Flow Video projects, renders and the character library.

Every query is scoped to the caller's organization AND user, like the saved
Shorts library. ``MemoryStore`` mirrors the same interface for tests and the
command-line demo.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

MAX_RENDER_BYTES = 30 * 1024 * 1024
KEEP_RENDERS = 3
MAX_PROJECTS = 50
MAX_CHARACTERS = 100
KEEP_TAKES = 24            # paid clips per project: the current ones and recent earlier ones
MAX_PICTURES = 48           # per project: 12 scenes of 4
MAX_PICTURE_BYTES = 2 * 1024 * 1024

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cinema_projects (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'draft',
    state jsonb NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cinema_projects_owner ON cinema_projects(organization_id, user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS cinema_renders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES cinema_projects(id) ON DELETE CASCADE,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    version integer NOT NULL,
    video bytea NOT NULL CHECK (octet_length(video) BETWEEN 16 AND 31457280),
    meta jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, version)
);
CREATE TABLE IF NOT EXISTS cinema_characters (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
    profile jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cinema_characters_owner ON cinema_characters(organization_id, user_id);
CREATE TABLE IF NOT EXISTS cinema_pictures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES cinema_projects(id) ON DELETE CASCADE,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    picture bytea NOT NULL CHECK (octet_length(picture) BETWEEN 16 AND 2097152),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cinema_pictures_project ON cinema_pictures(project_id);
CREATE TABLE IF NOT EXISTS cinema_takes (
    project_id uuid NOT NULL REFERENCES cinema_projects(id) ON DELETE CASCADE,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    take_key text NOT NULL CHECK (length(take_key) = 32),
    video bytea NOT NULL CHECK (octet_length(video) BETWEEN 16 AND 31457280),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, take_key)
);
"""

INTERRUPT_SQL = """
UPDATE cinema_projects
   SET status = 'interrupted',
       state = jsonb_set(state, '{status}', '"interrupted"'),
       updated_at = now()
 WHERE status IN ('queued', 'running')
"""


class Conflict(Exception):
    """The project changed since it was read (optimistic concurrency)."""


class Store(Protocol):
    async def create(self, org: str, user: str, state: dict[str, Any]) -> None: ...
    async def get(self, org: str, user: str, pid: str) -> tuple[dict[str, Any], int] | None: ...
    async def save(self, org: str, user: str, state: dict[str, Any], revision: int | None = None) -> int: ...
    async def list(self, org: str, user: str) -> list[dict[str, Any]]: ...
    async def delete(self, org: str, user: str, pid: str) -> bool: ...
    async def add_render(self, org: str, user: str, pid: str, version: int, data: bytes, meta: dict[str, Any]) -> None: ...
    async def get_render(self, org: str, user: str, pid: str, version: int) -> bytes | None: ...
    async def add_take(self, org: str, user: str, pid: str, key: str, data: bytes) -> None: ...
    async def get_take(self, org: str, user: str, pid: str, key: str) -> bytes | None: ...
    async def add_picture(self, org: str, user: str, pid: str, data: bytes) -> str: ...
    async def get_picture(self, org: str, user: str, pid: str, picture: str) -> bytes | None: ...
    async def delete_picture(self, org: str, user: str, pid: str, picture: str) -> bool: ...
    async def list_characters(self, org: str, user: str) -> list[dict[str, Any]]: ...
    async def save_character(self, org: str, user: str, profile: dict[str, Any]) -> dict[str, Any]: ...
    async def delete_character(self, org: str, user: str, cid: str) -> bool: ...


def _summary(state: dict[str, Any]) -> dict[str, Any]:
    return {"id": state["id"], "title": state.get("title", ""), "mode": state.get("mode"),
            "status": state.get("status"), "duration": state.get("duration"),
            "scenes": len(state.get("scenes", [])), "versions": len(state.get("versions", [])),
            "created_at": state.get("created_at")}


class MemoryStore:
    def __init__(self) -> None:
        self.projects: dict[tuple[str, str, str], tuple[dict[str, Any], int]] = {}
        self.renders: dict[tuple[str, str, str, int], bytes] = {}
        self.characters: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self.takes: dict[tuple[str, str, str, str], bytes] = {}
        self.pictures: dict[tuple[str, str, str], dict[str, bytes]] = {}

    async def create(self, org, user, state):
        if sum(1 for k in self.projects if k[:2] == (org, user)) >= MAX_PROJECTS:
            raise Conflict("project limit reached")
        self.projects[(org, user, state["id"])] = (json.loads(json.dumps(state)), 1)

    async def get(self, org, user, pid):
        row = self.projects.get((org, user, pid))
        return (json.loads(json.dumps(row[0])), row[1]) if row else None

    async def save(self, org, user, state, revision=None):
        key = (org, user, state["id"])
        if key not in self.projects:
            raise KeyError(state["id"])
        current = self.projects[key][1]
        if revision is not None and revision != current:
            raise Conflict(state["id"])
        self.projects[key] = (json.loads(json.dumps(state, default=str)), current + 1)
        return current + 1

    async def list(self, org, user):
        return [_summary(s) for (o, u, _), (s, _) in self.projects.items() if (o, u) == (org, user)]

    async def delete(self, org, user, pid):
        return self.projects.pop((org, user, pid), None) is not None

    async def add_render(self, org, user, pid, version, data, meta):
        if len(data) > MAX_RENDER_BYTES:
            raise ValueError("render too large to keep")
        self.renders[(org, user, pid, version)] = data

    async def get_render(self, org, user, pid, version):
        return self.renders.get((org, user, pid, version))

    async def add_take(self, org, user, pid, key, data):
        self.takes[(org, user, pid, key)] = data

    async def get_take(self, org, user, pid, key):
        return self.takes.get((org, user, pid, key))

    async def add_picture(self, org, user, pid, data):
        if (org, user, pid) not in self.projects:
            raise KeyError(pid)
        kept = self.pictures.setdefault((org, user, pid), {})
        if len(kept) >= MAX_PICTURES:
            raise Conflict("picture limit reached")
        picture = str(uuid.uuid4())
        kept[picture] = data
        return picture

    async def get_picture(self, org, user, pid, picture):
        return self.pictures.get((org, user, pid), {}).get(picture)

    async def delete_picture(self, org, user, pid, picture):
        return self.pictures.get((org, user, pid), {}).pop(picture, None) is not None

    async def list_characters(self, org, user):
        return list(self.characters.get((org, user), {}).values())

    async def save_character(self, org, user, profile):
        lib = self.characters.setdefault((org, user), {})
        if len(lib) >= MAX_CHARACTERS:
            raise Conflict("character limit reached")
        cid = str(uuid.uuid4())
        lib[cid] = {"library_id": cid, **profile}
        return lib[cid]

    async def delete_character(self, org, user, cid):
        return self.characters.get((org, user), {}).pop(cid, None) is not None


class PostgresStore:
    """asyncpg-backed store; the pool comes from app.core.db."""

    def __init__(self, pool_getter) -> None:
        self._pool = pool_getter

    @staticmethod
    def _ids(org: str, user: str) -> tuple[uuid.UUID, uuid.UUID]:
        return uuid.UUID(org), uuid.UUID(user)

    async def create(self, org, user, state):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn, conn.transaction():
            count = await conn.fetchval(
                "SELECT count(*) FROM cinema_projects WHERE organization_id=$1 AND user_id=$2", o, u)
            if count >= MAX_PROJECTS:
                raise Conflict("project limit reached")
            await conn.execute(
                "INSERT INTO cinema_projects(id, organization_id, user_id, title, status, state) "
                "VALUES($1,$2,$3,$4,$5,$6::jsonb)",
                uuid.UUID(state["id"]), o, u, state.get("title", "")[:80], state.get("status", "draft"),
                json.dumps(state, ensure_ascii=False, default=str))

    async def get(self, org, user, pid):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            row = await conn.fetchrow(
                "SELECT state, revision FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 AND id=$3",
                o, u, uuid.UUID(pid))
        if not row:
            return None
        state = row["state"]
        return (json.loads(state) if isinstance(state, str) else dict(state)), row["revision"]

    async def save(self, org, user, state, revision=None):
        o, u = self._ids(org, user)
        payload = json.dumps(state, ensure_ascii=False, default=str)
        async with self._pool().acquire() as conn:
            if revision is None:
                new = await conn.fetchval(
                    "UPDATE cinema_projects SET state=$4::jsonb, title=$5, status=$6, revision=revision+1, "
                    "updated_at=now() WHERE organization_id=$1 AND user_id=$2 AND id=$3 RETURNING revision",
                    o, u, uuid.UUID(state["id"]), payload, state.get("title", "")[:80], state.get("status", "draft"))
            else:
                new = await conn.fetchval(
                    "UPDATE cinema_projects SET state=$4::jsonb, title=$5, status=$6, revision=revision+1, "
                    "updated_at=now() WHERE organization_id=$1 AND user_id=$2 AND id=$3 AND revision=$7 "
                    "RETURNING revision",
                    o, u, uuid.UUID(state["id"]), payload, state.get("title", "")[:80], state.get("status", "draft"),
                    revision)
        if new is None:
            raise Conflict(state["id"])
        return new

    async def list(self, org, user):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            rows = await conn.fetch(
                "SELECT state FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 "
                "ORDER BY updated_at DESC LIMIT $3", o, u, MAX_PROJECTS)
        return [_summary(json.loads(r["state"]) if isinstance(r["state"], str) else dict(r["state"])) for r in rows]

    async def delete(self, org, user, pid):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            res = await conn.execute(
                "DELETE FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 AND id=$3", o, u, uuid.UUID(pid))
        return res != "DELETE 0"

    async def add_render(self, org, user, pid, version, data, meta):
        if len(data) > MAX_RENDER_BYTES:
            raise ValueError("render too large to keep")
        o, u = self._ids(org, user)
        p = uuid.UUID(pid)
        async with self._pool().acquire() as conn, conn.transaction():
            owned = await conn.fetchval(
                "SELECT 1 FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 AND id=$3", o, u, p)
            if not owned:
                raise KeyError(pid)
            await conn.execute(
                "INSERT INTO cinema_renders(project_id, organization_id, user_id, version, video, meta) "
                "VALUES($1,$2,$3,$4,$5,$6::jsonb) ON CONFLICT (project_id, version) DO NOTHING",
                p, o, u, version, data, json.dumps(meta, default=str))
            await conn.execute(
                "DELETE FROM cinema_renders WHERE project_id=$1 AND version NOT IN "
                "(SELECT version FROM cinema_renders WHERE project_id=$1 ORDER BY version DESC LIMIT $2)",
                p, KEEP_RENDERS)

    async def get_render(self, org, user, pid, version):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            return await conn.fetchval(
                "SELECT video FROM cinema_renders WHERE organization_id=$1 AND user_id=$2 AND project_id=$3 "
                "AND version=$4", o, u, uuid.UUID(pid), version)

    async def add_take(self, org, user, pid, key, data):
        o, u = self._ids(org, user)
        p = uuid.UUID(pid)
        async with self._pool().acquire() as conn, conn.transaction():
            owned = await conn.fetchval(
                "SELECT 1 FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 AND id=$3", o, u, p)
            if not owned:
                raise KeyError(pid)
            await conn.execute(
                "INSERT INTO cinema_takes(project_id, organization_id, user_id, take_key, video) VALUES($1,$2,$3,$4,$5) "
                "ON CONFLICT (project_id, take_key) DO NOTHING", p, o, u, key, data)
            await conn.execute(
                "DELETE FROM cinema_takes WHERE project_id=$1 AND take_key NOT IN "
                "(SELECT take_key FROM cinema_takes WHERE project_id=$1 ORDER BY created_at DESC LIMIT $2)", p, KEEP_TAKES)

    async def get_take(self, org, user, pid, key):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            return await conn.fetchval(
                "SELECT video FROM cinema_takes WHERE organization_id=$1 AND user_id=$2 AND project_id=$3 AND take_key=$4",
                o, u, uuid.UUID(pid), key)

    async def add_picture(self, org, user, pid, data):
        o, u = self._ids(org, user)
        p = uuid.UUID(pid)
        async with self._pool().acquire() as conn, conn.transaction():
            owned = await conn.fetchval(
                "SELECT 1 FROM cinema_projects WHERE organization_id=$1 AND user_id=$2 AND id=$3 FOR UPDATE", o, u, p)
            if not owned:
                raise KeyError(pid)
            if await conn.fetchval("SELECT count(*) FROM cinema_pictures WHERE project_id=$1", p) >= MAX_PICTURES:
                raise Conflict("picture limit reached")
            return str(await conn.fetchval(
                "INSERT INTO cinema_pictures(project_id, organization_id, user_id, picture) VALUES($1,$2,$3,$4) "
                "RETURNING id", p, o, u, data))

    async def get_picture(self, org, user, pid, picture):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            return await conn.fetchval(
                "SELECT picture FROM cinema_pictures WHERE organization_id=$1 AND user_id=$2 AND project_id=$3 AND id=$4",
                o, u, uuid.UUID(pid), uuid.UUID(picture))

    async def delete_picture(self, org, user, pid, picture):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            res = await conn.execute(
                "DELETE FROM cinema_pictures WHERE organization_id=$1 AND user_id=$2 AND project_id=$3 AND id=$4",
                o, u, uuid.UUID(pid), uuid.UUID(picture))
        return res != "DELETE 0"

    async def list_characters(self, org, user):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, profile FROM cinema_characters WHERE organization_id=$1 AND user_id=$2 "
                "ORDER BY created_at DESC LIMIT $3", o, u, MAX_CHARACTERS)
        out = []
        for r in rows:
            prof = json.loads(r["profile"]) if isinstance(r["profile"], str) else dict(r["profile"])
            out.append({"library_id": str(r["id"]), **prof})
        return out

    async def save_character(self, org, user, profile):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn, conn.transaction():
            count = await conn.fetchval(
                "SELECT count(*) FROM cinema_characters WHERE organization_id=$1 AND user_id=$2", o, u)
            if count >= MAX_CHARACTERS:
                raise Conflict("character limit reached")
            cid = await conn.fetchval(
                "INSERT INTO cinema_characters(organization_id, user_id, name, profile) VALUES($1,$2,$3,$4::jsonb) "
                "RETURNING id", o, u, profile["name"][:40], json.dumps(profile, ensure_ascii=False))
        return {"library_id": str(cid), **profile}

    async def delete_character(self, org, user, cid):
        o, u = self._ids(org, user)
        async with self._pool().acquire() as conn:
            res = await conn.execute(
                "DELETE FROM cinema_characters WHERE organization_id=$1 AND user_id=$2 AND id=$3",
                o, u, uuid.UUID(cid))
        return res != "DELETE 0"


async def init_cinema_schema(conn) -> None:
    await conn.execute(SCHEMA_SQL)
    await conn.execute(INTERRUPT_SQL)
