"""CodeSentry V8 web application server.

FastAPI application with isolated surfaces:
- /api/v1/public   : read-only aggregate statistics (no auth required)
- /api/v1/auth     : OAuth2 login, JWT tokens, sessions, API keys, consents
- /api/v1/owner    : authenticated repository-owner tools (masked findings only)
- /api/v1/operator : restricted operator controls (scheduler, emergency stop, audit)

No raw credential values are ever served. The operational database is never
queried directly from browser code; all access goes through these APIs.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.storage.db import connect, is_postgres_configured, migrate
from app.storage.versions import DB_SCHEMA_VERSION
from app.v8 import __version__
from app.v8.auth_routes import router as auth_router
from app.v8.configuration import is_production_https_origin, normalize_public_origin
from app.v8.console import router as operator_router
from app.v8.local_dashboard import router as local_dashboard_router
from app.v8.middleware import SecurityMiddleware
from app.v8.owner import router as owner_router
from app.v8.public import public_stats
from app.v8.public import router as public_router

V8_BASE_URL = normalize_public_origin(
    os.environ.get("CODESENTRY_V8_BASE_URL", ""), "http://127.0.0.1:8766"
)
V8_HOST = os.environ.get("CODESENTRY_V8_HOST", "127.0.0.1")
V8_PORT = int(os.environ.get("PORT", os.environ.get("CODESENTRY_V8_PORT", "8766")))

DB_PATH = Path(
    os.environ.get(
        "CODESENTRY_DB_PATH",
        str(Path(__file__).resolve().parents[2] / "data" / "CodeSentry.db"),
    )
)
# UI assets live with the rest of the application, outside this versioned API
# package. Keep the URL stable so the frontend and API remain same-origin.
STATIC_DIR = Path(__file__).resolve().parents[1] / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Migrate the database on startup."""
    if os.getenv("VERCEL_ENV") == "production":
        required = {
            "CODESENTRY_V8_BASE_URL": os.getenv("CODESENTRY_V8_BASE_URL", "").strip(),
            "CODESENTRY_V8_JWT_SECRET": os.getenv("CODESENTRY_V8_JWT_SECRET", ""),
            "CODESENTRY_GITHUB_CLIENT_ID": os.getenv("CODESENTRY_GITHUB_CLIENT_ID", ""),
            "CODESENTRY_GITHUB_CLIENT_SECRET": os.getenv("CODESENTRY_GITHUB_CLIENT_SECRET", ""),
            "CODESENTRY_GITHUB_TOKENS": os.getenv("CODESENTRY_GITHUB_TOKENS", ""),
            "CODESENTRY_FINGERPRINT_KEY": os.getenv("CODESENTRY_FINGERPRINT_KEY", ""),
        }
        missing = sorted(name for name, value in required.items() if not value.strip())
        database_url = os.getenv("CODESENTRY_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not database_url:
            missing.append("CODESENTRY_DATABASE_URL")
        base_url = normalize_public_origin(required["CODESENTRY_V8_BASE_URL"], "")
        if base_url and not is_production_https_origin(base_url):
            raise RuntimeError(
                "Production CODESENTRY_V8_BASE_URL must be an HTTPS origin only "
                "(no path, query, or fragment)."
            )
        if len(required["CODESENTRY_V8_JWT_SECRET"]) < 32:
            raise RuntimeError(
                "Production CODESENTRY_V8_JWT_SECRET must be at least 32 characters."
            )
        email_enabled = os.getenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").strip().lower()
        if email_enabled in {"1", "true", "yes", "on"}:
            for name in (
                "CODESENTRY_SMTP_HOST",
                "CODESENTRY_SMTP_USERNAME",
                "CODESENTRY_SMTP_PASSWORD",
                "CODESENTRY_SMTP_FROM",
            ):
                if not os.getenv(name, "").strip():
                    missing.append(name)
        if missing:
            raise RuntimeError(
                "Production configuration is incomplete: " + ", ".join(sorted(set(missing)))
            )
    if not is_postgres_configured():
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = connect() if is_postgres_configured() else connect(str(DB_PATH))
    try:
        migrate(conn)
    finally:
        conn.close()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="CodeSentry V8",
        description="Public stats, owner portal and operator console.",
        version=__version__,
        docs_url="/api/v1/docs",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,  # smaller attack surface
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted({V8_BASE_URL, "http://127.0.0.1:8766", "http://localhost:8766"}),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        max_age=600,
    )
    # Security headers, rate limiting, audit
    # Route-level audit events are written only after successful authorization.
    # Middleware must never trust caller-supplied X-Operator identity headers.
    app.add_middleware(SecurityMiddleware, rate_limit_enabled=True)

    for router in (
        public_router,
        auth_router,
        owner_router,
        operator_router,
        local_dashboard_router,
    ):
        app.include_router(router)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", tags=["ui"])
    @app.get("/dashboard", tags=["ui"])
    async def dashboard_ui() -> HTMLResponse:
        """Serve the public page with a safe aggregate snapshot already visible.

        JavaScript refreshes these same public metrics after load. Server
        rendering keeps the dashboard useful if a CDN module or browser script
        fails, and ensures the initial HTML never looks like an empty shell.
        """
        page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

        def read_public_snapshot() -> dict[str, object]:
            # Keep the complete SQLite connection lifecycle in one worker
            # thread; sqlite connections are thread-bound by default.
            conn = connect() if is_postgres_configured() else connect(str(DB_PATH))
            try:
                return public_stats(conn)
            finally:
                conn.close()

        snapshot = await run_in_threadpool(read_public_snapshot)
        labels = (
            ("total_repositories", "Repositories scanned"),
            ("total_scans", "Scan runs"),
            ("total_findings", "Candidate findings"),
            ("recent_scans", "Scans · last 24 hours"),
            ("recent_findings", "Candidates · last 24 hours"),
        )
        cards = "".join(
            "<div><dt>{}</dt><dd>{}</dd></div>".format(escape(label), f"{int(snapshot[key]):,}")
            for key, label in labels
        )
        stats_markup = f'<dl id="stats" aria-label="Public aggregate totals">{cards}</dl>'
        page = page.replace('<dl id="stats"></dl>', stats_markup, 1)
        page = page.replace(
            'id="status" role="status">Loading…</span>',
            'id="status" role="status">Server snapshot loaded · refreshing…</span>',
            1,
        )
        return HTMLResponse(page)

    @app.get("/owner", tags=["ui"])
    async def owner_dashboard_ui() -> FileResponse:
        return FileResponse(STATIC_DIR / "owner.html")

    @app.get("/api/v1/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "codesentry-v8", "version": app.version}

    @app.get("/api/v1/version", tags=["meta"])
    async def version() -> dict[str, str]:
        return {"version": app.version, "database_schema": str(DB_SCHEMA_VERSION)}

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Keep headers such as WWW-Authenticate and Retry-After.
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.detail, "code": "http_error"},
            headers=exc.headers,
        )

    return app


app = create_app()


def main() -> None:
    # The OAuth callback carries a one-use authorization code in its query.
    # Default access logs include request targets, so disable them to avoid
    # recording OAuth codes or state values. App logs must remain redacted.
    uvicorn.run("app.v8.server:app", host=V8_HOST, port=V8_PORT, reload=False, access_log=False)


if __name__ == "__main__":
    main()
