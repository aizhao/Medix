"""
MCP 工具网关

把外部 MCP 服务器（HTTP JSON-RPC）暴露的工具接入 Agent：
- McpServer: 单台服务器的会话与 JSON-RPC 调用（initialize / tools/list / tools/call）；
- McpGateway: 注册多台服务器，聚合工具列表、转成 OpenAI function calling
  格式并路由执行；
- 工具名以 "服务器名__工具名" 限定，避免跨服务器冲突。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from loguru import logger

MCP_PROTOCOL_VERSION = "2024-11-05"

# async transport(url, payload, headers) -> (response_dict, response_headers)
Transport = Callable[[str, Dict[str, Any], Dict[str, str]], Awaitable[Tuple[Dict[str, Any], Dict[str, str]]]]


class McpError(RuntimeError):
    """MCP JSON-RPC 错误"""


@dataclass
class McpTool:
    server_name: str
    name: str
    description: str
    input_schema: Dict[str, Any] = field(default_factory=dict)

    @property
    def qualified_name(self) -> str:
        return f"{self.server_name}__{self.name}"


class McpServer:
    """单台 MCP 服务器客户端（HTTP JSON-RPC）"""

    def __init__(self, name: str, url: str, transport: Optional[Transport] = None):
        self.name = name
        self.url = url
        self._transport = transport or self._http_transport
        self._session_id: Optional[str] = None
        self._next_id = 1

    async def _http_transport(
        self, url: str, payload: Dict[str, Any], headers: Dict[str, str]
    ) -> Tuple[Dict[str, Any], Dict[str, str]]:
        import httpx

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            return response.json(), dict(response.headers)

    async def _request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        self._next_id += 1
        if params is not None:
            payload["params"] = params
        headers = {"Content-Type": "application/json"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        data, response_headers = await self._transport(self.url, payload, headers)
        session = response_headers.get("mcp-session-id")
        if session:
            self._session_id = session
        if "error" in data:
            raise McpError(f"{self.name} {method} 失败: {data['error']}")
        return data.get("result", {})

    async def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        headers = {"Content-Type": "application/json"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        await self._transport(self.url, payload, headers)

    async def initialize(self) -> None:
        await self._request("initialize", {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "medix", "version": "0.1"},
        })
        await self._notify("notifications/initialized")

    async def list_tools(self) -> List[McpTool]:
        result = await self._request("tools/list", {})
        tools = []
        for item in result.get("tools", []):
            tools.append(McpTool(
                server_name=self.name,
                name=str(item.get("name", "")),
                description=str(item.get("description", "")),
                input_schema=item.get("inputSchema") or {},
            ))
        logger.debug(f"MCP 服务器 {self.name} 暴露 {len(tools)} 个工具")
        return tools

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        texts = [
            part.get("text", "")
            for part in result.get("content", [])
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return {
            "content": "\n".join(texts),
            "is_error": bool(result.get("isError", False)),
            "raw": result,
        }


class McpGateway:
    """聚合多台 MCP 服务器，向 Agent 暴露统一工具面"""

    def __init__(self):
        self.servers: Dict[str, McpServer] = {}
        self.tools: Dict[str, McpTool] = {}  # qualified_name -> tool

    def register_server(self, server: McpServer) -> None:
        self.servers[server.name] = server
        logger.debug(f"Registered MCP server: {server.name}")

    async def refresh_tools(self) -> None:
        """拉取所有服务器的工具列表（初始化会话并按需更新缓存）"""
        self.tools.clear()
        for server in self.servers.values():
            await server.initialize()
            for tool in await server.list_tools():
                self.tools[tool.qualified_name] = tool

    def to_openai_format(self) -> List[Dict[str, Any]]:
        """把缓存的 MCP 工具转成 OpenAI function calling 格式"""
        converted = []
        for tool in self.tools.values():
            properties = {}
            required = []
            for param_name, param in (tool.input_schema.get("properties") or {}).items():
                prop = {
                    "type": param.get("type", "string"),
                    "description": param.get("description", ""),
                }
                if "enum" in param:
                    prop["enum"] = param["enum"]
                properties[param_name] = prop
            for param_name in tool.input_schema.get("required", []):
                if param_name in properties:
                    required.append(param_name)
            converted.append({
                "type": "function",
                "function": {
                    "name": tool.qualified_name,
                    "description": tool.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                },
            })
        return converted

    async def dispatch(self, qualified_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """路由执行工具；返回 {"success": bool, "content"/"error": str}"""
        tool = self.tools.get(qualified_name)
        if tool is None:
            return {"success": False, "error": f"MCP 工具不存在: {qualified_name}"}
        server = self.servers.get(tool.server_name)
        try:
            result = await server.call_tool(tool.name, arguments)
        except McpError as exc:
            logger.error(str(exc))
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            logger.error(f"MCP 调用异常 {qualified_name}: {exc}")
            return {"success": False, "error": str(exc)}
        return {"success": not result["is_error"], "content": result["content"]}
