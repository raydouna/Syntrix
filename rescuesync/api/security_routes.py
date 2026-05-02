"""
Security & compliance API endpoints.

  POST /api/auth/login            — get token pair
  POST /api/auth/refresh          — exchange refresh token
  GET  /api/system/status         — health + degraded mode status (operator+)
  POST /api/system/recover        — manual recovery from degraded (city_admin)
  GET  /api/audit/{journal}       — export audit journal (city_admin)
  GET  /api/audit/verify          — verify chain integrity (city_admin)
  GET  /api/gdpr/status           — GDPR compliance report (city_admin)
  GET  /api/gdpr/export/{id}      — right of access report (operator+)
  DELETE /api/gdpr/purge/{id}     — right to erasure (city_admin)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from typing import Optional

from rescuesync.security.auth import (
    AuthError, Role, TokenPair, User,
    check_rate_limit, create_token_pair, get_user_from_token,
    login, refresh_access_token, require_role,
)
from rescuesync.security.audit import Journal, get_audit_trail
from rescuesync.security.degraded import get_monitor
from rescuesync.security.gdpr import GDPRManager
from rescuesync.api.state import get_state

sec_router = APIRouter()


# ── Auth dependency ───────────────────────────────────────────────

def _get_token(authorization: str = Header(default="")) -> str:
    if authorization.startswith("Bearer "):
        return authorization[7:]
    raise HTTPException(401, "Missing or malformed Authorization header")

def _current_user(authorization: str = Header(default="")) -> User:
    token = _get_token(authorization)
    try:
        user = get_user_from_token(token)
    except AuthError as e:
        raise HTTPException(e.status_code, e.message)

    if not check_rate_limit(user):
        raise HTTPException(429, f"Rate limit exceeded for role {user.role.value}")

    # Log every authenticated API call
    audit = get_audit_trail()
    audit.log_api_access(
        user_id=user.user_id,
        method="(secured)",
        path="(secured)",
        status_code=200,
    )
    return user

def require(min_role: Role):
    def dep(user: User = Depends(_current_user)) -> User:
        try:
            require_role(user, min_role)
        except AuthError as e:
            raise HTTPException(e.status_code, e.message)
        return user
    return dep


# ── Auth endpoints ────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    role: str
    username: str

@sec_router.post("/api/auth/login", response_model=TokenResponse, tags=["Auth"])
async def auth_login(req: LoginRequest, request: Request):
    """
    Authenticate and receive a JWT token pair.

    **Roles**:
    - `city_admin` — full access (default: admin / rescuesync-admin)
    - `operator`   — dispatch + KPIs (default: operator1 / operator-pass)
    - `api_client` — read-only (default: api-integration / api-key-secret)
    """
    audit = get_audit_trail()
    try:
        pair = login(req.username, req.password)
        user = get_user_from_token(pair.access_token)
        audit.log_api_access(
            user_id=user.user_id,
            method="POST",
            path="/api/auth/login",
            status_code=200,
            ip=request.client.host if request.client else "",
        )
        return TokenResponse(
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            token_type="bearer",
            expires_in=pair.expires_in,
            role=user.role.value,
            username=user.username,
        )
    except AuthError as e:
        audit.record(
            Journal.API_ACCESS,
            actor="anonymous",
            action="LOGIN_FAILED",
            resource="/api/auth/login",
            details={"username": req.username, "ip": request.client.host if request.client else ""},
        )
        raise HTTPException(e.status_code, e.message)


class RefreshRequest(BaseModel):
    refresh_token: str

@sec_router.post("/api/auth/refresh", response_model=TokenResponse, tags=["Auth"])
async def auth_refresh(req: RefreshRequest):
    """Exchange a valid refresh token for a new token pair."""
    try:
        pair = refresh_access_token(req.refresh_token)
        user = get_user_from_token(pair.access_token)
        return TokenResponse(
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            token_type="bearer",
            expires_in=pair.expires_in,
            role=user.role.value,
            username=user.username,
        )
    except AuthError as e:
        raise HTTPException(e.status_code, e.message)


# ── System status ─────────────────────────────────────────────────

@sec_router.get("/api/system/status", tags=["System"])
async def system_status(user: User = Depends(require(Role.OPERATOR))):
    """Full system health: simulation state + degraded mode + security."""
    state = get_state()
    monitor = get_monitor()
    audit = get_audit_trail()

    return {
        "simulation": {
            "running": state.running,
            "sim_time_s": state.sim.sim_time if state.sim else 0,
            "tick_count": state.tick_count,
            "ws_clients": len(state.ws_clients),
        },
        "degraded_mode": monitor.get_status(),
        "audit_trail": audit.summary(),
        "auth": {
            "current_user": user.username,
            "role": user.role.value,
            "organisation": user.organisation,
        },
    }


@sec_router.post("/api/system/recover", tags=["System"])
async def system_recover(user: User = Depends(require(Role.CITY_ADMIN))):
    """Manually trigger recovery from degraded mode. City admin only."""
    monitor = get_monitor()
    audit = get_audit_trail()

    monitor.confirm_recovery()
    audit.log_system("MANUAL_RECOVERY", {"operator": user.username})

    return {"status": "recovery_initiated", "mode": monitor.mode.value}


@sec_router.post("/api/system/degrade", tags=["System"])
async def system_degrade(user: User = Depends(require(Role.CITY_ADMIN))):
    """Force degraded mode (for testing or emergency). City admin only."""
    monitor = get_monitor()
    monitor.trigger_degraded(f"manual_by_{user.username}")
    return {"status": "degraded_mode_activated", "mode": monitor.mode.value}


# ── Audit endpoints ───────────────────────────────────────────────

JOURNAL_MAP = {
    "ai_decision": Journal.AI_DECISION,
    "api_access":  Journal.API_ACCESS,
    "system":      Journal.SYSTEM,
}

@sec_router.get("/api/audit/verify", tags=["Audit"])
async def audit_verify(user: User = Depends(require(Role.CITY_ADMIN))):
    """Verify integrity of all audit chain hashes. City admin only."""
    audit = get_audit_trail()
    results = audit.verify_all()
    all_valid = all(v for k, v in results.items() if not k.endswith("_broken_at"))
    return {
        "chain_integrity": "valid" if all_valid else "COMPROMISED",
        "journals": results,
    }


@sec_router.get("/api/audit/{journal_name}", tags=["Audit"])
async def audit_export(
    journal_name: str,
    limit: int = 50,
    user: User = Depends(require(Role.CITY_ADMIN)),
):
    """Export recent entries from an audit journal. City admin only."""
    journal = JOURNAL_MAP.get(journal_name)
    if not journal:
        raise HTTPException(404, f"Unknown journal '{journal_name}'. Use: {list(JOURNAL_MAP)}")

    audit = get_audit_trail()
    entries = audit.get_entries(journal, limit=limit)
    return {
        "journal": journal_name,
        "count": len(entries),
        "entries": [e.to_dict() for e in entries],
    }


# ── GDPR endpoints ────────────────────────────────────────────────

def _get_gdpr_manager() -> GDPRManager:
    state = get_state()
    dispatch = state.sim.dispatch if state.sim else None
    audit = get_audit_trail()
    return GDPRManager(dispatch_manager=dispatch, audit_trail=audit)


@sec_router.get("/api/gdpr/status", tags=["GDPR"])
async def gdpr_status(user: User = Depends(require(Role.CITY_ADMIN))):
    """GDPR compliance overview: TTLs, pending anonymisations, purges."""
    manager = _get_gdpr_manager()
    return manager.get_compliance_status()


@sec_router.get("/api/gdpr/export/{mission_id}", tags=["GDPR"])
async def gdpr_export(
    mission_id: str,
    user: User = Depends(require(Role.OPERATOR)),
):
    """
    Right of access — return all personal data held for a mission.
    Positions > 24h old are returned anonymised (GDPR Article 17).
    """
    manager = _get_gdpr_manager()
    report = manager.generate_access_report(mission_id)
    if not report:
        raise HTTPException(404, f"Mission {mission_id} not found")
    from dataclasses import asdict
    return asdict(report)


@sec_router.delete("/api/gdpr/purge/{mission_id}", tags=["GDPR"])
async def gdpr_purge(
    mission_id: str,
    user: User = Depends(require(Role.CITY_ADMIN)),
):
    """
    Right to erasure — anonymise all personal data for a mission.
    Operational metrics (time saved, preemptions) are retained anonymised.
    City admin only.
    """
    manager = _get_gdpr_manager()
    purged = manager.purge_mission(mission_id)
    if not purged:
        raise HTTPException(404, f"Mission {mission_id} not found or already purged")
    return {"status": "purged", "mission_id": mission_id}
