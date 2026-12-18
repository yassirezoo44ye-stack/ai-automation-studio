"""
Agentic OS REST API — full autonomous development platform.

Core execution:
  POST /api/agentos/run          Natural language → agent execution
  POST /api/agentos/collaborate  Multi-task pipeline
  POST /api/agentos/plan         Goal decomposition + execution
  POST /api/agentos/deliberate   Multi-agent voting + execution

Deliverables:
  GET  /api/agentos/deliverables/{id}  Download a file an agent produced

System state:
  GET  /api/agentos/status       Full system status
  GET  /api/agentos/agents       Agent list + per-agent stats
  GET  /api/agentos/memory       Execution history
  GET  /api/agentos/performance  Error rates + underperformers

Self-evolution:
  POST /api/agentos/evolve       Trigger evolution cycle
  GET  /api/agentos/reflections  Self-reflection history

Autonomous development:
  POST /api/agentos/generate     Write a new agent from description
  POST /api/agentos/suggest      Propose new features
  POST /api/agentos/implement    Implement a suggestion
  POST /api/agentos/loop         Run N autonomous improvement cycles

Monitoring:
  GET  /api/agentos/loop/stats   Background loop status
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.core.auth import require_platform_admin
from app.routers.auth_users import get_current_user
from app.core.ai.skills import skill_catalog, validate_skill_ids

log    = logging.getLogger(__name__)
router = APIRouter(tags=["agentos"])


# ── Request models ────────────────────────────────────────────────────────────

class RunRequest(BaseModel):
    input      : str
    workspace  : str | None = None
    project_id : str | None = None
    caller     : str = "api"
    deliberate : bool = False
    skill_id: str | None = None

    @field_validator("skill_id")
    @classmethod
    def valid_skill_id(cls, value: str | None) -> str | None:
        if value is not None:
            validate_skill_ids([value])
        return value

    # Client-generated, so a "live computer" viewer can start listening for
    # this run's narrated steps (see app/agents/liveness.py's publish_step)
    # before firing this request — the id has to be known ahead of time,
    # since this call blocks until the agent finishes. Left unset by
    # callers that don't need live progress; one is generated for them.
    run_id     : str | None = None


class CollaborateRequest(BaseModel):
    tasks    : list[str] = Field(..., min_length=1)
    parallel : bool      = False
    workspace: str | None = None
    caller   : str = "api"
    run_id   : str | None = None


class PlanRequest(BaseModel):
    goal      : str
    workspace : str | None = None
    caller    : str = "api"
    run_id    : str | None = None
    project_id: str | None = None


class EvolveRequest(BaseModel):
    dry_run: bool = False


class GenerateRequest(BaseModel):
    description: str
    agent_name : str | None = None


class SuggestRequest(BaseModel):
    n: int = Field(default=3, ge=1, le=10)


class ImplementRequest(BaseModel):
    index: int


class LoopRequest(BaseModel):
    cycles: int = Field(default=3, ge=1, le=10)


# ── Core execution ────────────────────────────────────────────────────────────

@router.post("/api/agentos/run")
async def agentos_run(req: RunRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id, optional_user_id
    kernel  = get_agent_kernel()
    user_id = await optional_user_id(request)
    org_id  = await optional_org_id(request)

    if req.skill_id and not user_id:
        raise HTTPException(401, "Authentication required for Flow skills")

    async def _run() -> dict:
        result = await kernel.run(
            req.input,
            caller     = req.caller,
            # Resolved from the caller's own bearer token, never a
            # client-supplied field — this becomes deliverable ownership
            # (see app/agents/deliverables.py), so it has to be verified,
            # not merely claimed in the request body.
            user_id    = user_id,
            workspace  = req.workspace,
            project_id = req.project_id,
            deliberate = req.deliberate,
            **({"forced_intent": req.skill_id} if req.skill_id else {}),
            organization_id = org_id,
            run_id     = req.run_id,
        )
        return result.to_dict()

    if not req.run_id:
        # No client-supplied run_id -> nothing to dedup against; kernel.run()
        # generates a fresh one internally for this call, unique by
        # construction.
        return await _run()

    # A duplicate agent run can be side-effecting (send an email, deploy,
    # write files) — unlike JobQueue.submit's idempotency_key, this does
    # NOT fail open: if the dedup mechanism itself is unavailable, refuse
    # rather than risk silently double-executing.
    from app.core.db import get_pool
    from app.core.idempotency import IdempotencyInProgress, idempotent

    entered = False
    try:
        async with idempotent(
            "agent_run", f"{org_id or 'anon'}:{req.run_id}", pool=get_pool(),
        ) as guard:
            entered = True
            if guard.is_replay:
                return guard.cached_result
            result_dict = await _run()
            guard.result = result_dict
            return result_dict
    except IdempotencyInProgress as exc:
        # A genuine concurrent duplicate (e.g. a double-click) — the
        # first call for this exact run_id is still in flight. 409, not
        # 503: the mechanism worked correctly, this isn't an outage.
        raise HTTPException(409, str(exc)) from None
    except Exception:
        if entered:
            # A real failure inside _run() (or committing the guard) — the
            # idempotency row is already correctly marked 'failed' by
            # idempotent() itself; propagate the real error instead of
            # masking it as a dedup problem.
            raise
        log.exception("agent_run idempotency check failed for run_id=%s", req.run_id)
        raise HTTPException(503, "Could not verify request de-duplication — please retry.") from None


@router.post("/api/agentos/collaborate")
async def agentos_collaborate(req: CollaborateRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id, optional_user_id
    kernel  = get_agent_kernel()
    results = await kernel.collaborate(
        req.tasks,
        caller    = req.caller,
        user_id   = await optional_user_id(request),
        workspace = req.workspace,
        parallel  = req.parallel,
        organization_id = await optional_org_id(request),
        run_id    = req.run_id,
    )
    return {
        "tasks"   : req.tasks,
        "results" : [r.to_dict() for r in results],
        "success" : all(r.success for r in results),
        "parallel": req.parallel,
    }


@router.post("/api/agentos/plan")
async def agentos_plan(req: PlanRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id, optional_user_id
    return await get_agent_kernel().plan_and_run(
        req.goal, caller=req.caller, workspace=req.workspace,
        user_id=await optional_user_id(request),
        project_id=req.project_id,
        organization_id=await optional_org_id(request),
        run_id=req.run_id,
    )


@router.post("/api/agentos/deliberate")
async def agentos_deliberate(req: RunRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id, optional_user_id
    kernel = get_agent_kernel()
    result, vote = await kernel.deliberate_and_run(
        req.input,
        caller      = req.caller,
        user_id     = await optional_user_id(request),
        workspace   = req.workspace,
        project_id  = req.project_id,
        organization_id = await optional_org_id(request),
        run_id      = req.run_id,
    )
    return {"result": result.to_dict(), "deliberation": vote}


# ── Deliverables ─────────────────────────────────────────────────────────────

@router.get("/api/agentos/deliverables/{deliverable_id}")
async def agentos_download_deliverable(
    deliverable_id: str, request: Request, user: dict = Depends(get_current_user),
):
    """
    Downloads a file an agent produced (e.g. DeployAgent's zip archive —
    see app/agents/deliverables.py). Requires login. Authorization checks
    ownership FIRST: if the deliverable has a verified owner (the caller
    who was authenticated on the run that produced it), only that same
    caller may download it — an org membership does not override this.
    Only when a deliverable has NO owner on record (e.g. an unauthenticated
    run) does org membership serve as the fallback gate. Either way this
    404s exactly like a nonexistent id on denial, so a caller can't
    distinguish "not yours" / "wrong org" from "doesn't exist".
    """
    from pathlib import Path

    from fastapi.responses import FileResponse

    from app.agents import deliverables
    from app.tenancy.context import optional_org_id

    d = deliverables.get(deliverable_id)
    if d is None:
        raise HTTPException(404, "Deliverable not found")

    owner_user_id = d.get("user_id")
    if owner_user_id:
        if owner_user_id != user["id"]:
            raise HTTPException(404, "Deliverable not found")
    elif d["organization_id"]:
        org_id = await optional_org_id(request)
        if org_id != d["organization_id"]:
            raise HTTPException(404, "Deliverable not found")

    path = Path(d["path"])
    if not path.exists():
        raise HTTPException(404, "Deliverable file no longer exists")

    return FileResponse(
        str(path), filename=d["label"], media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{d["label"]}"'},
    )


# ── System state ──────────────────────────────────────────────────────────────

@router.get("/api/agentos/skills")
async def agentos_skills(user: dict = Depends(get_current_user)):
    return {"skills": skill_catalog(), "mode": "advisory", "tools_enabled": False}


@router.get("/api/agentos/status")
async def agentos_status(request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    return get_agent_kernel().status(organization_id=await optional_org_id(request))


@router.get("/api/agentos/agents")
async def agentos_agents(request: Request):
    """Agent registry is a single, process-wide dict shared by every
    tenant's plugin-installed and self-generated agents — always scoped
    to the caller's own org (built-ins + its own agents), never every
    tenant's custom agents."""
    from app.agents.kernel import get_agent_kernel
    from app.agents.memory import get_memory
    from app.agents.liveness import snapshot as liveness_snapshot
    from app.core.db import ensure_agents_table, get_pool
    from app.tenancy.context import optional_org_id, optional_user_id
    kernel = get_agent_kernel()
    memory = get_memory()
    org_id = await optional_org_id(request)
    running = liveness_snapshot()
    agents = []
    for ag in kernel.visible_agents(org_id):
        stats = memory.stats(ag.name)
        agents.append({
            **ag.to_dict(), "stats": stats.to_dict(),
            "live": running.get(ag.name, {"status": "idle"}),
        })

    # AI Workspace agents are persisted per user in ai_agents; they are
    # separate from AgentKernel's process-wide registry. Include only this
    # authenticated user's saved agents in the AgentOS inventory.
    user_id = await optional_user_id(request)
    custom_agents = []
    if user_id is not None:
        await ensure_agents_table()
        async with get_pool().acquire() as conn:
            custom_agents = await conn.fetch(
                "SELECT id, name, avatar, description FROM ai_agents WHERE user_id=$1::uuid ORDER BY created_at DESC",
                str(user_id),
            )
    for ag in custom_agents:
        name = ag["name"]
        agents.append({
            "id": f"custom:{ag['id']}",
            "name": name,
            "avatar": ag["avatar"],
            "description": ag["description"] or "Custom agent created in Flow",
            "group": "Custom",
            "hints": {},
            "stats": {
                "name": name, "call_count": 0, "success_count": 0,
                "fail_count": 0, "avg_ms": 0.0, "success_rate": 0.0,
                "last_called": None,
            },
            "live": {"status": "idle"},
            "custom": True,
        })
    return {"count": len(agents), "agents": agents}


