import asyncio
from hashlib import sha256
import io
import json
import re
import logging
import os as _os
import shutil
import time
import zipfile
import uuid
from pathlib import Path

import anthropic
from anyio import CancelScope, to_thread
import httpx
from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.ai.models import CompletionRequest, Message
from app.core.ai.inference.engine import InferenceEngine
from app.core.auth import owner_user_id, owner_email
from app.core.commerce_builder import CONTRACT, is_store_request, store_chunks, store_plan, store_files, validate_store_workspace
from app.core.build_delivery import normalize_plan_stack, validate_delivery
from app.core.model_preferences import BuildModel, DEFAULT_MODEL
from app.core.db import get_pool
from app.core.filesystem import workspace, safe_path
from app.core.helpers import resolve_project_id, anthropic_error_message, strip_fences
from app.core.org_quota import check_org_quota, record_org_tokens
from app.core.source_export import source_files
from app.core.security import ai_rate_limit
from app.execution import process_mgr
from app.execution.runner import run_stream, run_sync
import contextlib

log = logging.getLogger(__name__)

# Existing owner quota policy. This identity check does not select a mock
# provider and never replaces authentication or project ownership checks.
# Keep the identity constant in sync with tests/test_dev_mode.py.
_DEV_ACCOUNT: str = _os.getenv("DEV_ACCOUNT_EMAIL", "yassirezoo44.ye@gmail.com")


def _is_dev_account(request: Request) -> bool:
    """True iff the authenticated user is the dev/owner account.

    Uses the HMAC or JWT-verified email from owner_email() — never a raw
    request param.  Returns False on any error (auth exceptions, missing
    credentials) so the function is always safe to call.
    """
    try:
        email = owner_email(request)
        is_dev = email == _DEV_ACCOUNT
        log.info("_is_dev_account: email=%r is_dev=%s", email, is_dev)
        return is_dev
    except Exception as exc:
        log.info("_is_dev_account: raised %s — %s", type(exc).__name__, exc)
        return False


router = APIRouter(tags=["build"])


BUILD_SYSTEM = """You are an expert software engineer and code generator.
When the user asks you to build something, respond ONLY with a valid JSON object (no markdown, no explanation outside the JSON).

JSON schema:
{
  "description": "Short description of what was built",
  "files": [
    {"path": "relative/path/to/file.ext", "content": "full file content as string"}
  ],
  "run_command": "command to run the program (e.g. python main.py)",
  "language": "primary language (python, javascript, html, etc.)"
}

Rules:
- Always include a README.md explaining how to use the program
- Use relative paths only, never absolute
- Make programs self-contained and runnable
- For Python: include a requirements.txt if needed
- Use a static HTML page only for explicitly static sites. Stores and transactional apps require a real backend and persistence.
- Write clean, working, production-quality code
"""

BUILD_UNIFIED_SYSTEM = """You are a senior full-stack software engineer.
Build a complete, production-quality, runnable project for the user's request.

Output EVERY file using EXACTLY this format — no deviations, no preamble:

<<<FILE: relative/path/to/file.ext>>>
[complete file content — no fences, no truncation, no placeholder comments]
<<<ENDFILE>>>

Rules:
- Start immediately with the first <<<FILE: ...>>> line — no introduction.
- Write EVERY file the project needs end-to-end (entry point, dependencies, README.md, .env.example if needed).
- Use relative paths only (e.g. src/main.py, not /app/src/main.py).
- Write COMPLETE file content — never use "..." or "# add more here".
- Write clean, secure code: validate inputs, parameterise SQL, escape output.
- A single static HTML file is allowed only for explicitly static sites. Stores, accounts, payments, inventory and orders require a real backend, database and authorization; never simulate them with localStorage.
- External services must be labeled unconfigured until connected. Never claim income, payment success or deployment without evidence.
- For Python: include requirements.txt when 3rd-party packages are needed.
- For Node: place package.json at the WORKSPACE ROOT (never inside backend/ or server/). Always include a "start" script, e.g. {"scripts": {"start": "node src/server.js"}}. Only create backend/ or frontend/ subdirectories when the user explicitly requests a split frontend+backend architecture.
- For Node entry points: use src/server.js or server.js (not backend/src/server.js).

After ALL files, append metadata on its own line (no extra text):
<<<META>>>
{"description":"one line","run_command":"e.g. python main.py","language":"primary language"}
<<<ENDMETA>>>
"""

BUILD_MAX_FILES = 30


class _BuildParser:
    """
    Line-by-line state machine that parses the Claude stream.

    Transitions:
      preamble  →  in_file  (on <<<FILE: path>>>)
      in_file   →  preamble (on <<<ENDFILE>>>, emits file_done)
      preamble  →  in_meta  (on <<<META>>>)
      in_meta   →  done     (on <<<ENDMETA>>>, emits meta_done)
    """

    def __init__(self):
        self.state = "preamble"
        self.current_path = ""
        self.content_lines: list[str] = []
        self.meta_lines: list[str] = []
        self.completed_files: list[str] = []

    def feed(self, line: str):
        """Return (event_type, data) or None."""
        if self.state == "preamble":
            if line.startswith("<<<FILE: ") and line.endswith(">>>"):
                self.current_path = line[9:-3].strip()
                self.content_lines = []
                self.state = "in_file"
                return ("file_start", self.current_path)
            if line.strip() == "<<<META>>>":
                self.meta_lines = []
                self.state = "in_meta"
        elif self.state == "in_file":
            if line.strip() == "<<<ENDFILE>>>":
                content = "\n".join(self.content_lines)
                path = self.current_path
                self.completed_files.append(path)
                self.state = "preamble"
                return ("file_done", (path, content))
            self.content_lines.append(line)
        elif self.state == "in_meta":
            if line.strip() == "<<<ENDMETA>>>":
                self.state = "done"
                return ("meta_done", "\n".join(self.meta_lines))
            self.meta_lines.append(line)
        return None





class PlanRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)


PLAN_SYSTEM = """You are a senior software architect. Analyze the user's request and produce a concise, structured build plan.

Respond ONLY with valid JSON matching this exact schema — no markdown, no preamble, no trailing text:
{
  "name": "Application name (3-5 words)",
  "description": "One-sentence description of what this application does",
  "tech_stack": {"frontend": "e.g. React", "backend": "e.g. FastAPI", "database": "e.g. PostgreSQL"},
  "pages": ["PageName", "PageName2"],
  "database_tables": ["table_name", "table_name2"],
  "api_routes": ["/api/resource"],
  "agents": ["Agent Name — one-line purpose"],
  "workflows": ["Trigger → Action → Outcome"],
  "integrations": ["Service Name"],
  "estimated_files": 12,
  "complexity": "simple"
}

Rules:
- pages: 0-8 main screens; one page is valid for a single-page tool.
- database_tables: 0-8 core data entities; use [] if there is no database.
- api_routes: 0-8 REST endpoints; use [] if there is no backend.
- tech_stack: for each absent technology use the exact string "none", even in an Arabic plan. Do not invent a backend or database for an explicitly browser-only app. Do not omit backend, persistence or access controls for transactional apps.
- agents: 0-3 items (AI agents that will automate tasks; empty array if none needed)
- workflows: 0-3 items (automated sequences; empty array if none needed)
- integrations: 0-4 items (external services needed; empty array if none)
- complexity: one of "simple" | "moderate" | "complex"
- estimated_files: realistic number (simple=5-10, moderate=10-20, complex=20-35)
Be concise and realistic. Do not invent features not implied by the request."""


class BuildRequest(BaseModel):
    model: BuildModel = DEFAULT_MODEL
    project_id: str
    prompt: str = Field(..., min_length=1, max_length=10000)
    # Optional: approved BuildPlan from /api/build/plan.
    # When present, injected into the code-generation prompt so the generator
    # produces files that match the pages, DB tables, and API routes the user
    # reviewed and approved — rather than free-form interpretation of the prompt.
    # Not a security-sensitive field: it only steers output style, not auth/quota.
    plan: dict | None = None


class RunRequest2(BaseModel):
    command: str | None = None


class FileWrite(BaseModel):
    path: str
    content: str


class FileSyncRequest(BaseModel):
    files: list[FileWrite]


