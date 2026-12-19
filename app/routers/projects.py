import hashlib
import json
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.core.auth import owner_user_id as _owner_user_id
from app.core.db import get_pool

router = APIRouter(tags=["projects"])


def _validate_project_name(v: str) -> str:
    v = v.strip()
    if len(v) < 2:
        raise ValueError("Project name must be at least 2 characters")
    return v


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    client_request_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def name_min_length(cls, v: str) -> str:
        return _validate_project_name(v)


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)

    @field_validator("name")
    @classmethod
    def name_min_length(cls, v: str | None) -> str | None:
        return _validate_project_name(v) if v is not None else v


def _project_response(row):
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "status": row["status"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


async def _insert_project(conn, uid, project: ProjectCreate):
    row = await conn.fetchrow(
        "INSERT INTO projects (user_id, name, description) VALUES ($1,$2,$3) "
        "RETURNING id, name, description, status, created_at, updated_at",
        uid, project.name, project.description,
    )
    await conn.execute(
        "INSERT INTO usage_logs (user_id, action, details) VALUES ($1,'project_created',$2)",
        uid, json.dumps({"project_id": str(row["id"]), "name": project.name}),
    )
    return row


@router.post("/api/projects", status_code=201)
async def create_project(project: ProjectCreate, request: Request):
    async with get_pool().acquire() as conn:
        uid = await _owner_user_id(conn, request)
        request_id = project.client_request_id
        if request_id is None:
            return _project_response(await _insert_project(conn, uid, project))

        # The fingerprint is for matching a normalized request, not authentication.
        fingerprint = hashlib.sha256(json.dumps([project.name, project.description]).encode()).digest()
        async with conn.transaction(isolation="read_committed"):
            # A competing insert waits on the unique key. Lookup uses a new
            # statement snapshot, so it can see that transaction's receipt.
            claimed = await conn.fetchval(
                "INSERT INTO project_creation_requests (user_id, request_id, request_fingerprint) "
                "VALUES ($1,$2,$3) ON CONFLICT (user_id, request_id) DO NOTHING RETURNING TRUE",
                uid, request_id, fingerprint,
            )
            if not claimed:
                row = await conn.fetchrow(
                    "SELECT r.request_fingerprint, p.id, p.name, p.description, p.status, p.created_at, p.updated_at "
                    "FROM project_creation_requests r LEFT JOIN projects p ON p.id=r.project_id AND p.user_id=r.user_id "
                    "WHERE r.user_id=$1 AND r.request_id=$2",
                    uid, request_id,
                )
                if not row or row["request_fingerprint"] != fingerprint or row["id"] is None:
                    raise HTTPException(409, "Project creation request can no longer be replayed")
                return _project_response(row)

            row = await _insert_project(conn, uid, project)
            await conn.execute(
                "UPDATE project_creation_requests SET project_id=$3 WHERE user_id=$1 AND request_id=$2",
                uid, request_id, row["id"],
            )
            return _project_response(row)


@router.get("/api/projects")
async def list_projects(request: Request):
    async with get_pool().acquire() as conn:
        uid = await _owner_user_id(conn, request)
        rows = await conn.fetch(
            "SELECT id, name, description, status, created_at, updated_at "
            "FROM projects WHERE user_id=$1 ORDER BY created_at DESC",
            uid,
        )
    return [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "description": r["description"],
            "status": r["status"],
            "created_at": r["created_at"].isoformat(),
            "updated_at": r["updated_at"].isoformat(),
        }
        for r in rows
    ]


@router.get("/api/projects/{project_id}")
async def get_project(project_id: str, request: Request):
    async with get_pool().acquire() as conn:
        uid = await _owner_user_id(conn, request)
        row = await conn.fetchrow(
            "SELECT id, name, description, status, created_at, updated_at "
            "FROM projects WHERE id=$1 AND user_id=$2",
            uuid.UUID(project_id), uid,
        )
    if not row:
        raise HTTPException(404, "Project not found")
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "status": row["status"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


@router.put("/api/projects/{project_id}")
async def update_project(project_id: str, project: ProjectUpdate, request: Request):
    async with get_pool().acquire() as conn:
        uid = await _owner_user_id(conn, request)
        result = await conn.execute(
            "UPDATE projects "
            "SET name=COALESCE($1,name), description=COALESCE($2,description), updated_at=NOW() "
            "WHERE id=$3 AND user_id=$4",
            project.name, project.description, uuid.UUID(project_id), uid,
        )
    if result == "UPDATE 0":
        raise HTTPException(404, "Project not found")
    return {"message": "Updated"}


@router.delete("/api/projects/{project_id}")
async def delete_project(project_id: str, request: Request):
    async with get_pool().acquire() as conn:
        uid = await _owner_user_id(conn, request)
        result = await conn.execute(
            "DELETE FROM projects WHERE id=$1 AND user_id=$2",
            uuid.UUID(project_id), uid,
        )
    if result == "DELETE 0":
        raise HTTPException(404, "Project not found")
    return {"message": "Deleted"}
