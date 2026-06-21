"""
MCP服务器主类
"""

import asyncio
import os
from pathlib import Path
from mcp.server import Server
from mcp import stdio_server, types
from .connection_manager import ConnectionManager

class MonkeyMCPServer:
    """MCP Monkey服务器"""

    def __init__(self, config_path: str = None):
        if config_path is None:
            config_path = self._resolve_config_path()
        self.config_path = config_path
        self.manager = ConnectionManager(config_path)
        self.server = Server("hello_monkey_mcp")

    @staticmethod
    def _resolve_config_path() -> str:
        env_path = os.environ.get("MONKEY_CONFIG_PATH")
        if env_path:
            return env_path

        for base in [Path.cwd(), Path(os.environ.get("PWD", ""))]:
            candidate = base / "config" / "pc_connections.yaml"
            if candidate.exists():
                return str(candidate)

        user_path = Path.home() / ".config" / "hello_monkey" / "pc_connections.yaml"
        user_path.parent.mkdir(parents=True, exist_ok=True)
        return str(user_path)
        self.server = Server("hello_monkey_mcp")

    async def setup(self):
        """初始化服务器"""
        await self.manager.load_config()
        self.register_tools()
        print("Tools registered successfully")

    def register_tools(self):
        """注册所有MCP工具"""

        @self.server.list_tools()
        async def list_tools():
            return [
                types.Tool(
                    name="connect_monkey",
                    description="Connect to PC proxy and retrieve all registered connections (browsers and MCP clients)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "host_ip": {
                                "type": "string",
                                "description": "PC proxy IP address"
                            },
                            "port": {
                                "type": "integer",
                                "description": "PC proxy port (default: 8765)"
                            },
                            "role": {
                                "type": "string",
                                "description": "Connection role: 'browser' or 'mcp'"
                            },
                            "description": {
                                "type": "string",
                                "description": "Connection description"
                            }
                        },
                        "required": ["host_ip"]
                    }
                ),
                types.Tool(
                    name="inject_and_get",
                    description="Send text to a target connection. timeout>0: wait for response (sync). timeout=0: send and return immediately (async)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {
                                "type": "string",
                                "description": "Session ID returned by connect_monkey"
                            },
                            "conn_id": {
                                "type": "string",
                                "description": "Target connection ID from connections list"
                            },
                            "data": {
                                "type": "string",
                                "description": "Text to send"
                            },
                            "timeout": {
                                "type": "integer",
                                "description": "Timeout in seconds. 0=fire-and-forget (async), >0=wait for response (sync). Default: 120"
                            }
                        },
                        "required": ["session_id", "conn_id", "data"]
                    }
                ),
                types.Tool(
                    name="get_pending_message",
                    description="Get pending passive messages or async responses. Supports long polling when timeout>0",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {
                                "type": "string",
                                "description": "Session ID"
                            },
                            "timeout": {
                                "type": "number",
                                "description": "Wait timeout in seconds. 0=non-blocking, >0=long polling for new messages. Default: 0"
                            }
                        },
                        "required": ["session_id"]
                    }
                ),
                types.Tool(
                    name="send_response",
                    description="Reply to a passive message from another MCP client",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {
                                "type": "string",
                                "description": "Session ID"
                            },
                            "request_id": {
                                "type": "string",
                                "description": "Original request ID to reply to"
                            },
                            "data": {
                                "type": "string",
                                "description": "Response text"
                            }
                        },
                        "required": ["session_id", "request_id", "data"]
                    }
                ),
                types.Tool(
                    name="disconnect_monkey",
                    description="Disconnect from PC proxy",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of session IDs to disconnect"
                            }
                        },
                        "required": ["session_ids"]
                    }
                ),
                types.Tool(
                    name="list_sessions",
                    description="List all active sessions, or query PC proxy connections via session_id",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {
                                "type": "string",
                                "description": "Optional: session ID to query PC proxy for current connections"
                            }
                        }
                    }
                )
            ]

        @self.server.call_tool()
        async def call_tool(tool_name: str, arguments: dict):
            if tool_name == "connect_monkey":
                return await self.connect_monkey(**arguments)
            elif tool_name == "inject_and_get":
                return await self.inject_and_get(**arguments)
            elif tool_name == "get_pending_message":
                return await self.get_pending_message(**arguments)
            elif tool_name == "send_response":
                return await self.send_response(**arguments)
            elif tool_name == "disconnect_monkey":
                return await self.disconnect_monkey(**arguments)
            elif tool_name == "list_sessions":
                return await self.list_sessions(**arguments)
            else:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=f"Unknown tool: {tool_name}")]
                )

    async def connect_monkey(self, **kwargs) -> types.CallToolResult:
        """连接PC代理"""
        result = await self.manager.connect_monkey(
            pc_name=kwargs.get("pc_name"),
            host_ip=kwargs.get("host_ip"),
            port=kwargs.get("port"),
            role=kwargs.get("role", "mcp"),
            description=kwargs.get("description", "")
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(result))]
        )

    async def inject_and_get(self, **kwargs) -> types.CallToolResult:
        """注入文本并获取结果"""
        result = await self.manager.inject_and_get(
            session_id=kwargs["session_id"],
            conn_id=kwargs["conn_id"],
            data=kwargs["data"],
            timeout=kwargs.get("timeout", 120)
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(result))]
        )

    async def get_pending_message(self, **kwargs) -> types.CallToolResult:
        """获取待处理消息"""
        result = await self.manager.get_pending_message(
            session_id=kwargs["session_id"],
            timeout=kwargs.get("timeout", 0)
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(result))]
        )

    async def send_response(self, **kwargs) -> types.CallToolResult:
        """发送响应"""
        await self.manager.send_response(
            session_id=kwargs["session_id"],
            request_id=kwargs["request_id"],
            data=kwargs["data"]
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Response sent")]
        )

    async def disconnect_monkey(self, **kwargs) -> types.CallToolResult:
        """断开PC代理连接"""
        result = await self.manager.disconnect_monkey(kwargs["session_ids"])
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(result))]
        )

    async def list_sessions(self, **kwargs) -> types.CallToolResult:
        """获取所有会话，或通过 session_id 查询 PC proxy 连接"""
        session_id = kwargs.get("session_id")
        if session_id:
            connections = await self.manager.list_proxy_connections(session_id)
            if connections is None:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=str({"error": "session不存在或查询失败"}))]
                )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(connections))]
            )
        sessions = self.manager.get_all_sessions()
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(sessions))]
        )

    async def run(self):
        """运行服务器"""
        self._log_lifecycle("START")
        await self.setup()

        print("Starting MCP server...")

        # 使用stdio传输
        async with stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                self.server.create_initialization_options()
            )

    async def shutdown(self):
        """关闭服务器"""
        self._log_lifecycle("STOP")
        print("Shutting down MCP server...")

        session_ids = list(self.manager.pc_connections.keys())
        if session_ids:
            await self.manager.disconnect_monkey(session_ids)

        print("Server closed")

    @staticmethod
    def _log_lifecycle(event: str):
        try:
            import datetime
            log_path = Path.home() / ".config" / "hello_monkey" / "lifecycle.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, 'a') as f:
                f.write(f"{datetime.datetime.now().isoformat()} {event} pid={os.getpid()}\n")
        except Exception:
            pass


async def main():
    """主入口（异步）"""
    server = MonkeyMCPServer()

    try:
        await server.run()
    except KeyboardInterrupt:
        await server.shutdown()
    except Exception as e:
        print(f"Server error: {e}")
        await server.shutdown()


def run():
    """同步入口点，供uvx等工具使用"""
    asyncio.run(main())


if __name__ == "__main__":
    run()
