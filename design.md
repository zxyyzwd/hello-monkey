# hello_monkey_mcp 设计文档

## 快速理解（给大模型）

**一句话总结**：本项目是一个中间件，让 AI 能远程控制多台电脑浏览器中的油猴脚本——向任意网页的输入框注入文本、点击发送按钮、获取更新后的页面内容。

**核心链路**：
```
AI应用  →  MCP Server  →  PC代理(WebSocket路由器)  →  油猴脚本(浏览器)
                                              ↕
                                        其他MCP客户端
```

**三个角色**：
1. **油猴脚本**（browser）：运行在浏览器中，接收指令，注入文本到网页，返回结果
2. **PC代理**：运行在每台PC上，负责消息路由，MCP 同进程内连接复用，120s 超时自动清理死连接
3. **MCP Server**：AI的入口，提供标准MCP协议工具，启动后台心跳保活

**6个MCP工具**：
- `connect_monkey`：连接PC代理，返回 session_id（自动启心跳，同 host:port 复用）
- `inject_and_get`：向指定浏览器发送文本（同步/异步）
- `get_pending_message`：获取被动消息（支持长轮询）
- `send_response`：回复被动消息
- `disconnect_monkey`：断开连接
- `list_sessions`：列出所有会话；传入 session_id 可查询 PC proxy 当前连接

**工作流程**：
```
connect_monkey → session_id
list_sessions(session_id) → 获取浏览器 conn_id
inject_and_get(session_id, conn_id, data) → 发送并获取结果
```

---

## 1. 概述

### 1.1 目标
开发一个MCP服务器，使AI应用能够通过标准MCP协议，远程控制多台PC浏览器中的油猴脚本，实现文本注入并获取页面内容。支持MCP间被动消息通信。

### 1.2 核心特点
- **PC代理是WebSocket消息路由器**：所有连接（油猴脚本、MCP）平等
- **统一消息格式**：请求/响应使用相同格式，不区分通信对象
- **同步与异步双模式**：inject_and_get支持timeout>0同步等待和timeout=0异步发送
- **连接复用**：同进程内同 host:port 的 connect_monkey 自动返回已有 session_id
- **被动消息支持**：MCP之间可以主动发送消息，对方通过长轮询获取并回复
- **自动心跳**：MCP 连接后每 30s 发送 ping，PC proxy 120s 超时清理死连接
- **conn_id 可读化**：格式为 `role_xxxx`（如 `browser_0414`、`mcp_3117`）

---

## 2. 系统架构

### 2.1 整体架构图
```
┌──────────────────────────────────────────────────────────┐
│                    PC代理 (WebSocket路由器)                │
│                                                          │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐      │
│  │ 油猴脚本-1  │  │ MCP连接-A   │  │ MCP连接-B   │ ...  │
│  │ (browser)   │  │ (mcp)       │  │ (mcp)       │      │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘      │
│         │                │                │              │
│         └────────────────┴────────────────┘              │
│                          │                               │
│                    ┌─────▼─────┐                         │
│                    │ 消息路由  │                         │
│                    └───────────┘                         │
└──────────────────────────────────────────────────────────┘
```

### 2.2 核心组件

#### 2.2.1 PC代理（WebSocket消息路由器）
- **职责**：接收所有连接，根据target转发消息
- **连接管理**：维护所有活跃连接（油猴脚本、MCP），`conn_id` 格式为 `role_xxxx`
- **消息路由**：根据target字段转发消息；新增 `list` 消息返回当前连接列表
- **请求匹配**：通过id匹配请求和响应
- **死连接清理**：后台任务每15s扫描，120s无活动的连接自动关闭

#### 2.2.2 MCP服务器
- **职责**：提供标准MCP协议接口
- **连接复用**：`_host_sessions` 映射，同 `host:port` 再次连接时返回已有 session
- **主动发送**：向PC代理发送请求，支持同步/异步模式
- **被动接收**：接收PC代理转发的消息，放入队列，支持长轮询获取
- **自动心跳**：connect 后启动 `_heartbeat_loop`，每30s发送 ping

#### 2.2.3 后台连接管理器（BackgroundConnectionManager）
- **职责**：提供持久连接，避免频繁断开重连
- **自动重连**：连接断开后自动重试（最多5次）
- **消息队列**：被动消息缓存，支持长轮询获取
- **适用场景**：需要持续与PC代理交互的场景

#### 2.2.4 油猴脚本
- **职责**：接收注入指令，返回执行结果
- **通信方式**：只响应请求，不主动发送
- **核心能力**：查找输入框、注入文本（React/Vue 兼容）、查找发送按钮、获取页面内容
- **可配置**：CONFIG 对象集中管理所有配置项（连接地址、选择器、超时、心跳等）
- **智能等待**：MutationObserver + 内容完整性检测，DOM 稳定且 AI 回复完整后才捕获

---

## 3. 通信协议

### 3.1 统一消息格式

```json
{
    "id": "uuid",
    "type": "req|res|list|ping|pong",
    "target": "conn_id",
    "data": "文本内容"
}
```

| 字段 | 说明 |
|------|------|
| `id` | 消息唯一ID，请求和响应使用相同ID |
| `type` | `req`请求、`res`响应、`list`查询连接、`ping`心跳、`pong`心跳响应 |
| `target` | 目标连接ID（格式: `role_xxxx`） |
| `data` | 纯文本内容 |

### 3.2 消息流向

