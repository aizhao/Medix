"""Username/password authentication with PBKDF2 hashing and HS256 tokens."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, Field

from .storage import SQLiteStore

PBKDF2_ITERATIONS = 310_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

MAX_LOGIN_FAILURES = 5
LOGIN_FAILURE_WINDOW = 300  # seconds

_SECRET_LOCK = threading.Lock()
_SECRET_CACHE: Optional[str] = None
_FAILURE_LOCK = threading.Lock()
_LOGIN_FAILURES: Dict[str, List[float]] = {}

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class PasswordChangeRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


class AdminPasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


def _store(request: Request) -> SQLiteStore:
    store = getattr(request.app.state, "store", None)
    if store is None:
        store = SQLiteStore()
        request.app.state.store = store
    return store


def _ttl_hours() -> float:
    try:
        value = float(os.getenv("MEDIX_JWT_TTL_HOURS", "168"))
    except ValueError:
        value = 168.0
    return min(max(value, 1.0), 24.0 * 30.0)


def _jwt_secret() -> str:
    global _SECRET_CACHE
    if _SECRET_CACHE:
        return _SECRET_CACHE
    with _SECRET_LOCK:
        if _SECRET_CACHE:
            return _SECRET_CACHE
        configured = os.getenv("MEDIX_JWT_SECRET", "").strip()
        if configured:
            _SECRET_CACHE = configured
            return configured
        path = Path(os.getenv("MEDIX_JWT_SECRET_PATH", "data/.secrets/jwt_secret"))
        try:
            if path.is_file() and path.read_text(encoding="utf-8").strip():
                _SECRET_CACHE = path.read_text(encoding="utf-8").strip()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                _SECRET_CACHE = secrets.token_urlsafe(48)
                path.write_text(_SECRET_CACHE, encoding="utf-8")
                os.chmod(path, 0o600)
                logger.warning("MEDIX_JWT_SECRET 未设置，已生成本地密钥；生产环境请显式配置")
        except OSError as exc:
            # An ephemeral fallback would silently invalidate tokens on restart.
            raise RuntimeError("无法读取或创建 JWT 密钥，请设置 MEDIX_JWT_SECRET") from exc
        return _SECRET_CACHE


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def create_access_token(*, user_id: str, username: str, role: str, ttl_hours: Optional[float] = None) -> str:
    now = int(time.time())
    ttl = _ttl_hours() if ttl_hours is None else float(ttl_hours)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "username": str(username),
        "role": str(role),
        "iat": now,
        "exp": now + int(ttl * 3600),
    }
    signing = ".".join(
        [
            _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8")),
            _b64url_encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
        ]
    )
    signature = hmac.new(_jwt_secret().encode("utf-8"), signing.encode("ascii"), hashlib.sha256).digest()
    return f"{signing}.{_b64url_encode(signature)}"


def decode_access_token(token: str) -> Dict[str, Any]:
    parts = str(token or "").split(".")
    if len(parts) != 3:
        raise ValueError("malformed token")
    header = json.loads(_b64url_decode(parts[0]))
    if header.get("alg") != "HS256" or header.get("typ") not in (None, "JWT"):
        raise ValueError("unsupported token")
    expected = hmac.new(_jwt_secret().encode("utf-8"), f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, _b64url_decode(parts[2])):
        raise ValueError("bad signature")
    payload = json.loads(_b64url_decode(parts[1]))
    expires_at = payload.get("exp")
    if not isinstance(expires_at, (int, float)) or float(expires_at) < time.time():
        raise ValueError("expired token")
    if not str(payload.get("sub") or "").strip():
        raise ValueError("missing subject")
    return payload


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, digest = str(stored).split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _b64url_decode(salt), int(iterations)
        )
        return hmac.compare_digest(candidate, _b64url_decode(digest))
    except (ValueError, TypeError):
        return False


# Unknown usernames still pay one PBKDF2 round so login timing does not reveal
# whether an account exists.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(24))


def _public_user(user: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": user.get("id"),
        "username": user.get("username"),
        "role": user.get("role", "user"),
        "created_at": user.get("created_at"),
    }


def _token_response(user: Dict[str, Any]) -> Dict[str, Any]:
    ttl = _ttl_hours()
    return {
        "token": create_access_token(
            user_id=str(user["id"]), username=str(user["username"]), role=str(user.get("role") or "user"), ttl_hours=ttl
        ),
        "token_type": "bearer",
        "expires_in": int(ttl * 3600),
        "user": _public_user(user),
    }


def _throttle_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.strip().lower()}"


def _assert_not_locked(key: str) -> None:
    now = time.time()
    with _FAILURE_LOCK:
        if len(_LOGIN_FAILURES) > 4096:
            for stale_key in [k for k, values in _LOGIN_FAILURES.items() if not values or now - values[-1] > LOGIN_FAILURE_WINDOW]:
                _LOGIN_FAILURES.pop(stale_key, None)
        attempts = [item for item in _LOGIN_FAILURES.get(key, []) if now - item < LOGIN_FAILURE_WINDOW]
        _LOGIN_FAILURES[key] = attempts
    if len(attempts) >= MAX_LOGIN_FAILURES:
        retry_after = max(1, int(LOGIN_FAILURE_WINDOW - (now - attempts[0])) + 1)
        raise HTTPException(
            status_code=429,
            detail=f"尝试次数过多，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )


def _record_failure(key: str) -> None:
    with _FAILURE_LOCK:
        _LOGIN_FAILURES.setdefault(key, []).append(time.time())


def _clear_failures(key: str) -> None:
    with _FAILURE_LOCK:
        _LOGIN_FAILURES.pop(key, None)


async def get_current_user(
    request: Request, authorization: Optional[str] = Header(default=None)
) -> Dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=401, detail="缺少访问令牌", headers={"WWW-Authenticate": "Bearer"}
        )
    try:
        payload = decode_access_token(authorization[7:].strip())
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(
            status_code=401, detail="访问令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    user = _store(request).get_user_by_id(str(payload["sub"]))
    if not user or user.get("disabled"):
        raise HTTPException(
            status_code=401, detail="账号不存在或已停用", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


def require_admin(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def auth_required() -> bool:
    """Data endpoints require a login once MEDIX_REQUIRE_AUTH is enabled."""
    return str(os.getenv("MEDIX_REQUIRE_AUTH", "")).strip().lower() in {"1", "true", "yes", "on"}


def resolve_owner(request: Request, fallback: str = "anonymous") -> str:
    """Return the authenticated user id, or the legacy anonymous scope.

    During the incremental auth rollout the frontend may still run without a
    token; MEDIX_REQUIRE_AUTH=true turns that fallback into a hard 401.
    """
    authorization = str(request.headers.get("authorization") or "")
    if authorization.lower().startswith("bearer "):
        try:
            payload = decode_access_token(authorization[7:].strip())
        except (ValueError, json.JSONDecodeError):
            raise HTTPException(
                status_code=401, detail="访问令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"}
            ) from None
        user = _store(request).get_user_by_id(str(payload["sub"]))
        if not user or user.get("disabled"):
            raise HTTPException(
                status_code=401, detail="账号不存在或已停用", headers={"WWW-Authenticate": "Bearer"}
            )
        return str(user["id"])
    if auth_required():
        raise HTTPException(
            status_code=401, detail="请先登录", headers={"WWW-Authenticate": "Bearer"}
        )
    return str(fallback or "anonymous")


@router.post("/register")
async def register(payload: RegisterRequest, request: Request) -> Dict[str, Any]:
    username = payload.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(status_code=422, detail="用户名需为 3-32 位字母、数字、下划线、点或连字符")
    try:
        user = _store(request).create_user(username, hash_password(payload.password))
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="用户名已被占用") from None
        raise
    return _token_response(user)


@router.post("/login")
async def login(payload: LoginRequest, request: Request) -> Dict[str, Any]:
    key = _throttle_key(request, payload.username)
    _assert_not_locked(key)
    user = _store(request).get_user_by_username(payload.username.strip())
    stored_hash = str(user.get("password_hash") or "") if user else _DUMMY_PASSWORD_HASH
    password_ok = verify_password(payload.password, stored_hash)
    if not user or not password_ok:
        _record_failure(key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if user.get("disabled"):
        raise HTTPException(status_code=403, detail="账号已停用")
    _clear_failures(key)
    return _token_response(user)


@router.get("/me")
async def me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return _public_user(user)


@router.post("/password")
async def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, str]:
    current = _store(request).get_user_by_username(str(user["username"]))
    if not current or not verify_password(payload.old_password, str(current.get("password_hash") or "")):
        raise HTTPException(status_code=401, detail="原密码错误")
    _store(request).update_user_password(str(user["id"]), hash_password(payload.new_password))
    return {"status": "ok"}


@router.get("/users")
async def list_users(
    request: Request, _admin: Dict[str, Any] = Depends(require_admin)
) -> Dict[str, Any]:
    return {"users": _store(request).list_users()}


@router.post("/users/{user_id}/password")
async def admin_reset_password(
    user_id: str,
    payload: AdminPasswordResetRequest,
    request: Request,
    _admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, str]:
    if not _store(request).update_user_password(user_id, hash_password(payload.new_password)):
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"status": "ok"}
