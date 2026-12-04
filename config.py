"""Runtime configuration loaded from environment variables.

Secrets must never be committed to the repository. Copy ``.env.example`` to
``.env`` (which is ignored by git) or export the variables in the shell.
"""
import os

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


def _optional_bool(name: str):
    """None when unset, so the provider's own default is left untouched."""
    value = os.getenv(name, "").strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    return None


_BASE_MODEL = os.getenv("MEDIX_LLM_MODEL", "gpt-4o-mini")

LLM_CONFIG = {
    "api_key": os.getenv("MEDIX_LLM_API_KEY", ""),
    "model_name": _BASE_MODEL,
    "base_url": os.getenv("MEDIX_LLM_BASE_URL", "https://api.openai.com/v1"),
    "temperature": float(os.getenv("MEDIX_LLM_TEMPERATURE", "0.7")),
    "max_tokens": int(os.getenv("MEDIX_LLM_MAX_TOKENS", "8192")),
    # Reasoning models (Qwen3 etc.) spend most latency/tokens thinking;
    # MEDIX_LLM_ENABLE_THINKING=false switches them to direct answers.
    "enable_thinking": _optional_bool("MEDIX_LLM_ENABLE_THINKING"),
}

# Model tiers: strong for planning/synthesis, fast for retrieval subagents.
# Unset tiers fall back to MEDIX_LLM_MODEL.
LLM_MODELS = {
    "default": _BASE_MODEL,
    "strong": os.getenv("MEDIX_LLM_MODEL_STRONG", "").strip() or _BASE_MODEL,
    "fast": os.getenv("MEDIX_LLM_MODEL_FAST", "").strip() or _BASE_MODEL,
}

MEM0_CONFIG = {"api_key": os.getenv("MEM0_API_KEY", "")}

# Agent Loop 默认运行预算；构造函数显式传参时优先于环境变量。
AGENT_LOOP_CONFIG = {
    "max_tool_calls": int(os.getenv("MEDIX_AGENT_MAX_TOOL_CALLS", "2")),
}

# 工具约束执行模式：block=拦截并拒绝执行；warn=仅记录警告（调试用）。
CONSTRAINT_CONFIG = {
    "mode": os.getenv("MEDIX_CONSTRAINT_MODE", "block"),
}