@router.get("/api/agentos/memory")
async def agentos_memory(request: Request, n: int = 50):
    """Execution history is a single, process-wide log shared by every
    tenant — a record's input/args/error can contain confidential
    business content, so this always scopes to the caller's own verified
    org (or the no-org bucket if the caller isn't in one), never the
    cross-tenant view."""
    from app.agents.memory import get_memory
    from app.tenancy.context import optional_org_id
    from app.core.auth import is_platform_admin
    org_id = await optional_org_id(request)
    # The no-org bucket mixes every caller outside an org (unrelated users),
    # so only a platform admin may read it.
    if not org_id and not await is_platform_admin(request):
        return {"count": 0, "records": []}
    records = get_memory().recent(min(n, 200), org_id=org_id)
    return {"count": len(records), "records": [r.to_dict() for r in reversed(records)]}


@router.get("/api/agentos/performance")
async def agentos_performance(request: Request):
    """Execution stats are keyed by agent name across a single,
    process-wide memory log — scoped to the caller's own org's
    executions, same contract as /api/agentos/memory."""
    from app.agents.memory import get_memory
    from app.tenancy.context import optional_org_id
    org_id       = await optional_org_id(request)
    memory       = get_memory()
    stats        = memory.global_stats(org_id=org_id)
    underperform = memory.underperformers(org_id=org_id)
    total        = memory.total_count(org_id=org_id)
    errors       = sum(s.fail_count for s in stats)
    return {
        "total_executions"      : total,
        "global_error_rate"     : round(errors / total, 3) if total else 0,
        "underperforming_agents": [s.name for s in underperform],
        "agent_stats"           : [s.to_dict() for s in stats],
        "evolution_candidates"  : len(underperform),
    }