#### MCP → 油猴脚本（请求-响应）
```json
// MCP发送
{"id": "001", "type": "req", "target": "browser_0414", "data": "Hello"}
// 油猴脚本返回
{"id": "001", "type": "res", "target": "mcp_3117", "data": "注入成功"}
```

#### MCP → PC代理（查询连接列表）
```json
// MCP发送
{"id": "002", "type": "list"}
// PC代理返回
{"id": "002", "type": "res", "connections": [{"conn_id":"browser_0414","role":"browser",...}]}
```

#### 心跳
```json
// 定期发送
{"type": "ping"}
// 代理响应
{"type": "pong"}
```

---

## 4. 连接管理

### 4.1 连接注册

油猴脚本和MCP注册格式相同，`role` 区分角色：
```json
{
    "type": "register",
    "role": "browser|mcp",
    "description": "描述信息",
    "metadata": {"url": "..."}
}
```

注册成功响应：
```json
{
    "type": "register_success",
    "conn_id": "browser_0414",
    "pc_name": "我的电脑",
    "connections": [ ... ]
}
```

### 4.2 conn_id 格式

格式 `{role}_{4位随机数}`，如 `browser_0414`、`mcp_3117`。防碰撞（最多重试100次，极端情况回退 UUID）。

### 4.3 连接生命周期

```
注册 → 活跃（心跳保活） → 120s无活动 → 自动清理
       ↓
   进程死/主动断开 → 立即注销 → 清理 pending_requests
```

### 4.4 MCP 连接复用

同进程内，相同 `host:port` 的 `connect_monkey` 自动返回已有 `session_id`（`reused: True`），不创建新连接。

---

## 5. MCP 工具 API 详细说明

### 5.1 connect_monkey

**功能**：连接 PC 代理，启动后台心跳，返回 session_id。

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `host_ip` | string | ✅ | PC 代理 IP |
| `port` | integer | ❌ | 端口，默认 8765 |
| `role` | string | ❌ | 默认 "mcp" |
| `description` | string | ❌ | 描述 |

**成功响应**：
```json
{"success": true, "session_id": "xxx-xxx-xxx"}
```

复用已有连接时：
```json
{"success": true, "session_id": "xxx-xxx-xxx", "reused": true}
```

### 5.2 list_sessions

**功能**：不传参列出 MCP 内部所有会话；传入 `session_id` 查询 PC proxy 当前注册的连接。

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `session_id` | string | ❌ | 传入时查询 PC proxy 连接列表 |

**带 session_id 的响应**：
```json
[
    {"conn_id": "browser_0414", "role": "browser", "description": "...", "metadata": {...}},
    {"conn_id": "mcp_3117", "role": "mcp", "description": "...", "metadata": {...}}
]
```

### 5.3 inject_and_get

功能、参数与之前一致不变。

### 5.4 其他工具

`get_pending_message`、`send_response`、`disconnect_monkey` 不变。

---

## 6. 油猴脚本核心能力

### 6.1 所有配置集中在 CONFIG 对象
包括：wsUrl、输入框/按钮/内容选择器、等待策略（debounceMs、maxWaitMs等）、心跳间隔、重连延迟。

### 6.2 文本注入（React/Vue 兼容）
使用原生 `Object.getOwnPropertyDescriptor(prototype, 'value').set` 触发 React 状态更新，`bubbles: true` 事件冒泡。

### 6.3 智能页面等待
MutationObserver 监听 DOM 变化 → debounce 2000ms → 检查内容完整性（排除 thinking 阶段文本）→ 不完整则继续等待。

### 6.4 URL 可配置
`GM_getValue('monkey_urls')` 控制监听哪些网址，右键菜单可设置。

---

## 7. 配置

### 7.1 配置文件查找优先级
```
MONKEY_CONFIG_PATH 环境变量
→ ./config/pc_connections.yaml（CWD）
→ ~/.config/hello_monkey/pc_connections.yaml（自动创建）
```

### 7.2 首次启动
配置文件不存在时自动创建默认配置，`pc_list: []`，不崩溃。

### 7.3 自动保存
`connect_monkey(host_ip=..., port=...)` 成功后自动将 PC 信息保存到配置文件。

---

## 8. 项目结构

```
hello_monkey/
├── config/
│   ├── pc_connections.yaml    # PC连接配置
│   └── pc_proxy.yaml          # PC代理配置
├── proxy/
│   └── pc_proxy.py            # PC代理（WebSocket路由器）
├── hello_monkey_mcp/
│   ├── __init__.py
│   ├── __main__.py            # 入口
│   ├── connection_manager.py  # 连接管理器（含心跳、复用）
│   ├── background_connection.py # 后台连接管理器
│   └── server.py              # MCP服务器
├── tampermonkey/
│   └── monkey_client.user.js  # 油猴脚本
├── examples/                  # 测试示例
├── design.md                  # 设计文档（本文件）
├── PROJECT_OVERVIEW.md        # 快速理解
└── pyproject.toml             # 包配置
```

---

## 9. 错误处理

| 错误 | 原因 | 处理 |
|------|------|------|
| 配置不存在 | 首次启动 | 自动创建默认配置 |
| 1002 Protocol Error | 残留连接 | 自动重试3次 |
| MCP进程退出 | 会话结束 | PC proxy 120s后清理 |
| 执行超时 | 油猴脚本未响应 | 增加timeout |
| 会话不存在 | MCP进程已重启 | 重新 connect_monkey |

---

*文档版本*: v6.0  
*最后更新*: 2026-06-21
