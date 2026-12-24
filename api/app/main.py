"""
SteerPlane API — Main Application

FastAPI entry point with CORS, routes, and database initialization.
"""

import math
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .db.database import init_db
from .db.url import mask_database_password
from .services.slashes import TrailingSlashMiddleware
from .routes.runs import router as runs_router
from .routes.telemetry import router as telemetry_router
from .routes.policies import router as policies_router
from .routes.gateway import build_upstream_client, router as gateway_router
from .routes.anthropic_gateway import router as anthropic_gateway_router
from .routes.api_keys import router as api_keys_router
from .routes.claude_code_hooks import router as claude_code_hooks_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: initialize the database on startup."""
    init_db()
    print(f"\n[STARTED] {settings.APP_NAME} v{settings.APP_VERSION}")
    print(f"   Database:  {mask_database_password(settings.DATABASE_URL)}")
    print("   Gateway:   http://localhost:8000/gateway/v1")
    print("   Docs:      http://localhost:8000/docs")
    print(f"   Dashboard: {settings.DASHBOARD_URL}   <- open this to view your runs")
    print("\n   This is your local instance with live data (demo mode is off).\n")
    if settings.ADMIN_TOKEN_SOURCE == "generated":
        print("   Admin auth: enabled with a generated token for this process only")
        print(f"   {settings.ADMIN_TOKEN_HEADER}: {settings.ADMIN_TOKEN}\n")
    else:
        print(f"   Admin auth: enabled via {settings.ADMIN_TOKEN_HEADER}\n")
    # One pooled client for every gateway call, so connections (and TLS sessions)
    # to the model provider are reused instead of rebuilt on each request.
    app.state.upstream_client = build_upstream_client()
    try:
        yield
    finally:
        await app.state.upstream_client.aclose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="The Safety Layer for the AGI Era: Runtime API",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    redirect_slashes=False,  # both spellings are served directly (services/slashes.py)
)


def _json_safe(value):
    """NaN and infinity as text: JSON has no way to write them."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def _bad_input(request: Request, exc: RequestValidationError):
    """FastAPI's own 422, which repeats the bad value and so crashed on a NaN."""
    return JSONResponse(
        status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))}
    )


# CORS — allow dashboard to connect
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Added last, so it runs first.
app.add_middleware(TrailingSlashMiddleware)

# Register routes
app.include_router(runs_router)
app.include_router(telemetry_router)
app.include_router(policies_router)
app.include_router(gateway_router)
app.include_router(anthropic_gateway_router)
app.include_router(api_keys_router)
app.include_router(claude_code_hooks_router)


@app.get("/health")
def health():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }
