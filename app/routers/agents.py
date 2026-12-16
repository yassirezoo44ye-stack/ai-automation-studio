import contextlib
import json
import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.ai.models import CompletionRequest, Message
from app.core.ai.skills import compose_skill_system, skill_catalog, validate_skill_ids
from app.core.ai.context.manager import budget_history
from app.core.ai.inference.engine import InferenceEngine
from app.core.auth import owner_user_id
from app.core.db import get_pool, ensure_agents_table
from app.core.helpers import resolve_project_id
from app.core.org_quota import check_org_quota, record_org_tokens
from app.core.security import ai_rate_limit

log = logging.getLogger(__name__)

router = APIRouter(tags=["agents"])


class AgentSkills(BaseModel):
    skill_ids: list[str] = Field(default_factory=list, max_length=3)

    @field_validator("skill_ids")
    @classmethod
    def valid_skills(cls, value: list[str]) -> list[str]:
        return validate_skill_ids(value)


class AgentCreate(AgentSkills):
    name: str = Field(..., min_length=1, max_length=100)
    avatar: str | None = "🤖"
    system_prompt: str = Field(..., min_length=1, max_length=8000)
    model: str | None = "claude-sonnet-4-6"
    temperature: float | None = 1.0
    description: str | None = None
    project_id: str | None = None


class AgentUpdate(AgentSkills):
    name: str | None = None
    avatar: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    temperature: float | None = None
    description: str | None = None


class AgentChatRequest(BaseModel):
    agent_id: str
    prompt: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    project_id: str | None = "demo"


@router.get("/api/agents/skills")
async def list_agent_skills(request: Request):
    async with get_pool().acquire() as conn:
        await owner_user_id(conn, request)
    return {"skills": skill_catalog(), "max_selected": 3}


@router.post("/api/agents")
async def create_agent(body: AgentCreate, request: Request):
    await ensure_agents_table()
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        pid = None
        if body.project_id and body.project_id != "demo":
            pid = await resolve_project_id(conn, body.project_id, uid)
        aid = await conn.fetchval(
            "INSERT INTO ai_agents (user_id,project_id,name,avatar,description,system_prompt,model,temperature,skill_ids) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id",
            uid, pid, body.name, body.avatar or "🤖",
            body.description, body.system_prompt, body.model or "claude-sonnet-4-6", body.temperature or 1.0, body.skill_ids,
        )
    return {"id": str(aid), "message": "Agent created"}


@router.get("/api/agents")
async def list_agents(request: Request):
    await ensure_agents_table()
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        rows = await conn.fetch(
            "SELECT id,name,avatar,description,system_prompt,model,temperature,skill_ids,message_count,created_at "
            "FROM ai_agents WHERE user_id=$1 ORDER BY created_at DESC",
            uid,
        )
    return [{"id": str(r["id"]), "name": r["name"], "avatar": r["avatar"],
             "description": r["description"], "system_prompt": r["system_prompt"],
             "model": r["model"], "temperature": r["temperature"],
             "skill_ids": r["skill_ids"], "message_count": r["message_count"],
             "created_at": r["created_at"].isoformat()} for r in rows]


@router.get("/api/agents/{agent_id}")
async def get_agent(agent_id: str, request: Request):
    await ensure_agents_table()
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        r = await conn.fetchrow("SELECT * FROM ai_agents WHERE id=$1 AND user_id=$2", uuid.UUID(agent_id), uid)
    if not r:
        raise HTTPException(404, "Agent not found")
    return dict(r)


@router.put("/api/agents/{agent_id}")
async def update_agent(agent_id: str, body: AgentUpdate, request: Request):
    await ensure_agents_table()
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        result = await conn.execute(
            "UPDATE ai_agents SET name=COALESCE($1,name), avatar=COALESCE($2,avatar), "
            "description=COALESCE($3,description), system_prompt=COALESCE($4,system_prompt), "
            "model=COALESCE($5,model), temperature=COALESCE($6,temperature), skill_ids=COALESCE($9,skill_ids), updated_at=NOW() "
            "WHERE id=$7 AND user_id=$8",
            body.name, body.avatar, body.description, body.system_prompt,
            body.model, body.temperature, uuid.UUID(agent_id), uid,
            body.skill_ids if "skill_ids" in body.model_fields_set else None,
        )
    if result == "UPDATE 0":
        raise HTTPException(404, "Agent not found")
    return {"message": "Updated"}


@router.delete("/api/agents/{agent_id}")
async def delete_agent(agent_id: str, request: Request):
    await ensure_agents_table()
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        result = await conn.execute("DELETE FROM ai_agents WHERE id=$1 AND user_id=$2", uuid.UUID(agent_id), uid)
    if result == "DELETE 0":
        raise HTTPException(404, "Agent not found")
    return {"message": "Deleted"}


