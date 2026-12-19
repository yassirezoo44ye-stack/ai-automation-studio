"""Fail-closed Docker startup gate for the existing, dedicated Flow preview."""
import os
import re
import sys
from collections.abc import Mapping
from urllib.parse import parse_qsl, urlsplit

PROD_FRONTEND = "ai-automation-studio-kohl.vercel.app"
PROD_BACKEND = "https://ai-automation-studio-viio.onrender.com"
BLOCKED_ENV = (
    "REDIS_URL", "SMTP_HOST", "SMTP_USER", "SMTP_PASS", "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET", "GOOGLE_CLIENT_SECRET", "GITHUB_CLIENT_SECRET",
    "MICROSOFT_CLIENT_SECRET", "STUDY_LIBRARY_PUBLISH_KEY",
)


def verify(env: Mapping[str, str]) -> int:
    service_id = env.get("FLOW_PREVIEW_SERVICE_ID", "")
    backend = env.get("FLOW_PREVIEW_BACKEND_ORIGIN", "").rstrip("/")
    host = env.get("FLOW_PREVIEW_DB_HOST", "")
    database = env.get("FLOW_PREVIEW_DB_NAME", "")
    if not (
        re.fullmatch(r"srv-[a-z0-9]+", service_id)
        and re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", backend)
        and backend != PROD_BACKEND
        and re.fullmatch(r"dpg-[a-z0-9]+-[a-z]", host)
        and re.fullmatch(r"flow_[a-z0-9_]*preview[a-z0-9_]*", database)
    ):
        raise ValueError("The dedicated preview identity settings are required.")
    if env.get("RENDER_SERVICE_ID") != service_id:
        raise ValueError("Expected the dedicated Render preview service.")
    try:
        db = urlsplit(env.get("DATABASE_URL", ""))
        options = parse_qsl(db.query, strict_parsing=True)
        valid_db = (
            db.scheme in {"postgresql", "postgres"}
            and db.hostname == host
            and db.port in {None, 5432}
            and db.path == f"/{database}"
            and bool(db.username and db.password)
            and not db.fragment
            and options in ([], [("sslmode", "require")])
        )
    except ValueError:
        valid_db = False
    if not valid_db:
        raise ValueError("Expected the dedicated preview database; no connection was opened.")

    frontend = env.get("FRONTEND_URL", "").rstrip("/")
    allowed_preview_origin = re.fullmatch(r"https://([a-z0-9-]+\.vercel\.app)", frontend)
    if not allowed_preview_origin or allowed_preview_origin[1] == PROD_FRONTEND:
        raise ValueError("FRONTEND_URL must identify the isolated Vercel preview.")
    if env.get("APP_URL", "").rstrip("/") not in {backend, frontend}:
        raise ValueError("APP_URL must identify the preview service or its frontend.")
    extras = {v.strip().rstrip("/") for v in env.get("EXTRA_CORS_ORIGINS", "").split(",") if v.strip()}
    if not extras <= {frontend}:
        raise ValueError("CORS includes a non-preview origin.")
    if any(env.get(name) for name in BLOCKED_ENV):
        raise ValueError("Remove production-only integration settings from the preview.")
    if len(env.get("SESSION_SECRET", "")) < 32:
        raise ValueError("A separate preview session secret is required.")
    raw_port = env.get("PORT", "8000")
    if not re.fullmatch(r"[0-9]{1,5}", raw_port) or not 1 <= int(raw_port) <= 65535:
        raise ValueError("Invalid service port.")
    return int(raw_port)


def main() -> int:
    try:
        port = verify(os.environ)
    except ValueError as exc:
        print(f"Flow preview startup blocked: {exc}", file=sys.stderr)
        return 1
    print("Flow preview configuration verified; starting the application.", flush=True)
    os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "app_main:app",
                              "--host", "0.0.0.0", "--port", str(port)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
