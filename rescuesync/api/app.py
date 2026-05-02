"""
FastAPI application factory — wires up routes, CORS, and startup/shutdown.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from rescuesync.api.routes import router
from rescuesync.api.security_routes import sec_router
from rescuesync.api.state import start_simulation
from rescuesync.security.audit import Journal, get_audit_trail
from rescuesync.security.degraded import get_monitor


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start simulation + security monitors on startup; clean up on shutdown."""
    import asyncio
    from rescuesync.api.state import get_state

    # Start simulation
    await start_simulation()

    # Wire degraded mode monitor to simulation components
    state = get_state()
    monitor = get_monitor()
    audit = get_audit_trail()
    if state.sim:
        monitor.register_components(
            state.sim.light_manager,
            state.sim.dispatch,
            audit,
        )

    # Start degraded mode background watcher
    asyncio.create_task(monitor.run())

    audit.log_system("API_STARTED", {"version": "0.1.0"})

    yield

    # Shutdown
    state.running = False
    audit.log_system("API_STOPPED")


def create_app() -> FastAPI:
    app = FastAPI(
        title="RescueSync API",
        description=(
            "AI-powered emergency vehicle corridor orchestration. "
            "Creates dynamic green corridors for ambulances by preempting traffic lights.\n\n"
            "**Default credentials (dev only):**\n"
            "- `admin` / `rescuesync-admin` → city_admin\n"
            "- `operator1` / `operator-pass` → operator\n"
            "- `api-integration` / `api-key-secret` → api_client"
        ),
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # tighten in production
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Audit middleware — log every request ──────────────────────
    @app.middleware("http")
    async def audit_middleware(request: Request, call_next):
        start = time.time()
        response: Response = await call_next(request)
        duration_ms = (time.time() - start) * 1000

        # Don't log health checks (too noisy)
        if request.url.path not in ("/health", "/docs", "/redoc", "/openapi.json"):
            audit = get_audit_trail()
            # Extract user from token if present (best-effort, no error if missing)
            actor = "anonymous"
            auth = request.headers.get("authorization", "")
            if auth.startswith("Bearer "):
                try:
                    from rescuesync.security.auth import get_user_from_token
                    user = get_user_from_token(auth[7:])
                    actor = user.user_id
                except Exception:
                    pass
            audit.log_api_access(
                user_id=actor,
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                ip=request.client.host if request.client else "",
            )

        return response

    # ── Heartbeat middleware — keeps degraded monitor alive ───────
    @app.middleware("http")
    async def heartbeat_middleware(request: Request, call_next):
        monitor = get_monitor()
        monitor.heartbeat()
        return await call_next(request)

    # ── Routers ───────────────────────────────────────────────────
    app.include_router(router)
    app.include_router(sec_router)

    @app.get("/health", tags=["System"])
    async def health():
        from rescuesync.api.state import get_state
        state = get_state()
        monitor = get_monitor()
        return {
            "status": "ok",
            "simulation_running": state.running,
            "sim_time_s": state.sim.sim_time if state.sim else 0,
            "system_mode": monitor.mode.value,
            "accepting_missions": monitor.is_accepting_missions(),
        }

    return app


app = create_app()
