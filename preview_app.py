"""Render-only entry point for the isolated PR #108 review environment."""
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

dsn = urlsplit(os.environ["DATABASE_URL"])
origin = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
host = urlsplit(origin)
if (os.environ.get("FLOW_PR108_SANDBOX") != "1"
        or dsn.path != "/flow_pr108_preview"
        or host.scheme != "https" or not host.hostname or not host.hostname.endswith(".onrender.com")
        or host.netloc != host.hostname or host.path or host.query or host.fragment):
    raise RuntimeError("Expected the isolated Flow PR #108 sandbox environment")

os.environ["APP_URL"] = origin
os.environ["FRONTEND_URL"] = origin

from app.core.db import get_pool
from app.core.passwords import hash_password
from app_main import app
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

EMAIL = "qa-flow-pr108@example.com"
OWNER, PROJECT, CONVERSATION = (uuid.UUID(f"09d41080-51c6-4faf-815d-{i:012}") for i in range(1, 4))
DIST = Path(__file__).resolve().parent / "preview_dist"
base_lifespan = app.router.lifespan_context


@asynccontextmanager
async def preview_lifespan(api):
    async with base_lifespan(api):
        password = os.environ["FLOW_PREVIEW_PASSWORD"]
        if not 24 <= len(password.encode()) <= 72:
            raise RuntimeError("Unexpected preview password format")
        async with get_pool().acquire() as conn, conn.transaction():
            if await conn.fetchval("SELECT current_database()") != "flow_pr108_preview":
                raise RuntimeError("Unexpected database name")
            await conn.execute(
                """INSERT INTO users(id,email,name,password_hash,email_verified) VALUES ($1,$2,'Flow QA',$3,true)
                   ON CONFLICT (id) DO NOTHING""",
                OWNER, EMAIL, hash_password(password),
            )
            await conn.execute("INSERT INTO projects(id,user_id,name) VALUES($1,$2,'Demo Project') ON CONFLICT DO NOTHING", PROJECT, OWNER)
            await conn.execute("INSERT INTO conversations(id,project_id,title) VALUES($1,$2,'طلبات تجريبية') ON CONFLICT DO NOTHING", CONVERSATION, PROJECT)
            rows = [(uuid.uuid5(CONVERSATION, str(i)), CONVERSATION, body) for i,body in enumerate((
                "الطلب A-101 ينتظر تأكيد التوصيل",
                "الطلب A-102 مكتمل",
                "الطلب A-103 ينتظر استلام الفاتورة",
            ))]
            await conn.executemany(
                "INSERT INTO messages(id,conversation_id,role,content) VALUES($1,$2,'user',$3) ON CONFLICT DO NOTHING", rows,
            )
        yield


app.router.lifespan_context = preview_lifespan
app.router.routes[:] = [r for r in app.router.routes if getattr(r, "name", "") not in {"root", "spa_fallback"}]
app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="preview_assets")


@app.get("/{path:path}", include_in_schema=False)
async def preview_frontend(path: str):
    if path.split("/", 1)[0] in {"api", "ws", "workflows"}:
        from fastapi import HTTPException
        raise HTTPException(404)
    target = (DIST / path).resolve()
    return FileResponse(target if target.is_relative_to(DIST) and target.is_file() else DIST / "index.html",
                        headers={"X-Robots-Tag": "noindex"})
