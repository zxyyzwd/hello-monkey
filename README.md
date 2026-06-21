# hello_monkey_mcp

通过MCP协议远程控制多台PC浏览器中的油猴脚本，实现文本注入并获取页面内容。支持MCP间被动消息通信。

## 快速开始

### 1. 在PC上运行代理

```bash
python proxy/pc_proxy.py
```

### 2. 安装油猴脚本

将 `tampermonkey/monkey_client.user.js` 安装到浏览器（Tampermonkey扩展）。

### 3. 启动MCP服务器

```bash
# 使用uvx运行（推荐）
uvx --from /path/to/hello_monkey hello_monkey_mcp

# 或本地运行
python -m hello_monkey_mcp
```

### 4. AI调用流程

```
connect_monkey(host_ip, port) → session_id
list_sessions(session_id)     → browser conn_id
inject_and_get(session_id, conn_id, data) → 结果
```

## 架构

```
AI应用 ←→ MCP Server ←→ PC Proxy ←→ 油猴脚本
              ↑
              └──────────── 其他MCP客户端（被动消息）
```

## 功能特性

- **PC代理消息路由**：WebSocket消息路由器，支持browser/mcp多角色
- **连接复用**：同进程内同 host:port 的 connect_monkey 自动返回已有 session_id
- **conn_id 可读化**：格式 `role_xxxx`（如 `browser_0414`、`mcp_3117`）
- **自动心跳**：MCP连接后每30s发送 ping，120s超时自动清理死连接
- **文本注入**：React/Vue兼容（原生setter + bubbles:true），自动查找输入框、点击发送
- **智能等待**：MutationObserver + 内容完整性检测，DOM稳定且AI回复完整后才捕获
- **同步/异步模式**：timeout>0同步等待，timeout=0异步发送
- **被动消息**：接收其他MCP客户端消息，支持长轮询
- **配置自动创建**：首次启动自动生成配置文件

## MCP工具

| 工具 | 描述 | 关键参数 |
|------|------|---------|
| `connect_monkey` | 连接PC代理，返回session_id | `host_ip`, `port` |
| `inject_and_get` | 发送文本（同步/异步） | `session_id`, `conn_id`, `data`, `timeout` |
| `list_sessions` | 列出会话；带session_id查PC proxy连接 | `session_id`（可选） |
| `get_pending_message` | 获取待处理消息（支持长轮询） | `session_id`, `timeout` |
| `send_response` | 回复被动消息 | `session_id`, `request_id`, `data` |
| `disconnect_monkey` | 断开PC代理连接 | `session_ids` |

### timeout 行为说明

**inject_and_get:**
- `timeout > 0`：同步等待响应（阻塞）
- `timeout = 0`：发送后立即返回（异步），响应通过 `get_pending_message` 获取

**get_pending_message:**
- `timeout = 0`：非阻塞，立即返回
- `timeout > 0`：长轮询，等待新消息到达

## 连接标识（conn_id）

格式: `{role}_{4位随机数}`，如 `browser_0414`、`mcp_3117`。

## 配置

配置文件查找优先级：
1. `MONKEY_CONFIG_PATH` 环境变量
2. `./config/pc_connections.yaml`
3. `~/.config/hello_monkey/pc_connections.yaml`（不存在时自动创建）

## 项目结构

```
hello_monkey/
├── proxy/
│   └── pc_proxy.py              # PC代理（WebSocket路由器）
├── hello_monkey_mcp/
│   ├── __init__.py
│   ├── __main__.py              # 入口
│   ├── connection_manager.py    # 连接管理器（心跳、复用）
│   ├── background_connection.py # 后台连接管理器
│   └── server.py                # MCP服务器
├── tampermonkey/
│   └── monkey_client.user.js    # 油猴脚本
├── examples/                    # 测试示例
├── design.md                    # 详细设计文档
├── PROJECT_OVERVIEW.md          # 项目概览（LLM快速理解）
├── pyproject.toml               # 包配置
└── README.md                    # 本文件
```

## Python 代码调用示例

```python
import asyncio
from hello_monkey_mcp.connection_manager import ConnectionManager

async def main():
    manager = ConnectionManager()
    await manager.load_config()

    # 1. 连接PC代理
    result = await manager.connect_monkey(
        host_ip="192.168.1.100", port=8765, role="mcp")
    session_id = result["session_id"]

    # 2. 查询PC代理上所有连接
    connections = await manager.list_proxy_connections(session_id)
    browsers = [c for c in connections if c["role"] == "browser"]

    # 3. 向浏览器发送消息
    inject_result = await manager.inject_and_get(
        session_id=session_id,
        conn_id=browsers[0]["conn_id"],
        data="Hello World",
        timeout=120
    )

    # 4. 断开连接
    await manager.disconnect_monkey([session_id])

asyncio.run(main())
```

## 技术栈

- Python 3.10+
- `mcp` - MCP协议库
- `websockets` - WebSocket通信
- `pyyaml` - 配置文件解析

## 许可证

MIT
