# PROJECT_OVERVIEW

> 本文件用于帮助大模型快速理解整个项目。阅读此文件即可在5分钟内掌握项目全貌。

---

## 一句话描述

**本项目是一个中间件，让 AI 能远程控制多台电脑浏览器中的油猴脚本——向任意网页的输入框注入文本、点击发送按钮、获取更新后的页面内容。**

---

## 核心问题：为什么需要这个项目？

| 问题 | 传统方式 | 本项目方案 |
|------|---------|-----------|
| AI 如何操作浏览器？ | Selenium/Playwright 需要本地浏览器 | 通过油猴脚本远程操控 |
| 如何同时控制多台电脑？ | 需要每台电脑跑客户端 | 每台PC跑一个轻量级WebSocket代理 |
| 如何不干扰网站JS？ | 复杂DOM操作容易报错 | React/Vue原生setter + bubbles事件 |
| AI 如何获取操作结果？ | 截图或爬取 | MutationObserver智能等待 + 内容完整性检测 |

---

## 系统架构（3个角色）

```
AI应用  ──→  MCP Server  ──→  PC代理  ──→  油猴脚本
(调用MCP)    (翻译协议)      (路由消息)    (执行操作)

              ↑                         ↕
              └──── 其他MCP客户端 ──────┘
```

### 角色1：油猴脚本（browser）
- **运行位置**：用户浏览器中
- **职责**：接收指令，操作网页
- **能力**：
  - 查找输入框（支持 React/Vue/DeepSeek/ChatGPT）
  - 注入文本（原生 setter + bubbles:true 事件）
  - 查找并点击发送按钮
  - 获取更新后的页面内容（优先取 AI 回复）
- **配置**：CONFIG 对象集中管理所有可配置项
- **通信**：只响应请求，不主动发送

### 角色2：PC代理
- **运行位置**：每台PC本地
- **职责**：WebSocket消息路由器
- **能力**：
  - 连接注册/断开（conn_id 格式: `role_xxxx`）
  - 按 conn_id 转发消息
  - 请求-响应匹配（通过id关联）
  - `list` 消息返回连接列表
  - 120s 超时自动清理死连接
- **特点**：所有连接平等，不区分browser/mcp

### 角色3：MCP Server
- **运行位置**：AI应用所在机器
- **职责**：提供标准MCP协议接口
- **能力**：
  - 连接管理（connect/list/disconnect）
  - 同 host:port 连接复用（`_host_sessions`）
  - 同步/异步发送（inject_and_get）
  - 自动心跳（每30s ping）
  - 被动消息接收（get_pending_message + send_response）

---

## 6个MCP工具速查

| 工具名 | 一句话 | 必填参数 | 返回值 |
|--------|--------|---------|--------|
| `connect_monkey` | 连接PC代理，返回session_id | `host_ip` | `{success, session_id}` |
| `inject_and_get` | 向浏览器发送文本 | `session_id, conn_id, data` | `{success, data}` |
| `list_sessions` | 列出会话；带session_id查PC proxy连接 | - / `session_id` | 连接列表 |
| `get_pending_message` | 等待被动消息/异步响应 | `session_id` | 消息对象 |
| `send_response` | 回复被动消息 | `session_id, request_id, data` | - |
| `disconnect_monkey` | 断开连接 | `session_ids` | 断开结果 |

### 标准使用流程
```
connect_monkey(host_ip, port) → session_id
list_sessions(session_id)     → 获取浏览器 conn_id
inject_and_get(session_id, conn_id, data) → 发送并获取结果
```

### 关键设计：timeout参数
```
timeout > 0  →  同步模式：发送后等待响应，阻塞
timeout = 0  →  异步模式：发送后立即返回，响应通过get_pending_message获取
```

---

## 通信协议（统一消息格式）

```json
{
    "id": "唯一ID",
    "type": "req | res | list | ping | pong",
    "target": "browser_0414",
    "data": "文本内容"
}
```

**工作流程**：
```
MCP发送 req → PC代理转发 → 油猴脚本执行 → 返回 res → PC代理匹配id → MCP收到响应
```

---