# ── Self-evolution ────────────────────────────────────────────────────────────

@router.post("/api/agentos/evolve", dependencies=[Depends(require_platform_admin)])
async def agentos_evolve(req: EvolveRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    kernel = get_agent_kernel()
    org_id = await optional_org_id(request)
    if req.dry_run:
        return kernel.evolution_analysis(org_id)
    return await kernel.evolve(organization_id=org_id)


@router.get("/api/agentos/reflections")
async def agentos_reflections(request: Request, n: int = 20):
    """Reflection insight text is computed from execution stats across
    every tenant (a system-wide self-improvement signal, not attributable
    to one org) — error_rate/execution_count stay aggregate, but
    flagged_agents can name another org's plugin-installed or
    self-generated agent, so it's filtered to what the caller can see."""
    from app.agents.kernel import get_agent_kernel
    from app.agents.reflection import get_reflector
    from app.tenancy.context import optional_org_id
    org_id  = await optional_org_id(request)
    visible = set(get_agent_kernel().visible_agent_names(org_id))
    reflections = get_reflector().to_dict_list()
    for r in reflections:
        r["flagged_agents"] = [a for a in r.get("flagged_agents", []) if a in visible]
    return {"reflections": reflections}


# ── Autonomous development ─────────────────────────────────────────────────────

@router.post("/api/agentos/generate", dependencies=[Depends(require_platform_admin)])
async def agentos_generate(req: GenerateRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    return await get_agent_kernel().generate_agent(
        req.description, req.agent_name,
        organization_id=await optional_org_id(request),
    )


@router.post("/api/agentos/suggest")
async def agentos_suggest(req: SuggestRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    suggestions = await get_agent_kernel().suggest(
        req.n, organization_id=await optional_org_id(request),
    )
    return {"count": len(suggestions), "suggestions": suggestions}


@router.post("/api/agentos/implement", dependencies=[Depends(require_platform_admin)])
async def agentos_implement(req: ImplementRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    return await get_agent_kernel().implement(
        req.index, organization_id=await optional_org_id(request),
    )


@router.post("/api/agentos/loop", dependencies=[Depends(require_platform_admin)])
async def agentos_loop(req: LoopRequest, request: Request):
    from app.agents.kernel import get_agent_kernel
    from app.tenancy.context import optional_org_id
    results = await get_agent_kernel().autonomous_loop(
        req.cycles, organization_id=await optional_org_id(request),
    )
    return {"cycles": req.cycles, "results": results}


# ── Monitoring ────────────────────────────────────────────────────────────────

@router.get("/api/agentos/loop/stats")
async def agentos_loop_stats():
    from app.agents.kernel import get_agent_kernel
    return get_agent_kernel().loop_stats()
