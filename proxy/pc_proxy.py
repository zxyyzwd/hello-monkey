#!/usr/bin/env python3
"""
Monkey Proxy - PC端代理脚本
WebSocket消息路由器，支持：
- 连接注册（browser/mcp）
- 消息路由（按conn_id或role查找）
- 请求-响应匹配（通过id）
- 被动消息转发（MCP间通信）
"""

import asyncio
import websockets
import json
import argparse
import os
import uuid
import socket
import time
import random
from typing import Dict, Optional, Set
from dataclasses import dataclass, field


# ============================================================================
# 数据模型
# ============================================================================

@dataclass
class Config:
    """PC代理配置"""
    host: str = "0.0.0.0"
    port: int = 8765
    name: str = "default-pc"
    description: str = ""
    log_level: str = "INFO"

    @classmethod
    def from_dict(cls, data: dict) -> 'Config':
        """从字典创建配置"""
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Connection:
    """连接信息"""
    conn_id: str
    websocket: websockets.WebSocketServerProtocol
    role: str  # "browser" 或 "mcp"
    description: str
    metadata: dict = field(default_factory=dict)
    last_active: float = 0.0


# ============================================================================
# PC代理主类
# ============================================================================

class PCProxy:
    """PC代理 - WebSocket消息路由器"""

    def __init__(self, config: Config):
        self.config = config
        self.connections: Dict[str, Connection] = {}
        self.browser_connections: Set[str] = set()
        self.mcp_connections: Set[str] = set()
        # request_id -> (future, sender_connection)
        self.pending_requests: Dict[str, tuple] = {}
        self._cleanup_task: Optional[asyncio.Task] = None

    # --------------------------------------------------------------------------
    # 启动与连接处理
    # --------------------------------------------------------------------------

    async def start(self):
        """启动代理服务器"""
        print(f"Starting PC Proxy: {self.config.name}")
        print(f"Listening on: ws://{self.config.host}:{self.config.port}")

        self._cleanup_task = asyncio.create_task(self._cleanup_stale_connections())

        async with websockets.serve(
            self._handle_connection,
            self.config.host,
            self.config.port
        ):
            print("Server started. Waiting for connections...")
            print("Press Ctrl+C to stop")

            try:
                await asyncio.Future()  # 永久运行
            except KeyboardInterrupt:
                print("\nServer stopped")
            finally:
                if self._cleanup_task:
                    self._cleanup_task.cancel()

    async def _handle_connection(self, websocket: websockets.WebSocketServerProtocol):
        """处理新WebSocket连接"""
        conn = None
        try:
            msg = await asyncio.wait_for(websocket.recv(), timeout=30)
            data = json.loads(msg)

            if data.get("type") != "register":
                await websocket.close(1002, "Invalid registration message")
                return

            conn = self._create_connection(websocket, data)
            conn.last_active = time.time()

            self._register_connection(conn)
            await self._send_register_success(conn)
            await self._message_loop(conn)

        except asyncio.TimeoutError:
            await websocket.close(1002, "Registration timeout")
        except json.JSONDecodeError:
            await websocket.close(1002, "Invalid JSON")
        except websockets.exceptions.ConnectionClosed:
            pass
        except Exception as e:
            print(f"Connection error: {e}")
        finally:
            if conn:
                self._unregister_connection(conn)

    async def _message_loop(self, conn: Connection):
        """消息处理循环 - 使用asyncio.wait实现并发"""
        websocket = conn.websocket
        while True:
            try:
                # 等待新消息
                msg = await websocket.recv()
                conn.last_active = time.time()
                data = json.loads(msg)
                # 处理消息（不阻塞循环）
                asyncio.create_task(self._handle_message(conn, data))
            except websockets.exceptions.ConnectionClosed:
                break
            except Exception as e:
                print(f"Message loop error: {e}")
                break

    # --------------------------------------------------------------------------
    # 连接管理
    # --------------------------------------------------------------------------

    def _create_connection(self, websocket: websockets.WebSocketServerProtocol, data: dict) -> Connection:
        """创建连接对象"""
        role = data.get("role", "unknown")
        conn_id = self._gen_conn_id(role)
        return Connection(
            conn_id=conn_id,
            websocket=websocket,
            role=role,
            description=data.get("description", ""),
            metadata=data.get("metadata", {})
        )

    def _gen_conn_id(self, role: str) -> str:
        """生成格式为 role_xxxx 的唯一ID（xxxx=4位随机数）"""
        for _ in range(100):
            cid = f"{role}_{random.randint(0, 9999):04d}"
            if cid not in self.connections:
                return cid
        return f"{role}_{uuid.uuid4().hex[:8]}"

    def _register_connection(self, conn: Connection):
        """注册连接"""
        self.connections[conn.conn_id] = conn
        if conn.role == "browser":
            self.browser_connections.add(conn.conn_id)
        elif conn.role == "mcp":
            self.mcp_connections.add(conn.conn_id)
        print(f"New connection: {conn.conn_id[:8]}... (role={conn.role}, desc={conn.description})")

    def _unregister_connection(self, conn: Connection):
        """注销连接"""
        self.connections.pop(conn.conn_id, None)
        self.browser_connections.discard(conn.conn_id)
        self.mcp_connections.discard(conn.conn_id)

        to_remove = []
        for request_id, (future, sender) in list(self.pending_requests.items()):
            if sender.conn_id == conn.conn_id:
                if not future.done():
                    future.set_exception(ConnectionError("Connection closed"))
                to_remove.append(request_id)
        for request_id in to_remove:
            self.pending_requests.pop(request_id, None)

        print(f"Connection closed: {conn.conn_id[:8]}...")

    async def _cleanup_stale_connections(self):
        """后台任务：定时清理超时连接"""
        timeout_seconds = 120
        check_interval = 15
        while True:
            try:
                await asyncio.sleep(check_interval)
                now = time.time()
                stale = [
                    conn for conn in self.connections.values()
                    if now - conn.last_active > timeout_seconds
                ]
                for conn in stale:
                    age = int(now - conn.last_active)
                    print(f"[Cleanup] Removing stale connection: {conn.conn_id[:8]}... (role={conn.role}, idle={age}s)")
                    try:
                        await conn.websocket.close()
                    except Exception:
                        pass
                    self._unregister_connection(conn)
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[Cleanup] Error: {e}")

    async def _send_register_success(self, conn: Connection):
        """发送注册成功响应"""
        await conn.websocket.send(json.dumps({
            "type": "register_success",
            "conn_id": conn.conn_id,
            "pc_name": self.config.name,
            "connections": self._get_all_connections()
        }))

    def _get_all_connections(self) -> list:
        """获取所有连接信息"""
        return [
            {
                "conn_id": c.conn_id,
                "role": c.role,
                "description": c.description,
                "metadata": c.metadata
            }
            for c in self.connections.values()
        ]

    # --------------------------------------------------------------------------
    # 消息处理与路由
    # --------------------------------------------------------------------------

    async def _handle_message(self, sender: Connection, data: dict):
        """分发消息到对应处理器"""
        msg_type = data.get("type")
        print(f"[PCProxy] Message received: type={msg_type}, from={sender.conn_id[:8]}")

        if msg_type == "req":
            await self._handle_request(sender, data)
        elif msg_type == "res":
            print(f"[PCProxy]Dispatching to _handle_response")
            self._handle_response(data)
        elif msg_type == "message":
            await self._handle_passive_message(sender, data)
        elif msg_type == "ping":
            print(f"[PCProxy] ping from {sender.conn_id[:8]}... (role={sender.role})")
            await sender.websocket.send(json.dumps({"type": "pong"}))
        elif msg_type == "list":
            await sender.websocket.send(json.dumps({
                "type": "res",
                "id": data.get("id", ""),
                "connections": self._get_all_connections()
            }))
        else:
            print(f"Unknown message type: {msg_type}")

    async def _handle_request(self, sender: Connection, data: dict):
        """处理请求消息"""
        request_id = data.get("id") or data.get("request_id")
        target = data.get("target", "")

        # 创建Future等待响应，保存发送者
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        self.pending_requests[request_id] = (future, sender)

        # 转发请求
        forwarded = await self._forward_message(target, data, exclude=sender.conn_id)

        if not forwarded:
            await sender.websocket.send(json.dumps({
                "type": "error",
                "request_id": request_id,
                "error": f"Target not found: {target}"
            }))
            self.pending_requests.pop(request_id, None)
            return

        # 等待响应
        try:
            response = await asyncio.wait_for(future, timeout=60)
            await sender.websocket.send(json.dumps(response))
        except asyncio.TimeoutError:
            await sender.websocket.send(json.dumps({
                "type": "error",
                "request_id": request_id,
                "error": "Request timeout"
            }))
        finally:
            self.pending_requests.pop(request_id, None)

    def _handle_response(self, data: dict):
        """处理响应消息 - 仅设置Future结果，由_handle_request负责转发"""
        request_id = data.get("id") or data.get("request_id")
        print(f"[PCProxy] Response received: request_id={request_id}, pending={list(self.pending_requests.keys())}")
        if request_id in self.pending_requests:
            future, sender = self.pending_requests[request_id]
            print(f"[PCProxy] Found pending request, sender={sender.conn_id[:8]}...")
            # 仅设置Future结果，让_handle_request负责转发（避免双写）
            if not future.done():
                future.set_result(data)
            # 注意：不在此处转发，也不pop（由_handle_request的finally统一处理）
        else:
            print(f"[PCProxy] No pending request found for {request_id}")

    async def _handle_passive_message(self, sender: Connection, data: dict):
        """处理主动消息（MCP间通信）"""
        target = data.get("target", "")
        await self._forward_message(target, data, exclude=sender.conn_id)

    async def _forward_message(self, target: str, message: dict, exclude: str = None) -> bool:
        """转发消息到目标连接"""
        target_conn = self._find_target(target)

        if target_conn and target_conn.conn_id != exclude:
            try:
                await target_conn.websocket.send(json.dumps(message))
                return True
            except Exception:
                self._unregister_connection(target_conn)
                return False

        return False

    def _find_target(self, target: str) -> Optional[Connection]:
        """查找目标连接"""
        # 按conn_id查找
        if target in self.connections:
            return self.connections[target]

        # 按role查找（取第一个）
        if target == "browser" and self.browser_connections:
            return self.connections[next(iter(self.browser_connections))]
        elif target == "mcp" and self.mcp_connections:
            return self.connections[next(iter(self.mcp_connections))]

        return None

    # --------------------------------------------------------------------------
    # 工具方法
    # --------------------------------------------------------------------------

    def get_local_ip(self) -> str:
        """获取本机IP"""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        except Exception:
            ip = "127.0.0.1"
        finally:
            s.close()
        return ip


# ============================================================================
# 配置加载与入口
# ============================================================================

def load_config() -> Config:
    """加载配置"""
    parser = argparse.ArgumentParser(description='Monkey PC Proxy')
    parser.add_argument('--config', '-c', default='config/pc_proxy.yaml', help='Config file path')
    parser.add_argument('--host', '-H', help='Listen address')
    parser.add_argument('--port', '-p', type=int, help='Listen port')
    parser.add_argument('--name', '-n', help='PC name')

    args = parser.parse_args()
    config = Config()

    # 从文件加载配置
    if os.path.exists(args.config):
        import yaml
        with open(args.config, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
            if data:
                config = Config.from_dict(data)

    # 命令行参数覆盖
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    if args.name:
        config.name = args.name

    return config


def main():
    """入口函数"""
    config = load_config()
    proxy = PCProxy(config)
    asyncio.run(proxy.start())


if __name__ == "__main__":
    main()
