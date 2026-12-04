from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import secrets
import socket
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, Field
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from config import LLM_CONFIG, LLM_MODELS
from core.llm_client import LLMClient
from .auth import get_current_user
from .storage import SQLiteStore

router = APIRouter(prefix="/api/v1/model-settings", tags=["model-settings"])
PROVIDERS = {"openai", "deepseek", "qwen", "doubao", "custom"}
_SECRET_CACHE: Optional[str] = None


class ModelSettingsUpdate(BaseModel):
    enabled: bool = False
    provider: str = Field(default="custom", max_length=40)
    base_url: str = Field(default="", max_length=500)
    model_name: str = Field(default="", max_length=160)
    strong_model: str = Field(default="", max_length=160)
    fast_model: str = Field(default="", max_length=160)
    api_key: str = Field(default="", max_length=4096, repr=False)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=8192, ge=256, le=131072)


def _store(request: Request) -> SQLiteStore:
    store = getattr(request.app.state, "store", None)
    if store is None:
        store = SQLiteStore()
        request.app.state.store = store
    return store


def _encryption_secret() -> str:
    global _SECRET_CACHE
    if _SECRET_CACHE:
        return _SECRET_CACHE
    configured = os.getenv("MEDIX_MODEL_SETTINGS_SECRET", "").strip()
    if configured:
        _SECRET_CACHE = configured
        return configured
    path = Path(os.getenv("MEDIX_MODEL_SETTINGS_SECRET_PATH", "data/.secrets/model_settings_key"))
    try:
        if path.is_file() and path.read_text(encoding="utf-8").strip():
            _SECRET_CACHE = path.read_text(encoding="utf-8").strip()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _SECRET_CACHE = secrets.token_urlsafe(48)
            path.write_text(_SECRET_CACHE, encoding="utf-8")
            os.chmod(path, 0o600)
            logger.warning("MEDIX_MODEL_SETTINGS_SECRET 未设置，已生成本地模型密钥加密密钥")
    except OSError as exc:
        raise RuntimeError("无法读取或创建模型设置加密密钥，请设置 MEDIX_MODEL_SETTINGS_SECRET") from exc
    return _SECRET_CACHE


def _encrypt_key(value: str) -> str:
    nonce = secrets.token_bytes(12)
    encrypted = AESGCM(hashlib.sha256(_encryption_secret().encode("utf-8")).digest()).encrypt(nonce, value.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + encrypted).decode("ascii")


def _decrypt_key(value: str) -> str:
    raw = base64.urlsafe_b64decode(value.encode("ascii"))
    return AESGCM(hashlib.sha256(_encryption_secret().encode("utf-8")).digest()).decrypt(raw[:12], raw[12:], None).decode("utf-8")