## 连接标识（conn_id）

格式: `{role}_{4位随机数}`，防碰撞。例如 `browser_0414`、`mcp_3117`。

PC proxy 自动分配，`register_success` 和 `list` 消息中返回。

---

## 连接生命周期

```
MCP: connect → 心跳30s → 进程死 → PC proxy 120s后清理
Browser: 页面打开 → 注册 → 心跳30s → 页面关闭 → 立即注销
```

---

## 油猴脚本核心逻辑

收到注入指令后，油猴脚本按顺序执行：

```
1. findInputBox()      → 按优先级查找可见输入框
2. injectText()        → 原生setter + bubbles:true 事件（React兼容）
3. findSendButton()    → 输入框附近优先查找
4. click()             → 点击发送按钮
5. waitForPageUpdate() → MutationObserver + 内容完整性检测
6. getPageContent()    → 优先取AI回复（.ds-markdown等）
```

**关键技术点**：
- 文本注入使用 `Object.getOwnPropertyDescriptor(prototype, 'value').set`
- 事件使用 `{ bubbles: true }` 确保 React 框架能检测到
- 智能等待：DOM稳定2000ms + 检查AI回复是否完整

---

## 项目文件导航

```
hello_monkey/
├── proxy/pc_proxy.py              # PC代理：WebSocket路由器
├── hello_monkey_mcp/
│   ├── server.py                  # MCP Server：注册工具、处理调用
│   ├── connection_manager.py      # 连接管理：同步/异步发送、心跳、复用
│   └── background_connection.py   # 后台连接：持久连接、自动重连
├── tampermonkey/monkey_client.user.js  # 油猴脚本
├── examples/                      # 测试示例
├── design.md                      # 详细设计文档
├── PROJECT_OVERVIEW.md            # 本文件（LLM快速理解）
└── README.md                      # 项目说明
```

---

## 常见场景代码片段

### 场景1：AI向浏览器发送消息

```python
# 1. 连接
result = connect_monkey(host_ip="192.168.1.16", port=8765)
session_id = result["session_id"]

# 2. 查询连接列表
connections = list_sessions(session_id=session_id)
browser = [c for c in connections if c["role"] == "browser"][0]

# 3. 发送（同步）
inject_and_get(
    session_id=session_id,
    conn_id=browser["conn_id"],
    data="Hello World",
    timeout=120
)

# 4. 同 host:port 再次连接复用
connect_monkey(host_ip="192.168.1.16")  # → same session_id, reused: True
```

### 场景2：异步发送

```python
# 发送（不等响应）
inject_and_get(session_id, conn_id, "通知", timeout=0)
# 返回: {"status": "sent", "request_id": "..."}

# 稍后获取响应
get_pending_message(session_id, timeout=5)
```

### 场景3：查看PC代理连接

```python
list_sessions(session_id=session_id)
# 返回: [{"conn_id": "browser_0414", "role": "browser", ...}, ...]
```

---

## 配置

配置文件查找优先级：
1. `MONKEY_CONFIG_PATH` 环境变量
2. `./config/pc_connections.yaml`（CWD）
3. `~/.config/hello_monkey/pc_connections.yaml`（自动创建）

不存在时自动创建默认配置，`connect_monkey` 成功后自动保存。

---

## 错误处理速查

| 错误 | 原因 | 解决方案 |
|------|------|---------|
| 配置文件不存在 | 首次启动 | 自动创建 ~/.config/hello_monkey/ |
| 1002 Protocol Error | PC代理有残留连接 | 自动重试（最多3次） |
| 会话不存在 | MCP进程已重启 | 重新 connect_monkey |
| 执行超时 | 油猴脚本未响应 | 增加timeout或检查页面状态 |
| MCP尸体堆积 | 进程频繁重启 | PC proxy 120s自动清理 |

---

## 技术栈

| 组件 | 技术 |
|------|------|
| 通信 | WebSocket (websockets库) |
| 协议 | MCP (mcp库) |
| 配置 | YAML (pyyaml) |
| 油猴脚本 | 原生JavaScript |

---

*最后更新*: 2026-06-21
