"""
LLM客户端
支持调用 OpenAI 兼容的 API（如字节跳动豆包、OpenAI、Deepseek 等）
支持 function calling
"""
import asyncio
import json
import time
from typing import AsyncIterator, List, Dict, Any, Optional
from dataclasses import dataclass
from openai import AsyncOpenAI
from loguru import logger

from config import LLM_CONFIG
from .cassette import mode as cassette_mode, record_exchange, replay_exchange
from .tracing import record_llm_call


@dataclass
class ToolCall:
    """Function call 数据结构"""
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class LLMResponse:
    """LLM 响应数据结构（支持 function calling）"""
    content: Optional[str]
    tool_calls: List[ToolCall]
    finish_reason: str  # "stop", "tool_calls", "length", "content_filter"

    def has_tool_calls(self) -> bool:
        """是否包含 function calls"""
        return len(self.tool_calls) > 0


class LLMClient:
    """统一的LLM客户端，支持多种模型"""

    def __init__(
        self,
        model_type: str = "openai_compatible",
        model_name: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
    ):
        """
        初始化LLM客户端

        Args:
            model_type: 模型类型，默认 "openai_compatible"（支持 OpenAI 兼容的 API）
            model_name: 覆盖默认模型，用于 strong/fast 模型分层
            config: 可选的用户级配置覆盖，不修改全局配置
        """
        self.model_type = model_type

        if model_type == "openai_compatible":
            self.config = {**LLM_CONFIG, **(config or {})}
            self.client = AsyncOpenAI(
                api_key=self.config.get("api_key") or "not-configured",
                base_url=self.config["base_url"]
            )
            self.model_name = model_name or self.config["model_name"]
            self.temperature = self.config.get("temperature", 0.7)
            self.max_tokens = self.config.get("max_tokens", 8192)
        else:
            raise ValueError(f"Unknown model type: {model_type}")

    async def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> str:
        """
        异步聊天接口

        Args:
            messages: 消息列表，格式为 [{"role": "user", "content": "..."}]
            temperature: 温度参数（可选）
            max_tokens: 最大token数（可选）

        Returns:
            模型返回的文本
        """
        try:
            temperature = self.temperature if temperature is None else temperature
            max_tokens = self.max_tokens if max_tokens is None else max_tokens
            request = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens, "kwargs": dict(kwargs)}
            replaying = cassette_mode() == "replay"
            if replaying:
                cached = replay_exchange("chat", request)
                if cached is None:
                    raise RuntimeError("回放模式缺少对应的 LLM 响应，请先录制该请求")
                return str(cached)
            if not self.config.get("api_key"):
                raise RuntimeError("LLM API key is not configured")

            logger.debug(f"Calling LLM ({self.model_type}) with {len(messages)} messages")

            started = time.perf_counter()
            response = await self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_body=self._request_extra_body(kwargs),
                **kwargs
            )

            self._record_usage(response, started)
            content = response.choices[0].message.content
            logger.debug(f"LLM response length: {len(content or '')} chars")
            if cassette_mode() == "record":
                record_exchange("chat", request, content or "")
            return content or ""

        except Exception as e:
            logger.error("LLM call failed: {}", self._error_details(e))
            raise

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> AsyncIterator[str]:
        """Yield content deltas as the model generates them.

        ``stream_options.include_usage`` is requested once and retried without
        it, because some OpenAI-compatible gateways reject that field.
        """
        if not self.config.get("api_key") and cassette_mode() != "replay":
            raise RuntimeError("LLM API key is not configured")
        temperature = self.temperature if temperature is None else temperature
        max_tokens = self.max_tokens if max_tokens is None else max_tokens
        request = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens, "stream": True, "kwargs": dict(kwargs)}
        if cassette_mode() == "replay":
            cached = replay_exchange("stream", request)
            if cached is None:
                raise RuntimeError("回放模式缺少对应的流式响应，请先录制该请求")
            yield str(cached)
            return

        extra_body = self._request_extra_body(kwargs)
        params = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **kwargs,
        }
        if extra_body:
            params["extra_body"] = extra_body
        started = time.perf_counter()
        try:
            stream = await self.client.chat.completions.create(
                **params, stream_options={"include_usage": True}
            )
        except Exception as first_error:
            logger.warning(
                "Streaming call with usage reporting failed, retrying without it: {}",
                self._error_details(first_error),
            )
            stream = await self.client.chat.completions.create(**params)

        usage = None
        parts: List[str] = []
        async for chunk in stream:
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                usage = chunk_usage
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            text = getattr(delta, "content", None) if delta is not None else None
            if text:
                parts.append(text)
                yield text
        self._record_usage(usage, started)
        if cassette_mode() == "record":
            record_exchange("stream", request, "".join(parts))

    def _request_extra_body(self, kwargs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Merge provider-specific body fields, e.g. Qwen ``enable_thinking``."""
        extra = dict(kwargs.pop("extra_body", None) or {})
        thinking = self.config.get("enable_thinking")
        if thinking is not None and "enable_thinking" not in extra:
            extra["enable_thinking"] = bool(thinking)
        return extra or None

    def _record_usage(self, response: Any, started: float) -> None:
        usage = getattr(response, "usage", None)
        record_llm_call(
            self.model_name,
            int(getattr(usage, "prompt_tokens", 0) or 0) if usage is not None else 0,
            int(getattr(usage, "completion_tokens", 0) or 0) if usage is not None else 0,
            int((time.perf_counter() - started) * 1000),
        )

    async def chat_with_retry(
        self,
        messages: List[Dict[str, str]],
        max_retries: int = 3,
        **kwargs
    ) -> str:
        """
        带重试的聊天接口

        Args:
            messages: 消息列表
            max_retries: 最大重试次数

        Returns:
            模型返回的文本
        """
        for attempt in range(max_retries):
            try:
                return await self.chat(messages, **kwargs)
            except Exception as e:
                if attempt == max_retries - 1:
                    raise
                logger.warning(f"Retry {attempt + 1}/{max_retries} after error: {e}")
                await asyncio.sleep(2 ** attempt)  # 指数退避

    def create_message(self, role: str, content: str) -> Dict[str, str]:
        """
        创建消息对象

        Args:
            role: 角色，"user" 或 "assistant" 或 "system"
            content: 消息内容

        Returns:
            消息字典
        """
        return {"role": role, "content": content}

    async def chat_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> LLMResponse:
        """
        带工具支持的聊天接口

        Args:
            messages: 消息列表
            tools: 工具定义列表（OpenAI format）
            tool_choice: 工具选择策略 ("auto"/"required"/"none")
            temperature: 温度参数
            max_tokens: 最大token数

        Returns:
            LLMResponse 对象
        """
        try:
            temperature = self.temperature if temperature is None else temperature
            max_tokens = self.max_tokens if max_tokens is None else max_tokens

            logger.debug(f"Calling LLM with {len(tools) if tools else 0} tools")

            # 准备请求参数
            request_params = {
                "model": self.model_name,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                **kwargs
            }
            if tools:
                request_params["tools"] = tools
                if tool_choice != "auto":
                    request_params["tool_choice"] = tool_choice
            if cassette_mode() == "replay":
                cached = replay_exchange("tools", request_params)
                if cached is None:
                    raise RuntimeError("回放模式缺少对应的工具调用响应，请先录制该请求")
                tool_calls = [
                    ToolCall(id=str(item.get("id")), name=str(item.get("name")), arguments=dict(item.get("arguments") or {}))
                    for item in (cached.get("tool_calls") or [])
                ]
                return LLMResponse(content=cached.get("content"), tool_calls=tool_calls, finish_reason=str(cached.get("finish_reason") or "stop"))
            if not self.config.get("api_key"):
                raise RuntimeError("LLM API key is not configured")
            extra_body = self._request_extra_body(kwargs)
            if extra_body:
                request_params["extra_body"] = extra_body

            started = time.perf_counter()
            response = await self.client.chat.completions.create(**request_params)
            self._record_usage(response, started)

            # 解析响应
            message = response.choices[0].message
            finish_reason = response.choices[0].finish_reason

            # 提取工具调用
            tool_calls = []
            if hasattr(message, 'tool_calls') and message.tool_calls:
                for tc in message.tool_calls:
                    tool_calls.append(ToolCall(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=json.loads(tc.function.arguments)
                    ))
                logger.debug(f"LLM requested {len(tool_calls)} tool calls")

            if cassette_mode() == "record":
                record_exchange("tools", request_params, {
                    "content": message.content,
                    "finish_reason": finish_reason,
                    "tool_calls": [{"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in tool_calls],
                })
            return LLMResponse(
                content=message.content,
                tool_calls=tool_calls,
                finish_reason=finish_reason
            )

        except Exception as e:
            # Keep upstream status/body visible.  A bare ``Error code: 404``
            # makes model/base-url mistakes look like transient failures.
            details = self._error_details(e)
            logger.error("LLM call with tools failed: {}", details)
            if getattr(e, "status_code", None) in {400, 401, 403, 404, 422}:
                setattr(e, "medix_non_retryable", True)
            raise

    @staticmethod
    def _error_details(error: Exception) -> str:
        status = getattr(error, "status_code", None)
        body = getattr(error, "body", None)
        response = getattr(error, "response", None)
        if body is None and response is not None:
            try:
                body = response.text
            except Exception:
                body = None
        parts = [f"{error.__class__.__name__}: {error}"]
        if status is not None:
            parts.append(f"status={status}")
        if body:
            parts.append(f"body={str(body)[:1000]}")
        return " | ".join(parts)

    def create_tool_message(
        self,
        tool_call_id: str,
        tool_name: str,
        result: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        创建工具执行结果消息

        Args:
            tool_call_id: 工具调用ID
            tool_name: 工具名称
            result: 工具执行结果

        Returns:
            工具消息字典
        """
        return {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "content": json.dumps(result, ensure_ascii=False)
        }
