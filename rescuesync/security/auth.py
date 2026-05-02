"""
Authentication & authorisation — JWT multi-level access control.

Roles (least to most privileged):
  api_client  — read-only access + webhooks (external integrations)
  operator    — dispatch missions + read KPIs (control centre staff)
  city_admin  — full access + network config (city infrastructure team)

Token strategy:
  - Access token  : 15 min lifetime, signed HS256
  - Refresh token : 7 days, stored encrypted
  - Every protected endpoint declares minimum required role
"""

from __future__ import annotations

import enum
import os
import time
from dataclasses import dataclass, field
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext

# ── Config ────────────────────────────────────────────────────────

SECRET_KEY = os.environ.get("RESCUESYNC_SECRET_KEY", "dev-secret-change-in-production-32chars!")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_S  = 15 * 60       # 15 minutes
REFRESH_TOKEN_EXPIRE_S = 7 * 24 * 3600 # 7 days

pwd_ctx = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")


# ── Role hierarchy ────────────────────────────────────────────────

class Role(enum.Enum):
    API_CLIENT  = "api_client"   # level 1
    OPERATOR    = "operator"     # level 2
    CITY_ADMIN  = "city_admin"   # level 3

ROLE_LEVEL = {
    Role.API_CLIENT:  1,
    Role.OPERATOR:    2,
    Role.CITY_ADMIN:  3,
}


@dataclass
class User:
    user_id: str
    username: str
    hashed_password: str
    role: Role
    active: bool = True
    organisation: str = ""       # "SAMU-75", "Ville de Paris", etc.
    created_at: float = field(default_factory=time.time)


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = ACCESS_TOKEN_EXPIRE_S


# ── In-memory user store (replace with DB in production) ──────────

_USERS: dict[str, User] = {
    "admin": User(
        user_id="usr-001",
        username="admin",
        hashed_password=pwd_ctx.hash("rescuesync-admin"),
        role=Role.CITY_ADMIN,
        organisation="RescueSync",
    ),
    "operator1": User(
        user_id="usr-002",
        username="operator1",
        hashed_password=pwd_ctx.hash("operator-pass"),
        role=Role.OPERATOR,
        organisation="SAMU-75",
    ),
    "api-integration": User(
        user_id="usr-003",
        username="api-integration",
        hashed_password=pwd_ctx.hash("api-key-secret"),
        role=Role.API_CLIENT,
        organisation="external",
    ),
}


# ── Password utils ────────────────────────────────────────────────

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_ctx.verify(plain, hashed)

def hash_password(plain: str) -> str:
    return pwd_ctx.hash(plain)


# ── JWT creation ──────────────────────────────────────────────────

def _create_token(data: dict, expire_s: int) -> str:
    payload = {
        **data,
        "iat": time.time(),
        "exp": time.time() + expire_s,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def create_token_pair(user: User) -> TokenPair:
    base = {
        "sub": user.user_id,
        "username": user.username,
        "role": user.role.value,
        "org": user.organisation,
    }
    access  = _create_token({**base, "type": "access"},  ACCESS_TOKEN_EXPIRE_S)
    refresh = _create_token({**base, "type": "refresh"}, REFRESH_TOKEN_EXPIRE_S)
    return TokenPair(access_token=access, refresh_token=refresh)


# ── JWT verification ──────────────────────────────────────────────

class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 401):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def decode_token(token: str, expected_type: str = "access") -> dict:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError as e:
        raise AuthError(f"Invalid token: {e}")

    if payload.get("type") != expected_type:
        raise AuthError("Wrong token type")
    if payload.get("exp", 0) < time.time():
        raise AuthError("Token expired")
    return payload


def get_user_from_token(token: str) -> User:
    payload = decode_token(token, expected_type="access")
    user_id = payload.get("sub")
    user = next((u for u in _USERS.values() if u.user_id == user_id), None)
    if not user or not user.active:
        raise AuthError("User not found or inactive")
    return user


def refresh_access_token(refresh_token: str) -> TokenPair:
    payload = decode_token(refresh_token, expected_type="refresh")
    user_id = payload.get("sub")
    user = next((u for u in _USERS.values() if u.user_id == user_id), None)
    if not user or not user.active:
        raise AuthError("User not found or inactive")
    return create_token_pair(user)


# ── Login ─────────────────────────────────────────────────────────

def login(username: str, password: str) -> TokenPair:
    user = _USERS.get(username)
    if not user or not verify_password(password, user.hashed_password):
        raise AuthError("Invalid credentials", status_code=401)
    if not user.active:
        raise AuthError("Account disabled", status_code=403)
    return create_token_pair(user)


# ── Role checking ─────────────────────────────────────────────────

def require_role(user: User, minimum_role: Role):
    """Raise AuthError if user doesn't have at least minimum_role."""
    if ROLE_LEVEL[user.role] < ROLE_LEVEL[minimum_role]:
        raise AuthError(
            f"Insufficient privileges. Required: {minimum_role.value}, "
            f"current: {user.role.value}",
            status_code=403,
        )


# ── Rate limiting (simple in-memory, replace with Redis in prod) ──

_rate_limits: dict[str, list[float]] = {}
RATE_WINDOWS = {
    Role.API_CLIENT: (60, 30),   # 30 requests per minute
    Role.OPERATOR:   (60, 100),  # 100 per minute
    Role.CITY_ADMIN: (60, 500),  # 500 per minute
}

def check_rate_limit(user: User) -> bool:
    """Returns True if request is allowed, False if rate limited."""
    window_s, max_req = RATE_WINDOWS[user.role]
    now = time.time()
    key = user.user_id

    requests = _rate_limits.get(key, [])
    # Remove old entries outside the window
    requests = [t for t in requests if now - t < window_s]
    if len(requests) >= max_req:
        _rate_limits[key] = requests
        return False
    requests.append(now)
    _rate_limits[key] = requests
    return True