@router.post("/api/agents/{agent_id}/chat/stream")
async def agent_chat_stream(agent_id: str, req: AgentChatRequest, request: Request):
    from app.ai.tools import get_schema
    from app.core.reliability import get_bulkhead
    bulkhead = get_bulkhead("agents", 16)
    ai_rate_limit(request)
    org_id = await check_org_quota(request)

    await ensure_agents_table()

    history: list[dict] = []
    conv_id: uuid.UUID | None = None

    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        agent = await conn.fetchrow(
            "SELECT * FROM ai_agents WHERE id=$1 AND user_id=$2", uuid.UUID(agent_id), uid,
        )
        if not agent:
            raise HTTPException(404, "Agent not found")

        system = compose_skill_system(agent["system_prompt"], agent.get("skill_ids") or [])

        if req.conversation_id:
            try:
                conv_id = uuid.UUID(req.conversation_id)
            except ValueError:
                raise HTTPException(400, "Invalid conversation_id") from None
            owned = await conn.fetchval(
                "SELECT 1 FROM conversations c JOIN projects p ON c.project_id=p.id "
                "WHERE c.id=$1 AND p.user_id=$2",
                conv_id, uid,
            )
            if not owned:
                raise HTTPException(404, "Conversation not found")
            rows = await conn.fetch(
                "SELECT role, content FROM messages WHERE conversation_id=$1 ORDER BY created_at", conv_id)
            history = [{"role": r["role"], "content": r["content"]} for r in rows]
        else:
            pid = await resolve_project_id(conn, req.project_id, uid)
            conv_id = await conn.fetchval(
                "INSERT INTO conversations (project_id, title) VALUES ($1,$2) RETURNING id",
                pid, req.prompt[:60],
            )
        await conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES ($1,'user',$2)",
            conv_id, req.prompt,
        )
        await conn.execute("UPDATE conversations SET updated_at=NOW() WHERE id=$1", conv_id)

    history.append({"role": "user", "content": req.prompt})

    async def event_stream():
        try:
            bulkhead_cm = bulkhead.acquire()
            await bulkhead_cm.__aenter__()
        except Exception:
            yield f"data: {json.dumps({'type': 'error', 'message': 'Server is at capacity — please retry shortly.'})}\n\n"
            return
        full_text = ""
        try:
            yield f"data: {json.dumps({'type':'conv_id','conv_id':str(conv_id)})}\n\n"

            # P0 context budgeting — same fix and rationale as chat.py's
            # run_stream (see app/core/ai/context/manager.py's
            # budget_history() docstring). A ContextBudgetError here is
            # caught by this function's own except Exception below, same
            # SSE error channel already used for provider errors.
            budgeted_history = budget_history(
                history, model=agent["model"] or "claude-sonnet-4-6",
                max_tokens=2048, system=system,
            )

            request_obj = CompletionRequest(
                messages=[Message(role=h["role"], content=h["content"]) for h in budgeted_history],
                model=agent["model"] or "claude-sonnet-4-6",
                max_tokens=2048,
                temperature=1.0,  # match Anthropic's own API default (see chat.py's migration)
                system=system,
                conversation_id=None,  # agents.py reuses chat.py's own conversations/messages
                prompt_id=None,        # tables, distinct from AIGateway's ai_conversations/
                memory_enabled=False,  # ai_messages — same isolation as chat.py's migration.
                # Only the Luffy template receives these non-mutating
                # built-ins. Other custom agents keep tools disabled. Never
                # pass the platform-wide registry, which may contain plugins
                # or external actions with broader permissions.
                tools=(
                    [
                        schema
                        for name in ("get_current_time", "calculate")
                        if (schema := get_schema(name))
                    ]
                    if agent.get("avatar") == "luffy"
                    else None
                ),
                stream=True,
            )
            engine = InferenceEngine(pool=get_pool())
            total_tokens = 0
            stream_error: str | None = None

            async for chunk in engine.stream(
                request_obj, user_id=str(uid), org_id=None, auto_tools=agent.get("avatar") == "luffy",
            ):
                ctype = chunk.get("type")
                if ctype == "delta":
                    text = chunk.get("text") or ""
                    if text:
                        full_text += text
                        yield f"data: {json.dumps({'type':'delta','text':text})}\n\n"
                elif ctype == "usage" and chunk.get("usage"):
                    total_tokens = chunk["usage"].get("total_tokens", 0)
                elif ctype == "error":
                    stream_error = chunk.get("error") or "Unknown AI provider error"
                    break

            if stream_error:
                yield f"data: {json.dumps({'type':'error','message':stream_error})}\n\n"
                return

            if total_tokens:
                with contextlib.suppress(Exception):
                    await record_org_tokens(org_id, total_tokens, str(conv_id), ref_type="agents")

            try:
                async with get_pool().acquire() as conn:
                    async with conn.transaction():
                        await conn.execute(
                            "INSERT INTO messages (conversation_id, role, content) VALUES ($1,'assistant',$2)",
                            conv_id, full_text,
                        )
                        await conn.execute("UPDATE conversations SET updated_at=NOW() WHERE id=$1", conv_id)
                        await conn.execute(
                            "UPDATE ai_agents SET message_count=message_count+1, updated_at=NOW() WHERE id=$1",
                            uuid.UUID(agent_id),
                        )
            except Exception as error:
                log.warning("Agent reply persistence failed (%s)", type(error).__name__)
                yield f"data: {json.dumps({'type':'error','message':'Failed to save agent reply. Please retry.'})}\n\n"
                return
            # The browser can disconnect as soon as it receives this frame.
            # A completion is truthful only after the transaction committed.
            yield f"data: {json.dumps({'type':'done'})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type':'error','message':str(e)})}\n\n"
        finally:
            await bulkhead_cm.__aexit__(None, None, None)

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