def _validate_base_url(value: str) -> str:
    base_url = value.strip().rstrip("/")
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="模型接口地址格式不正确") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise HTTPException(status_code=422, detail="模型接口地址需为有效的 HTTP/HTTPS 地址")
    if os.getenv("MEDIX_ALLOW_PRIVATE_MODEL_ENDPOINTS", "").strip().lower() not in {"1", "true", "yes", "on"}:
        try:
            addresses = socket.getaddrinfo(parsed.hostname, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HTTPException(status_code=422, detail="无法解析模型接口地址") from exc
        if any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise HTTPException(status_code=422, detail="默认禁止连接内网或本地模型地址；如需使用请配置 MEDIX_ALLOW_PRIVATE_MODEL_ENDPOINTS=true")
    return base_url


def _validate_payload(payload: ModelSettingsUpdate, require_connection: bool = False) -> None:
    if payload.provider not in PROVIDERS:
        raise HTTPException(status_code=422, detail="不支持的模型提供商")
    if payload.enabled or require_connection:
        if not payload.model_name.strip():
            raise HTTPException(status_code=422, detail="请填写模型名称")
        payload.base_url = _validate_base_url(payload.base_url)
    elif payload.base_url.strip():
        payload.base_url = _validate_base_url(payload.base_url)
    payload.model_name = payload.model_name.strip()
    payload.strong_model = payload.strong_model.strip()
    payload.fast_model = payload.fast_model.strip()
    payload.api_key = payload.api_key.strip()


def _public_row(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if row is None:
        return {
            "enabled": False,
            "provider": "custom",
            "base_url": LLM_CONFIG["base_url"],
            "model_name": LLM_CONFIG["model_name"],
            "strong_model": LLM_MODELS["strong"],
            "fast_model": LLM_MODELS["fast"],
            "has_api_key": bool(LLM_CONFIG.get("api_key")),
            "key_source": "global" if LLM_CONFIG.get("api_key") else "none",
            "temperature": LLM_CONFIG["temperature"],
            "max_tokens": LLM_CONFIG["max_tokens"],
            "updated_at": None,
        }
    return {
        "enabled": bool(row["enabled"]),
        "provider": row["provider"],
        "base_url": row["base_url"],
        "model_name": row["model_name"],
        "strong_model": row["strong_model"],
        "fast_model": row["fast_model"],
        "has_api_key": bool(row["api_key_ciphertext"]),
        "key_source": "user" if row["api_key_ciphertext"] else ("global" if LLM_CONFIG.get("api_key") else "none"),
        "temperature": float(row["temperature"]),
        "max_tokens": int(row["max_tokens"]),
        "updated_at": row["updated_at"],
    }


class ModelSettingsService:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def public_settings(self, user_id: str) -> Dict[str, Any]:
        return _public_row(self.store.get_user_model_settings(user_id))

    def resolve(self, user_id: str) -> Dict[str, Any]:
        row = self.store.get_user_model_settings(user_id)
        if row is None or not row["enabled"]:
            return {**LLM_CONFIG, "models": dict(LLM_MODELS), "revision": "global"}
        model_name = row["model_name"] or LLM_CONFIG["model_name"]
        return {
            **LLM_CONFIG,
            "api_key": _decrypt_key(row["api_key_ciphertext"]) if row["api_key_ciphertext"] else LLM_CONFIG.get("api_key", ""),
            "base_url": row["base_url"] or LLM_CONFIG["base_url"],
            "model_name": model_name,
            "models": {
                "default": model_name,
                "strong": row["strong_model"] or model_name,
                "fast": row["fast_model"] or model_name,
            },
            "temperature": float(row["temperature"]),
            "max_tokens": int(row["max_tokens"]),
            "revision": row["updated_at"],
        }

    def save(self, user_id: str, payload: ModelSettingsUpdate) -> Dict[str, Any]:
        _validate_payload(payload)
        existing = self.store.get_user_model_settings(user_id)
        ciphertext = existing["api_key_ciphertext"] if existing else ""
        if payload.api_key:
            ciphertext = _encrypt_key(payload.api_key)
        if payload.enabled and not ciphertext and not LLM_CONFIG.get("api_key"):
            raise HTTPException(status_code=422, detail="启用自定义模型前请填写 API Key")
        row = self.store.upsert_user_model_settings(
            user_id,
            enabled=int(payload.enabled),
            provider=payload.provider,
            base_url=payload.base_url,
            model_name=payload.model_name,
            strong_model=payload.strong_model,
            fast_model=payload.fast_model,
            api_key_ciphertext=ciphertext,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
        )
        return _public_row(row)

    def preview_config(self, user_id: str, payload: ModelSettingsUpdate) -> Dict[str, Any]:
        _validate_payload(payload, require_connection=True)
        existing = self.store.get_user_model_settings(user_id)
        ciphertext = existing["api_key_ciphertext"] if existing else ""
        if payload.api_key:
            ciphertext = _encrypt_key(payload.api_key)
        if not ciphertext and not LLM_CONFIG.get("api_key"):
            raise HTTPException(status_code=422, detail="请先填写 API Key")
        return {
            **LLM_CONFIG,
            "api_key": _decrypt_key(ciphertext) if ciphertext else LLM_CONFIG.get("api_key", ""),
            "base_url": payload.base_url,
            "model_name": payload.model_name,
            "temperature": payload.temperature,
            "max_tokens": payload.max_tokens,
        }


@router.get("")
async def get_model_settings(request: Request, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return ModelSettingsService(_store(request)).public_settings(str(user["id"]))


@router.put("")
async def update_model_settings(
    payload: ModelSettingsUpdate,
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    settings = ModelSettingsService(_store(request)).save(str(user["id"]), payload)
    coordinators = getattr(request.app.state, "coordinators", {})
    coordinators.pop(str(user["id"]), None)
    return settings


@router.post("/test")
async def test_model_settings(
    payload: ModelSettingsUpdate,
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    config = ModelSettingsService(_store(request)).preview_config(str(user["id"]), payload)
    started = time.perf_counter()
    try:
        client = LLMClient(config=config, model_name=config["model_name"])
        await client.client.with_options(timeout=20).chat.completions.create(
            model=config["model_name"],
            messages=[{"role": "user", "content": "Reply with OK only."}],
            temperature=0,
            max_tokens=32,
        )
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        logger.warning("模型连接测试失败: status={}", status or "unknown")
        raise HTTPException(status_code=502, detail="模型连接失败，请检查接口地址、模型名称和 API Key") from exc
    return {"status": "ok", "model": config["model_name"], "latency_ms": int((time.perf_counter() - started) * 1000)}
