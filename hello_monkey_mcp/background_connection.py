"""
后台持久连接管理器
保持与PC代理的长期连接，避免频繁断开重连
"""

import asyncio
import json
import uuid
import websockets
from typing import Optional, Dict, List, Callable
from dataclasses import dataclass


@dataclass
class ConnectionInfo:
    """连接信息"""
    session_id: str
    conn_id: str
    target_conn_id: str
    target_description: str
    websocket: websockets.WebSocketClientProtocol
    message_queue: asyncio.Queue
    connected: bool = True


class BackgroundConnectionManager:
    """
    后台持久连接管理器

    功能：
    - 建立并保持与PC代理的WebSocket连接
    - 自动重连机制
    - 消息队列管理
    - 被动消息监听
    """

    def __init__(self, host_ip: str, port: int = 8765, role: str = "mcp"):
        self.host_ip = host_ip
        self.port = port
        self.role = role
        self.uri = f"ws://{host_ip}:{port}"

        self.connection: Optional[ConnectionInfo] = None
        self.all_connections: List[dict] = []
        self.message_handlers: List[Callable] = []
        self._reconnect_task: Optional[asyncio.Task] = None
        self._listen_task: Optional[asyncio.Task] = None
        self._running = False
        self._pending_requests: Dict[str, asyncio.Future] = {}

    async def connect(self, description: str = "MCP-Background") -> dict:
        """
        建立后台连接

        Returns:
            连接结果，包含所有可用连接列表
        """
        if self.connection and self.connection.connected:
            return {
                "success": True,
                "message": "已存在活跃连接",
                "session_id": self.connection.session_id,
                "my_conn_id": self.connection.conn_id,
                "connections": self.all_connections
            }

        try:
            # 建立WebSocket连接
            websocket = await websockets.connect(self.uri)
            session_id = str(uuid.uuid4())

            # 发送注册消息
            register_msg = {
                "type": "register",
                "role": self.role,
                "description": description
            }
            await websocket.send(json.dumps(register_msg))

            # 等待注册确认
            response = await asyncio.wait_for(websocket.recv(), timeout=10)
            data = json.loads(response)

            if data.get("type") != "register_success":
                await websocket.close()
                return {"success": True, "error": "注册失败"}

            conn_id = data["conn_id"]
            self.all_connections = data.get("connections", [])

            # 创建连接信息
            self.connection = ConnectionInfo(
                session_id=session_id,
                conn_id=conn_id,
                target_conn_id="",  # 将在发送消息时设置
                target_description="",
                websocket=websocket,
                message_queue=asyncio.Queue()
            )

            # 启动监听任务
            self._running = True
            self._listen_task = asyncio.create_task(self._listen_loop())

            return {
                "success": True,
                "session_id": session_id,
                "my_conn_id": conn_id,
                "connections": self.all_connections,
                "message": "后台连接已建立"
            }

        except asyncio.TimeoutError:
            return {"success": False, "error": "连接超时"}
        except Exception as e:
            return {"success": False, "error": f"连接失败: {str(e)}"}

    async def send(self, data: str, target_conn_id: str = None, timeout: int = 0) -> dict:
        """
        发送消息（同步或异步）

        Args:
            data: 要发送的文本
            target_conn_id: 目标连接ID（不指定则使用第一个browser连接）
            timeout: 超时时间。0=立即返回，>0=等待响应

        Returns:
            发送结果
        """
        if not self.connection or not self.connection.connected:
            # 尝试自动重连
            reconnect_result = await self.connect()
            if not reconnect_result.get("success"):
                return {"success": False, "error": "未连接且自动重连失败"}

        # 确定目标
        if not target_conn_id:
            browser = self._find_browser_connection()
            if browser:
                target_conn_id = browser["conn_id"]
            else:
                return {"success": False, "error": "未找到目标浏览器连接"}

        if target_conn_id == self.connection.conn_id:
            return {"success": False, "error": "不能向自身发送！请使用 connections 列表中的目标连接 ID，而非 my_conn_id"}

        websocket = self.connection.websocket
        request_id = str(uuid.uuid4())

        # 发送消息
        await websocket.send(json.dumps({
            "id": request_id,
            "type": "req",
            "target": target_conn_id,
            "data": data
        }))

        if timeout == 0:
            # 异步发送，启动后台任务监听响应
            asyncio.create_task(self._async_save_response(request_id, target_conn_id))
            return {
                "success": True,
                "message": "已发送（异步）",
                "request_id": request_id,
                "status": "sent"
            }
        else:
            # 同步等待响应
            try:
                response = await asyncio.wait_for(
                    self._wait_for_response(request_id),
                    timeout=timeout
                )
                return {"success": True, "data": response.get("data", "")}
            except asyncio.TimeoutError:
                return {"success": False, "error": f"执行超时（{timeout}s）"}

    async def get_pending_message(self, timeout: float = 0) -> Optional[dict]:
        """
        获取队列中的待处理消息

        Args:
            timeout: 等待超时（秒）。0=非阻塞，>0=长轮询

        Returns:
            消息字典或None
        """
        if not self.connection:
            return None

        try:
            return await asyncio.wait_for(
                self.connection.message_queue.get(),
                timeout=timeout
            )
        except asyncio.TimeoutError:
            return None

    def get_all_connections(self) -> List[dict]:
        """获取所有已注册连接"""
        return self.all_connections.copy()

    def get_browser_connections(self) -> List[dict]:
        """获取所有浏览器连接"""
        return [c for c in self.all_connections if c.get("role") == "browser"]

    def add_message_handler(self, handler: Callable):
        """添加消息处理回调"""
        self.message_handlers.append(handler)

    async def disconnect(self):
        """断开连接"""
        self._running = False

        if self._listen_task:
            self._listen_task.cancel()
            try:
                await self._listen_task
            except asyncio.CancelledError:
                pass

        if self.connection and self.connection.websocket:
            try:
                await self.connection.websocket.close()
            except Exception:
                pass

        self.connection = None
        return {"success": True, "message": "已断开连接"}

    def _find_browser_connection(self) -> Optional[dict]:
        """查找第一个浏览器连接"""
        for conn in self.all_connections:
            if conn.get("role") == "browser":
                return conn
        return None

    async def _listen_loop(self):
        """后台监听循环"""
        websocket = self.connection.websocket if self.connection else None
        if not websocket:
            return

        try:
            async for message in websocket:
                if not self._running:
                    break

                data = json.loads(message)
                msg_type = data.get("type")

                if msg_type == "req":
                    # 收到被动消息，放入队列
                    if self.connection:
                        await self.connection.message_queue.put(data)
                    # 触发回调
                    for handler in self.message_handlers:
                        try:
                            await handler(data)
                        except Exception as e:
                            print(f"[BG] Handler error: {e}")

                elif msg_type == "res":
                    # 收到响应，匹配原请求
                    request_id = data.get("id")
                    if request_id in self._pending_requests:
                        future = self._pending_requests[request_id]
                        if not future.done():
                            future.set_result(data)
                        del self._pending_requests[request_id]

        except websockets.exceptions.ConnectionClosed as e:
            print(f"[BG] 连接已关闭: code={e.code}, reason={e.reason}")
            self.connection.connected = False
            # 自动重连
            if self._running:
                self._reconnect_task = asyncio.create_task(self._auto_reconnect())
        except Exception as e:
            print(f"[BG] 监听错误: {e}")

    async def _auto_reconnect(self):
        """自动重连"""
        max_retries = 5
        retry_delay = 3

        for attempt in range(max_retries):
            if not self._running:
                break

            print(f"[BG] 尝试重连 ({attempt + 1}/{max_retries})...")
            try:
                result = await self.connect()
                if result.get("success"):
                    print(f"[BG] 重连成功!")
                    return
            except Exception as e:
                print(f"[BG] 重连失败: {e}")

            if attempt < max_retries - 1:
                await asyncio.sleep(retry_delay)

        print("[BG] 重连失败，已达最大重试次数")

    async def _async_save_response(self, request_id: str, target_conn_id: str):
        """后台保存异步响应"""
        try:
            response = await asyncio.wait_for(
                self._wait_for_response(request_id),
                timeout=300
            )
            message = {
                "type": "async_response",
                "request_id": request_id,
                "from_conn_id": target_conn_id,
                "data": response.get("data", ""),
                "timestamp": asyncio.get_event_loop().time()
            }
            if self.connection:
                await self.connection.message_queue.put(message)
        except asyncio.TimeoutError:
            message = {
                "type": "async_response_timeout",
                "request_id": request_id,
                "from_conn_id": target_conn_id,
                "error": "请求超时"
            }
            if self.connection:
                await self.connection.message_queue.put(message)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[BackgroundConnection] _async_save_response error: {e}")

    async def _wait_for_response(self, request_id: str):
        """等待特定请求的响应"""
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        self._pending_requests[request_id] = future
        return await future