@router.post("/api/build")
async def build_program(req: BuildRequest, request: Request):
    from app.core.reliability import get_bulkhead
    org_id = await check_org_quota(request)
    # Ownership verified BEFORE any AI call or workspace write — previously
    # this ran after files were already written to workspace(req.project_id),
    # so an attacker could get Claude-generated content written into another
    # user's workspace before the (still-correct) 404 was ever evaluated.
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        await resolve_project_id(conn, req.project_id, uid)

    if is_store_request(req.prompt):
        if req.plan and req.plan != store_plan():
            raise HTTPException(409, "Regenerate and approve the supported runnable store plan.")
        ws = workspace(req.project_id)
        validate_store_workspace(ws)
        for path, content in store_files().items():
            dest = safe_path(ws, path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(dest.write_text, content, 'utf-8')
        return {"delivery": validate_delivery(req.prompt, store_plan(), store_files(), "python main.py"),
                "description": store_plan()["description"], "files": list(store_files()),
                "run_command": "python main.py", "language": "python", "workspace": str(ws)}

    request_obj = CompletionRequest(
        messages=[Message(role="user", content=req.prompt)],
        model=req.model,
        max_tokens=16000,
        temperature=1.0,  # match Anthropic's own API default (see chat.py's migration for why)
        system=BUILD_SYSTEM,
        conversation_id=None,
        prompt_id=None,
        memory_enabled=False,
        tools=None,
        stream=False,
    )
    engine = InferenceEngine(pool=get_pool())
    async with get_bulkhead("build", 8).acquire():
        try:
            resp = await engine.complete(
                request_obj, user_id=str(uid), org_id=None, auto_tools=False,
            )
        except anthropic.BadRequestError as e:
            raise HTTPException(402, anthropic_error_message(e)) from None
        except RuntimeError as e:
            raise HTTPException(503, str(e)) from None
        except Exception as e:
            raise HTTPException(502, str(e)) from None

    await record_org_tokens(org_id, resp.usage.total_tokens, req.project_id)
    raw = strip_fences(resp.content)
    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(502, f"Claude returned non-JSON: {raw[:200]}") from None

    delivered = {f['path']: f['content'] for f in result.get('files', [])}
    delivery = validate_delivery(req.prompt, req.plan, delivered, result.get('run_command', ''))
    ws = workspace(req.project_id)
    written = []
    for f in result.get("files", []):
        dest = safe_path(ws, f["path"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(f["content"], encoding="utf-8")
        written.append(f["path"])

    async with get_pool().acquire() as conn:
        await conn.execute(
            "INSERT INTO usage_logs (user_id, action, details) VALUES ($1,'build',$2)",
            uid, json.dumps({"prompt": req.prompt[:80], "files": written, "project_id": req.project_id}),
        )

    return {
        "delivery": delivery,
        "description": result.get("description", ""),
        "files": written,
        "run_command": result.get("run_command", ""),
        "language": result.get("language", ""),
        "workspace": str(ws),
    }


def _build_prompt_with_spec(prompt: str, spec_context: str) -> str:
    """
    Inject a validated AppSpec JSON into the code-generation prompt (P0-A).

    When spec_context is non-empty, Claude receives the validated entity names,
    column types, pages, and roles produced by generate_spec() — structured
    information that steers code generation toward the correct data model and
    away of freely invented schema.  When spec_context is empty (dev-mock path
    or spec-gen failure), the raw prompt is returned unchanged so the fallback
    is identical to the pre-P0-A behaviour.
    """
    if not spec_context:
        return prompt
    return (
        "<validated_app_spec>\n"
        f"{spec_context}\n"
        "</validated_app_spec>\n\n"
        f"Build this application: {prompt}"
    )


def _build_prompt_with_plan(prompt: str, plan: dict | None) -> str:
    """
    Inject an approved BuildPlan JSON into the code-generation prompt.

    When plan is non-empty, the code generator (the real inference provider) receives
    the exact pages, DB tables, API routes, agents, and workflows the user reviewed
    and approved via the Build Plan panel — so generated files match the approved
    design instead of free-form prompt interpretation.

    This is called AFTER _build_prompt_with_spec so both validated spec and approved
    plan are available to the generator.  The plan XML wrapper lets the generator
    detect it and branch into plan-based multi-file generation.
    """
    if not plan:
        return prompt
    plan_json = json.dumps(plan, ensure_ascii=False, indent=2)
    return (
        "<approved_plan>\n"
        f"{plan_json}\n"
        "</approved_plan>\n\n"
        f"Build this application: {prompt}"
    )


# Local workspaces belong to this worker. Only one streamed generation may
# replace a given workspace in this process at a time.
_active_stream_builds: set[str] = set()


# Limit persisted previews independently from the transport and browser limits.
_STATIC_PREVIEW_MAX_BYTES = 512 * 1024


def _static_preview_candidate(files: dict[str, str], delivery: dict) -> str | None:
    if set(files) != {"index.html"} or delivery.get("requires_backend"):
        return None
    html = files["index.html"]
    return html if html.strip() and len(html.encode("utf-8")) <= _STATIC_PREVIEW_MAX_BYTES else None


async def _save_static_preview(project_id: str, owner: uuid.UUID, html: str) -> bool:
    async with get_pool().acquire() as conn:
        result = await conn.execute(
            "INSERT INTO project_static_previews (project_id, html) "
            "SELECT id, $3 FROM projects WHERE id=$1 AND user_id=$2 "
            "ON CONFLICT (project_id) DO UPDATE SET html=EXCLUDED.html, saved_at=now()",
            uuid.UUID(project_id), owner, html,
        )
    return result == "INSERT 0 1"


async def _owned_static_preview(project_id: uuid.UUID, request: Request):
    async with get_pool().acquire() as conn:
        owner = await owner_user_id(conn, request)
        artifact = await conn.fetchrow(
            "SELECT s.html, s.saved_at FROM project_static_previews s "
            "JOIN projects p ON p.id=s.project_id WHERE p.id=$1 AND p.user_id=$2",
            project_id, owner,
        )
    if not artifact:
        raise HTTPException(404, "No saved static preview")
    return artifact


@router.get("/api/projects/{project_id}/static-preview")
async def get_static_preview(project_id: uuid.UUID, request: Request, response: Response):
    artifact = await _owned_static_preview(project_id, request)
    response.headers["Cache-Control"] = "private, no-store"
    html = artifact["html"]
    return {
        "path": "index.html", "content": html, "saved_at": artifact["saved_at"],
        "revision": sha256(html.encode("utf-8")).hexdigest(),
    }


@router.get("/api/projects/{project_id}/static-preview/download")
async def download_static_preview(project_id: uuid.UUID, request: Request, revision: str | None = None):
    artifact = await _owned_static_preview(project_id, request)
    html_bytes = artifact["html"].encode("utf-8")
    if revision != sha256(html_bytes).hexdigest():
        raise HTTPException(409, "Saved preview changed; refresh before downloading")
    # Only completed snapshot bytes, never workspace files or repository metadata.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html_bytes)
    name = f"flow-html-{project_id.hex[:8]}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class _BuildStreamingResponse(StreamingResponse):
    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            # A client can disconnect while ASGI is sending a frame, not only
            # while awaiting the next one. Close the owned generator either way.
            with CancelScope(shield=True):
                await self.body_iterator.aclose()


def _write_validated_files(ws: Path, files: dict[str, str]) -> None:
    # Resolve every path before touching existing files.
    destinations = [(safe_path(ws, path), content) for path, content in files.items()]
    for dest, content in destinations:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, "utf-8")


@router.post("/api/build/stream")
async def build_stream(req: BuildRequest, request: Request):
    """
    Single-call async streaming build with an explicit verified delivery boundary.

    Root-cause fix for "No files yet":
      - AsyncAnthropic: async for text in stream.text_stream yields control to
        the event loop between tokens — event loop NEVER blocks.
      - Single LLM call: no N+1 round-trips that allow the proxy to time out.
      - Parses <<<FILE: path>>> / <<<ENDFILE>>> delimiters in real-time.
      - Reports draft files during generation and persists only a validated delivery.
      - Heartbeat every 15 s keeps the Render proxy alive.
    """
    from app.core.reliability import get_bulkhead
    bulkhead = get_bulkhead("build", 8)
    ai_rate_limit(request, max_calls=10, window=60)
    # Preserve the existing owner quota policy; generation always uses a real provider.
    dev_mode = _is_dev_account(request)
    if not dev_mode:
        org_id = await check_org_quota(request)
    else:
        org_id = None
    # Unlike every other endpoint in this file, req.project_id was never
    # verified against the caller here — uid was fetched but only used
    # later for the usage_logs insert, never to check ownership before
    # workspace(project_id) and the file writes below.
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        project_id = str(await resolve_project_id(conn, req.project_id, uid))

    commerce = is_store_request(req.prompt) or (req.plan or {}).get("delivery_contract") == CONTRACT
    if commerce:
        expected = store_plan()
        if req.plan and req.plan != expected:
            raise HTTPException(409, "Regenerate and approve the runnable store plan: this plan uses another stack or external services not included in the cash-on-delivery scaffold.")
        ws = workspace(project_id)
        validate_store_workspace(ws)

    async def event_stream():
        # Slot held for the whole stream (handler returns before tokens flow).
        try:
            bulkhead_cm = bulkhead.acquire()
            await bulkhead_cm.__aenter__()
        except Exception:
            yield _sse("error", message="Server is at capacity — please retry shortly.")
            return
        try:
            if commerce:
                yield _sse("status", message="Creating the runnable store scaffold and database-backed API…")
            else:
                yield _sse("status", message="🤖 جارٍ الاتصال بـ Claude…")

            # ── P0-A: Generate validated AppSpec to inform code generation ──
            # Calls generate_spec() via the existing AI Gateway so all provider
            # routing, cost tracking, and context budgeting apply automatically.
            # The structured spec (entity names, column types, pages, roles) is
            # injected into Claude's code-gen prompt as <validated_app_spec> XML.
            # Skipped for deterministic commerce and on any error (graceful
            # degradation — raw prompt is used instead, identical to pre-P0 behaviour).
            _spec_context = ""
            if not commerce:
                try:
                    from app.services.app_builder import get_app_builder_service
                    _svc = get_app_builder_service(get_pool())
                    _spec = await _svc.generate_spec(
                        req.prompt,
                        org_id=str(org_id),
                        user_id=str(uid),
                    )
                    _spec_context = json.dumps({
                        "app_name": _spec.name,
                        "entities": [
                            {
                                "name": e.name,
                                "display_name": e.display_name,
                                "columns": [
                                    {"name": c.name, "type": c.type}
                                    for c in e.columns
                                ],
                            }
                            for e in _spec.entities
                        ],
                        "pages": [p.name for p in _spec.pages],
                        "roles": [r.name for r in _spec.roles],
                    }, indent=2)
                    yield _sse("status", message="✅ تم التحقق من هيكل التطبيق")
                except Exception as _spec_exc:
                    log.warning(
                        "P0-A: spec generation skipped (%s) — using raw prompt",
                        _spec_exc,
                    )

            if commerce:
                yield _sse("status", message="Creating runnable storefront, API and persistent SQLite database (cash on delivery).")
                chunk_source = store_chunks()
            else:
                # P0-A spec context + approved plan both injected for real Claude.
                _base_prompt = _build_prompt_with_spec(req.prompt, _spec_context)
                _final_content = _build_prompt_with_plan(_base_prompt, req.plan)
                request_obj = CompletionRequest(
                    messages=[Message(role="user", content=_final_content)],
                    model=req.model,
                    max_tokens=8192,
                    temperature=1.0,  # match Anthropic's own API default (see chat.py's migration)
                    system=BUILD_UNIFIED_SYSTEM,
                    conversation_id=None,
                    prompt_id=None,
                    memory_enabled=False,
                    tools=None,
                    stream=True,
                )
                engine = InferenceEngine(pool=get_pool())
                chunk_source = engine.stream(
                    request_obj, user_id=str(uid), org_id=None, auto_tools=False,
                )

            parser = _BuildParser()
            ws = workspace(project_id)
            buf = ""
            last_heartbeat = time.time()
            stream_error: str | None = None
            total_tokens = 0
            delivered: dict[str, str] = {}

            async with contextlib.aclosing(aiter(chunk_source)) as source:
                async for chunk in source:
                    ctype = chunk.get("type")
                    if ctype == "delta":
                        text = chunk.get("text") or ""
                        if not text:
                            continue
                        buf += text

                        # Heartbeat — prevents Render/nginx idle-timeout on long builds
                        now = time.time()
                        if now - last_heartbeat > 15:
                            yield _sse("heartbeat", ts=round(now, 1))
                            last_heartbeat = now

                        # Process complete lines from buffer
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            event = parser.feed(line)
                            if event is None:
                                continue
                            etype, data = event
                            if etype == "file_start":
                                yield _sse("status", message=f"✍️ Preparing {data}…")
                            elif etype == "file_done":
                                path, content = data
                                delivered[path] = content
                                yield _sse("file", path=path, content=content)
                    elif ctype == "usage" and chunk.get("usage"):
                        total_tokens = chunk["usage"].get("total_tokens", 0)
                    elif ctype == "error":
                        stream_error = chunk.get("error") or "Unknown AI provider error"
                        break

            if stream_error:
                log.warning("build_stream provider error: %s", stream_error)
                yield _sse("error", message=stream_error)
                return

            if total_tokens and not dev_mode:
                with contextlib.suppress(Exception):
                    await record_org_tokens(org_id, total_tokens, project_id)

            # Flush remaining buffer (last line without trailing newline)
            if buf.strip():
                event = parser.feed(buf)
                if event and event[0] == "file_done":
                    path, content = event[1]
                    delivered[path] = content
                    yield _sse("file", path=path, content=content)

            if not parser.completed_files:
                yield _sse("error",
                           message="Claude did not produce any files. Try rephrasing your request.")
                return

            meta: dict = {}
            if parser.meta_lines:
                with contextlib.suppress(Exception):
                    meta = json.loads("\n".join(parser.meta_lines))

            if parser.state != "done":
                yield _sse("error", message="Build incomplete: generation ended before all files and startup metadata were delivered.")
                return
            try:
                delivery = validate_delivery(req.prompt, req.plan, delivered, meta.get("run_command", ""))
            except HTTPException as exc:
                yield _sse("error", message=exc.detail)
                return
            # The AnyIO worker finishes a short disk commit even if the client
            # disconnects during it; the per-project guard stays held until then.
            await to_thread.run_sync(_write_validated_files, ws, delivered)
            snapshot: dict[str, bool] = {}
            html = _static_preview_candidate(delivered, delivery)
            if html is not None:
                try:
                    snapshot["static_preview_saved"] = await _save_static_preview(project_id, uid, html)
                except Exception:
                    # Do not include markup, bindings, or credentials in log output.
                    log.warning("Static preview could not be saved for project %s", project_id)
                    snapshot["static_preview_saved"] = False
            yield _sse("done", delivery=delivery, **snapshot,
                       description=meta.get("description", ""),
                       files=parser.completed_files,
                       run_command=meta.get("run_command", ""),
                       language=meta.get("language", ""))

            try:
                async with get_pool().acquire() as conn:
                    await conn.execute(
                        "INSERT INTO usage_logs (user_id, action, details) VALUES ($1,'build',$2)",
                        uid,
                        json.dumps({"prompt": req.prompt[:80], "files": parser.completed_files}),
                    )
            except Exception:
                pass

        except Exception as e:
            log.exception("build_stream error")
            yield _sse("error", message=str(e))
        finally:
            await bulkhead_cm.__aexit__(None, None, None)

    async def guarded_stream():
        if project_id in _active_stream_builds:
            yield _sse("error", code="BUILD_ALREADY_RUNNING", message="A build is already running for this project.")
            return
        _active_stream_builds.add(project_id)
        try:
            async with contextlib.aclosing(event_stream()) as events:
                async for event in events:
                    yield event
        finally:
            _active_stream_builds.discard(project_id)

    return _BuildStreamingResponse(
        guarded_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse(type_: str, **kw) -> str:
    return f"data: {json.dumps({'type': type_, **kw})}\n\n"


@router.post("/api/build/plan")
async def build_plan(req: PlanRequest, request: Request):
    """
    Generate a structured build plan for a prompt.

    Uses a fast model to produce a JSON plan the frontend shows
    for user review and approval before starting the actual build.
    No project is created here — that happens when the user approves.

    Execution order:
      1. Authentication  — owner_user_id() (raises 401/403 if missing)
      2. Rate limit      — ai_rate_limit() (raises 429 if over per-IP limit)
      3. Quota check     — check_org_quota() (raises 429 if org exhausted)
      4. AI completion   — InferenceEngine.complete() (real Anthropic call)
      5. Token recording — handled inside InferenceEngine._post_complete()
    """
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)

    ai_rate_limit(request, max_calls=20, window=60)

    # Dev account skips quota (mirrors build_stream behaviour) so plan
    # generation is never blocked by a depleted org budget during development.
    dev_mode = _is_dev_account(request)
    if not dev_mode:
        org_id = await check_org_quota(request)
    else:
        org_id = None

    if is_store_request(req.prompt):
        return {"plan": store_plan()}

    request_obj = CompletionRequest(
        messages=[Message(role="user", content=req.prompt)],
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        temperature=0.3,
        system=PLAN_SYSTEM,
        conversation_id=None,
        prompt_id=None,
        memory_enabled=False,
        tools=None,
        stream=False,
    )
    engine = InferenceEngine(pool=get_pool())
    try:
        resp = await engine.complete(
            request_obj, user_id=str(uid), org_id=org_id, auto_tools=False,
        )
    except anthropic.BadRequestError as e:
        raise HTTPException(402, anthropic_error_message(e)) from None
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from None
    except Exception as e:
        raise HTTPException(502, str(e)) from None

    raw = strip_fences(resp.content)
    try:
        plan = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(502, f"Plan generation failed: {raw[:200]}") from None

    # Guarantee required array fields are present (defensive normalisation)
    for field in ("pages", "database_tables", "api_routes", "agents", "workflows", "integrations"):
        if not isinstance(plan.get(field), list):
            plan[field] = []

    return {"plan": normalize_plan_stack(plan)}


async def _require_project_owner(project_id: str, request: Request) -> None:
    """Every /api/projects/{project_id}/* endpoint below operates on a
    filesystem workspace and/or a spawned process keyed purely by
    project_id — workspace() only guards against path traversal, it has
    no concept of ownership. Without this check, any authenticated user
    who learns another user's project_id (a UUID, but one that travels
    through URLs, logs, and screenshots) could read, overwrite, delete, or
    run code in a workspace that isn't theirs. Raises 404 (matching
    resolve_project_id's not-found-not-forbidden convention) if the
    caller doesn't own this project."""
    async with get_pool().acquire() as conn:
        uid = await owner_user_id(conn, request)
        await resolve_project_id(conn, project_id, uid)


@router.get("/api/projects/{project_id}/commerce")
async def commerce_project(project_id: str, request: Request):
    await _require_project_owner(project_id, request)
    manifest = safe_path(workspace(project_id), ".flow-commerce.json")
    if not manifest.is_file() or manifest.stat().st_size > 2000:
        raise HTTPException(404, "Not a Flow commerce scaffold")
    try:
        data = json.loads(await asyncio.to_thread(manifest.read_text, encoding="utf-8"))
    except (ValueError, OSError):
        raise HTTPException(404, "Invalid commerce manifest") from None
    if not isinstance(data, dict) or data.get("delivery_contract") != CONTRACT:
        raise HTTPException(404, "Invalid commerce contract")
    ws = workspace(project_id)
    if not all(safe_path(ws, name).is_file() for name in ("main.py", "index.html", "assets/app.js", "assets/style.css", "requirements.txt")):
        raise HTTPException(409, "Store build is incomplete")
    running = process_mgr.get_running(project_id) is not None
    return {"delivery_contract": CONTRACT, "files": sum(safe_path(ws, name).is_file() for name in store_files()),
            "running": running, "preview_url": f"/api/projects/{project_id}/proxy/" if running else None}


@router.get("/api/projects/{project_id}/store-setup")
async def store_owner_setup(project_id: str, request: Request):
    await _require_project_owner(project_id, request)
    secret = safe_path(workspace(project_id), "data/owner-setup.txt")
    if not secret.is_file() or secret.is_symlink() or secret.stat().st_size > 200:
        raise HTTPException(404, "Run the store first. Setup disappears after the owner is configured.")
    token = await asyncio.to_thread(secret.read_text, encoding="utf-8")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", token.strip()):
        raise HTTPException(404, "No valid store setup token")
    from fastapi.responses import JSONResponse
    return JSONResponse({"token": token.strip()}, headers={"Cache-Control": "no-store"})


@router.get("/api/projects/{project_id}/files")
async def list_files(project_id: str, request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    files = []
    for p in sorted(ws.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(ws)).replace("\\", "/")
            files.append({"path": rel, "size": p.stat().st_size})
    return {"files": files, "workspace": str(ws)}


@router.get("/api/projects/{project_id}/files/{file_path:path}")
async def read_file(project_id: str, file_path: str, request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    dest = safe_path(ws, file_path)
    if not dest.exists():
        raise HTTPException(404, "File not found")
    try:
        content = dest.read_text(encoding="utf-8")
    except Exception:
        content = "<binary file>"
    return {"path": file_path, "content": content}


@router.post("/api/projects/{project_id}/sync")
async def sync_files(project_id: str, body: FileSyncRequest, request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    written = []
    for f in body.files:
        dest = safe_path(ws, f.path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(f.content, encoding="utf-8")
        written.append(f.path)
    return {"synced": written}


_UPLOAD_MAX_FILE_BYTES  = 50 * 1024 * 1024   # 50 MB per file
_UPLOAD_MAX_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MB per request


@router.post("/api/projects/{project_id}/upload")
async def upload_files(project_id: str, files: list[UploadFile], request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    saved = []
    total_bytes = 0
    for uf in files:
        safe_name = Path(uf.filename).name
        if not safe_name:
            raise HTTPException(400, "Filename must not be empty")
        dest = safe_path(ws, safe_name)
        content = await uf.read()
        if len(content) > _UPLOAD_MAX_FILE_BYTES:
            raise HTTPException(
                413, f"File '{safe_name}' exceeds the 50 MB per-file limit"
            )
        total_bytes += len(content)
        if total_bytes > _UPLOAD_MAX_TOTAL_BYTES:
            raise HTTPException(413, "Upload batch exceeds the 200 MB total limit")
        dest.write_bytes(content)
        saved.append({"path": safe_name, "size": len(content)})
    return {"saved": saved, "count": len(saved)}


@router.delete("/api/projects/{project_id}/files")
async def clear_workspace(project_id: str, request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True, exist_ok=True)
    return {"message": "Workspace cleared"}


@router.get("/api/projects/{project_id}/download")
async def download_workspace(project_id: str, request: Request):
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    if not ws.exists() or not any(ws.rglob("*")):
        raise HTTPException(404, "No files to download")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in source_files(ws):
            zf.write(p, p.relative_to(ws))
    buf.seek(0)

    name = f"project-{project_id[:8]}.zip"
    return Response(
        content=buf.read(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/api/projects/{project_id}/run/stream")
async def run_project_stream(project_id: str, body: RunRequest2, request: Request):
    """
    Primary Run endpoint — streams SSE events in real time.

    Event types:
      status        — progress update
      log           — one line of stdout/stderr
      html          — static HTML (frontend renders blob URL)
      server_ready  — server started; preview_url = /api/projects/{id}/proxy/
      unsupported   — project not runnable here, shows local hint
      done          — script finished  {exit_code, duration, stdout, stderr}
      error         — fatal error
    """
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)

    # Sync any in-memory files that arrived via the request body
    # (body.files is optional — client may have synced already)
    async def event_gen():
        async for chunk in run_stream(project_id, ws, body.command or None):
            yield chunk

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/projects/{project_id}/run")
async def run_project(project_id: str, body: RunRequest2, request: Request):
    """
    Sync fallback — collects the stream and returns a single JSON response.
    Used by older clients or if SSE is unavailable.
    """
    await _require_project_owner(project_id, request)
    ws = workspace(project_id)
    result = await run_sync(project_id, ws, body.command or None)
    # Map SSE event to HTTP status
    if result.get("type") == "error":
        return Response(
            content=json.dumps(result),
            status_code=400,
            media_type="application/json",
        )
    return result


@router.delete("/api/projects/{project_id}/process")
async def stop_project(project_id: str, request: Request):
    """Kill any running server process for this project."""
    await _require_project_owner(project_id, request)
    await process_mgr.kill(project_id)
    return {"stopped": project_id}


@router.get("/api/projects/{project_id}/process")
async def project_process_status(project_id: str, request: Request):
    """Check whether a server process is currently running for this project."""
    await _require_project_owner(project_id, request)
    rp = process_mgr.get_running(project_id)
    if rp:
        return {
            "running": True,
            "port": rp.port,
            "project_type": rp.project_type,
            "command": " ".join(rp.command),
            "preview_url": f"/api/projects/{project_id}/proxy/",
            "idle_seconds": round(rp.idle_seconds),
        }
    return {"running": False}


@router.api_route(
    "/api/projects/{project_id}/proxy/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
)
async def proxy_to_project(project_id: str, path: str, request: Request):
    """
    Reverse proxy: forwards every request to the running server for this project.
    The server listens on an internal port; this route exposes it to the browser.
    """
    await _require_project_owner(project_id, request)
    try:
        cookie_project_id = str(uuid.UUID(project_id))
    except ValueError:
        raise HTTPException(400, "Invalid project_id") from None
    rp = process_mgr.get_running(project_id)
    if rp is None:
        raise HTTPException(503, detail={
            "error": "No running server",
            "details": (
                f"No server is running for project '{project_id}'. "
                "Click Run to start it."
            ),
        })

    target = f"http://127.0.0.1:{rp.port}/{path}"
    if request.url.query:
        target += f"?{request.url.query}"

    # Forward headers except hop-by-hop
    _HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate",
                   "proxy-authorization", "te", "trailer", "transfer-encoding",
                   "upgrade", "host", "authorization", "x-sub-token", "x-organization-id", "x-flow-preview-origin", "x-flow-store-preview", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "forwarded"}
    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in _HOP_BY_HOP
    }
    # The gateway authenticates ownership, then never shares Flow credentials
    # with generated code. A store may trust this origin only from loopback.
    fwd_headers["x-flow-preview-origin"] = (request.headers.get("origin") or str(request.base_url)).rstrip("/")
    if request.headers.get("x-flow-store-preview") == "1":
        from http.cookies import SimpleCookie
        cookies = SimpleCookie(request.headers.get("cookie", ""))
        fwd_headers.pop("cookie", None)
        if "flow_store_session" in cookies:
            fwd_headers["cookie"] = "flow_store_session=" + cookies["flow_store_session"].value
    body_bytes = await request.body()

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.request(
                method=request.method,
                url=target,
                headers=fwd_headers,
                content=body_bytes,
            )
        # Strip hop-by-hop from response headers
        resp_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in _HOP_BY_HOP
        }
        # Each preview has its own cookie scope; a store login cannot replace
        # another project's session. Preserve repeated Set-Cookie headers.
        resp_headers.pop("set-cookie", None)
        response = Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)
        from http.cookies import SimpleCookie
        for header in resp.headers.get_list("set-cookie"):
            parsed = SimpleCookie()
            parsed.load(header)
            for morsel in parsed.values():
                morsel["path"] = f"/api/projects/{cookie_project_id}/proxy/"
                morsel["domain"] = ""
                response.headers.append("set-cookie", morsel.OutputString())
        return response
    except httpx.ConnectError:
        rp_check = process_mgr.get_running(project_id)
        if rp_check is None:
            raise HTTPException(503, detail={"error": "Server has exited"}) from None
        raise HTTPException(502, detail={"error": "Could not connect to server"}) from None
    except httpx.TimeoutException:
        raise HTTPException(504, detail={"error": "Server request timed out"}) from None
