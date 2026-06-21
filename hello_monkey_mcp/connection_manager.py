"""
连接管理器
管理所有PC代理连接
"""

import asyncio
import websockets
import json
import yaml
import uuid
import os
from typing import Dict, List, Optional
from dataclasses import dataclass
from pathlib import Path

@dataclass
class PCConnection:
    """PC连接信息"""
    session_id: str
    conn_id: str                # PC代理连接ID
    host_ip: str
    port: int
    pc_name: str
    role: str                   # "browser" 或 "mcp"
    description: str
    websocket: websockets.WebSocketClientProtocol

class ConnectionManager:
    """管理所有PC连接"""

    def __init__(self, config_path: str = None):
        if config_path is None:
            config_path = self._resolve_config_path()
        self.config_path = Path(config_path)
        self.pc_connections: Dict[str, PCConnection] = {}
        self.pc_list: List[dict] = []
        self.message_queues: Dict[str, asyncio.Queue] = {}  # session_id -> Queue
        self.pending_requests: Dict[str, asyncio.Future] = {}
        self.request_to_session: Dict[str, str] = {}  # request_id -> session_id
        self._heartbeat_tasks: Dict[str, asyncio.Task] = {}
        self._host_sessions: Dict[str, str] = {}  # "host:port" -> session_id, 复用已有 WS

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

    async def load_config(self):
        """加载PC连接配置，不存在则创建默认配置"""
        if not self.config_path.exists():
            self._create_default_config()
            self.pc_list = []
            print(f"📋 配置文件已创建: {self.config_path}")
            print(f"   请编辑该文件添加PC连接，或通过 connect_monkey 直接传入 host_ip+port")
            return

        with open(self.config_path, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f) or {}

        self.pc_list = [pc for pc in config.get('pc_list', []) if pc and pc.get('enabled', True)]
        print(f"📋 加载了 {len(self.pc_list)} 个PC连接配置")

    def _create_default_config(self):
        """创建默认配置文件"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        default_config = (
            "# PC连接配置\n"
            "# 每次通过 connect_monkey(host_ip=..., port=...) 成功连接后会自动保存\n"
            "# 也可以手动添加，格式如下：\n"
            "#\n"
            "# pc_list:\n"
            "#   - name: \"我的电脑\"\n"
            "#     host_ip: \"192.168.1.100\"\n"
            "#     port: 8765\n"
            "#     enabled: true\n"
            "pc_list: []\n"
        )
        with open(self.config_path, 'w', encoding='utf-8') as f:
            f.write(default_config)

    def _save_pc_to_config(self, host_ip: str, port: int):
        """将成功连接的PC信息保存到配置文件"""
        try:
            if self.config_path.exists():
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    config = yaml.safe_load(f) or {}
            else:
                config = {}

            pc_list = list(config.get('pc_list', []) or [])

            existing = next((pc for pc in pc_list
                           if pc.get('host_ip') == host_ip and pc.get('port', 8765) == port), None)
            if existing:
                return

            pc_name = f"{host_ip}:{port}"
            pc_list.append({
                'name': pc_name,
                'host_ip': host_ip,
                'port': port,
                'enabled': True
            })
            config['pc_list'] = pc_list

            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.safe_dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
        except Exception:
            pass

    async def connect_monkey(
        self,
        pc_name: Optional[str] = None,
        host_ip: Optional[str] = None,
        port: Optional[int] = None,
        role: str = "mcp",
        description: str = ""
    ) -> dict:
        """
        连接PC代理

        Args:
            pc_name: PC配置名称
            host_ip: PC的IP地址
            port: WebSocket端口
            role: 连接角色（browser/mcp）
            description: 连接描述

        Returns:
            连接结果
        """
        if pc_name:
            pc_config = next((pc for pc in self.pc_list if pc['name'] == pc_name), None)
            if not pc_config:
                return {"success": False, "error": f"PC配置不存在: {pc_name}"}
            host_ip = pc_config['host_ip']
            port = pc_config.get('port', 8765)

        if not host_ip or not port:
            return {"success": False, "error": "必须提供pc_name或host_ip+port"}

        host_key = f"{host_ip}:{port}"
        existing_sid = self._host_sessions.get(host_key)
        if existing_sid and existing_sid in self.pc_connections:
            return {"success": True, "session_id": existing_sid, "reused": True}

        uri = f"ws://{host_ip}:{port}"
        max_retries = 3
        retry_delay = 2  # 秒

        for attempt in range(max_retries):
            try:
                # 连接到PC代理
                websocket = await websockets.connect(uri)
                session_id = str(uuid.uuid4())

                # 发送注册消息
                register_msg = {
                    "type": "register",
                    "role": role,
                    "description": description or f"{role}-{host_ip}:{port}"
                }
                await websocket.send(json.dumps(register_msg))

                # 等待注册确认
                response = await asyncio.wait_for(websocket.recv(), timeout=10)
                data = json.loads(response)

                if data.get("type") != "register_success":
                    await websocket.close()
                    return {"success": False, "error": "注册失败"}

                conn_id = data["conn_id"]

                # 创建连接对象
                connection = PCConnection(
                    session_id=session_id,
                    conn_id=conn_id,
                    host_ip=host_ip,
                    port=port,
                    pc_name=pc_name or f"{host_ip}:{port}",
                    role=role,
                    description=description,
                    websocket=websocket
                )
                self.pc_connections[session_id] = connection
                self.message_queues[session_id] = asyncio.Queue()
                self._host_sessions[host_key] = session_id

                # 启动监听任务和心跳
                asyncio.create_task(self.listen_for_messages(session_id, websocket))
                self._heartbeat_tasks[session_id] = asyncio.create_task(self._heartbeat_loop(session_id, websocket))

                if not pc_name:
                    self._save_pc_to_config(host_ip, port)

                return {"success": True, "session_id": session_id}

            except asyncio.TimeoutError:
                return {"success": False, "error": "连接PC代理超时"}
            except websockets.exceptions.ConnectionClosed as e:
                # 1002 = Protocol Error, 1006 = Abnormal Closure
                # 可能是PC代理侧有残留连接，等待后重试
                if e.code in (1002, 1006) and attempt < max_retries - 1:
                    print(f"[ConnectionManager] 连接被拒绝 (code={e.code})，{retry_delay}秒后重试 ({attempt+1}/{max_retries})...")
                    await asyncio.sleep(retry_delay)
                    continue
                return {"success": False, "error": f"连接被拒绝 (code={e.code}): {e.reason}"}
            except Exception as e:
                return {"success": False, "error": f"连接失败: {str(e)}"}

        return {"success": False, "error": f"连接失败: 重试{max_retries}次后仍无法连接"}

    async def inject_and_get(
        self,
        session_id: str,
        conn_id: str,
        data: str,
        timeout: int = 120
    ) -> dict:
        """
        向指定连接发送文本

        Args:
            session_id: 会话ID
            conn_id: PC代理连接ID
            data: 要发送的文本
            timeout: 超时时间（秒）。0=发送后立即返回（异步），>0=等待响应（同步）

        Returns:
            执行结果
        """
        if session_id not in self.pc_connections:
            return {"success": False, "error": "会话不存在"}

        connection = self.pc_connections[session_id]
        if conn_id == connection.conn_id:
            return {"success": False, "error": "不能向自身发送！conn_id 应使用 connections 列表中的目标连接 ID，而非 my_conn_id"}

        websocket = connection.websocket

        # 发送请求
        request_id = str(uuid.uuid4())
        await websocket.send(json.dumps({
            "id": request_id,
            "type": "req",
            "target": conn_id,
            "data": data
        }))

        # timeout=0: 发送后立即返回（异步）
        if timeout == 0:
            asyncio.create_task(
                self._async_save_response(session_id, request_id, conn_id)
            )
            return {
                "success": True,
                "message": "已发送（异步）",
                "request_id": request_id,
                "status": "sent",
                "note": "响应将通过消息队列异步获取，请调用 get_pending_message"
            }

        # timeout>0: 等待响应（同步）
        try:
            response = await asyncio.wait_for(
                self.wait_for_response(request_id, session_id),
                timeout=timeout
            )
            return {"success": True, "data": response.get("data", "")}
        except asyncio.TimeoutError:
            return {"success": False, "error": f"执行超时（{timeout}s）"}

    async def _async_save_response(
        self,
        session_id: str,
        request_id: str,
        target_conn_id: str
    ):
        """
        后台任务：等待对端响应，保存到消息队列
        """
        try:
            response = await asyncio.wait_for(
                self.wait_for_response(request_id, session_id),
                timeout=300
            )

            message = {
                "type": "async_response",
                "request_id": request_id,
                "from_conn_id": target_conn_id,
                "data": response.get("data", ""),
                "timestamp": asyncio.get_event_loop().time()
            }

            queue = self.message_queues.get(session_id)
            if queue:
                await queue.put(message)

        except asyncio.TimeoutError:
            message = {
                "type": "async_response_timeout",
                "request_id": request_id,
                "from_conn_id": target_conn_id,
                "data": None,
                "error": "请求超时"
            }
            queue = self.message_queues.get(session_id)
            if queue:
                await queue.put(message)

        except asyncio.CancelledError:
            pass

        except Exception as e:
            print(f"[ConnectionManager] _async_save_response error: {e}")

    async def disconnect_monkey(self, session_ids: List[str]) -> dict:
        """
        断开PC代理连接

        Args:
            session_ids: 会话ID列表

        Returns:
            断开结果
        """
        disconnected = []
        failed = []

        for session_id in session_ids:
            if session_id in self.pc_connections:
                try:
                    await self.pc_connections[session_id].websocket.close()
                except Exception as e:
                    failed.append({"session_id": session_id, "error": str(e)})
                finally:
                    self._cleanup_session(session_id)
                    disconnected.append(session_id)
            else:
                failed.append({"session_id": session_id, "error": "会话不存在"})

        return {
            "success": True,
            "disconnected": disconnected,
            "failed": failed
        }

    def _cleanup_session(self, session_id: str):
        """清理session相关的所有资源"""
        conn = self.pc_connections.pop(session_id, None)
        self.message_queues.pop(session_id, None)

        if conn and conn.host_ip:
            host_key = f"{conn.host_ip}:{conn.port}"
            if self._host_sessions.get(host_key) == session_id:
                self._host_sessions.pop(host_key, None)

        task = self._heartbeat_tasks.pop(session_id, None)
        if task:
            task.cancel()

        to_remove = [
            req_id for req_id, sid in self.request_to_session.items()
            if sid == session_id
        ]
        for req_id in to_remove:
            future = self.pending_requests.pop(req_id, None)
            if future and not future.done():
                future.cancel()
            self.request_to_session.pop(req_id, None)

    async def _heartbeat_loop(self, session_id: str, websocket: websockets.WebSocketClientProtocol):
        """后台心跳：每30秒发送ping，保持连接活跃"""
        try:
            while True:
                await asyncio.sleep(30)
                try:
                    await websocket.send(json.dumps({"type": "ping"}))
                    print(f"[Heartbeat] ping sent for session {session_id[:8]}...")
                except Exception:
                    print(f"[Heartbeat] connection lost for session {session_id[:8]}...")
                    break
        except asyncio.CancelledError:
            pass

    async def listen_for_messages(self, session_id: str, websocket: websockets.WebSocketClientProtocol):
        """监听PC Proxy消息"""
        try:
            async for message in websocket:
                data = json.loads(message)
                msg_type = data.get("type")

                if msg_type == "req":
                    queue = self.message_queues.get(session_id)
                    if queue:
                        await queue.put(data)

                elif msg_type == "res":
                    request_id = data.get("id")
                    if request_id in self.pending_requests:
                        future = self.pending_requests[request_id]
                        if not future.done():
                            future.set_result(data)
                        del self.pending_requests[request_id]
                        self.request_to_session.pop(request_id, None)

        except websockets.exceptions.ConnectionClosed as e:
            print(f"监听连接已关闭[{session_id[:12]}]: code={e.code}, reason={e.reason}")
        except Exception as e:
            print(f"监听消息错误[{session_id}]: {e}")
        finally:
            self._cleanup_session(session_id)

    async def wait_for_response(self, request_id: str, session_id: str = None):
        """等待特定请求的响应"""
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        self.pending_requests[request_id] = future
        if session_id:
            self.request_to_session[request_id] = session_id
        return await future

    async def get_pending_message(self, session_id: str, timeout: float = 0) -> Optional[dict]:
        """
        从队列获取待处理消息

        Args:
            session_id: 会话ID
            timeout: 等待超时（秒）。0=非阻塞，>0=长轮询等待新消息

        Returns:
            消息字典或None
        """
        queue = self.message_queues.get(session_id)
        if not queue:
            return None

        try:
            return await asyncio.wait_for(queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

    async def send_response(self, session_id: str, request_id: str, data: str):
        """
        发送响应

        Args:
            session_id: 会话ID
            request_id: 原请求ID
            data: 响应内容
        """
        if session_id in self.pc_connections:
            websocket = self.pc_connections[session_id].websocket
            print(f"[MCP] Sending response: request_id={request_id}, ws_state={websocket.state}")
            await websocket.send(json.dumps({
                "id": request_id,
                "type": "res",
                "data": data
            }))
            print(f"[MCP] Response sent")
        else:
            print(f"[MCP] Session not found: {session_id}")

    async def list_proxy_connections(self, session_id: str, timeout: float = 5) -> Optional[list]:
        """向 PC proxy 查询当前所有注册连接"""
        if session_id not in self.pc_connections:
            return None
        websocket = self.pc_connections[session_id].websocket
        list_id = str(uuid.uuid4())
        try:
            await websocket.send(json.dumps({"id": list_id, "type": "list"}))
            response = await asyncio.wait_for(
                self.wait_for_response(list_id, session_id),
                timeout=timeout
            )
            return response.get("connections", [])
        except Exception as e:
            print(f"[ConnectionManager] list_proxy_connections error: {e}")
            return None

    def _get_all_connections(self) -> List[dict]:
        """获取所有已注册的连接（browser和mcp）"""
        connections = []
        for conn in self.pc_connections.values():
            connections.append({
                "conn_id": conn.conn_id,
                "pc_name": conn.pc_name,
                "host_ip": conn.host_ip,
                "port": conn.port,
                "role": conn.role,
                "description": conn.description
            })
        return connections

    def get_all_sessions(self) -> List[dict]:
        """获取所有会话信息"""
        return self._get_all_connections()
