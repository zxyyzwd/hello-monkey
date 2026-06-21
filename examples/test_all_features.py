#!/usr/bin/env python3
"""
完整功能测试
- 英文工具描述
- 异步发送 (timeout=0)
- 被动消息接收
- get_pending_message
- send_response
"""

import asyncio
import sys
import json
sys.path.insert(0, '..')

from proxy.pc_proxy import PCProxy, Config
from hello_monkey_mcp.connection_manager import ConnectionManager


async def mock_browser(ws, index):
    """模拟油猴脚本：监听并响应请求"""
    try:
        async for message in ws:
            data = json.loads(message)
            if data.get("type") == "req":
                print(f"   [Browser-{index}] Received: {data.get('data', '')[:30]}...")
                await ws.send(json.dumps({
                    "id": data["id"],
                    "type": "res",
                    "target": data.get("target", ""),
                    "data": f"Browser-{index} processed: {data.get('data', '')}"
                }))
    except Exception:
        pass


async def mock_mcp_other(ws, my_conn_id):
    """模拟另一个MCP客户端"""
    try:
        async for message in ws:
            data = json.loads(message)
            if data.get("type") == "req":
                print(f"   [Other-MCP] Received: {data.get('data', '')[:30]}...")
                # 回复给发送者
                await ws.send(json.dumps({
                    "id": data["id"],
                    "type": "res",
                    "target": data.get("target", ""),
                    "data": f"Other-MCP received: {data.get('data', '')}"
                }))
    except Exception:
        pass


async def test_all_features():
    """测试完整功能"""
    print("=" * 60)
    print("Full Feature Test")
    print("=" * 60)

    # 1. 启动PC代理
    print("\n[1] Starting PC Proxy (port=8770)...")
    config = Config(host="0.0.0.0", port=8770, name="test-pc")
    proxy = PCProxy(config)
    server_task = asyncio.create_task(proxy.start())
    await asyncio.sleep(0.5)

    # 2. 模拟浏览器连接
    print("\n[2] Connecting browser...")
    import websockets
    ws_browser = await websockets.connect("ws://127.0.0.1:8770")
    await ws_browser.send(json.dumps({
        "type": "register",
        "role": "browser",
        "description": "Chrome-Test",
        "metadata": {"url": "https://example.com"}
    }))
    resp = await ws_browser.recv()
    browser_data = json.loads(resp)
    browser_task = asyncio.create_task(mock_browser(ws_browser, 1))
    print(f"   Browser connected: {browser_data['conn_id'][:12]}...")

    # 3. 模拟另一个MCP连接
    print("\n[3] Connecting other MCP...")
    ws_other = await websockets.connect("ws://127.0.0.1:8770")
    await ws_other.send(json.dumps({
        "type": "register",
        "role": "mcp",
        "description": "Other-MCP",
        "metadata": {}
    }))
    resp = await ws_other.recv()
    other_data = json.loads(resp)
    other_task = asyncio.create_task(mock_mcp_other(ws_other, other_data['conn_id']))
    print(f"   Other MCP connected: {other_data['conn_id'][:12]}...")

    # 4. 主MCP连接
    print("\n[4] Main MCP connecting...")
    manager = ConnectionManager()
    result = await manager.connect_monkey(
        host_ip="127.0.0.1",
        port=8770,
        role="mcp",
        description="Main-MCP"
    )
    print(f"   Main MCP connected: {result['success']}")
    print(f"   Total connections: {len(result.get('connections', []))}")

    # 5. 测试同步发送 (timeout>0)
    print("\n[5] Test sync send (timeout=10)...")
    sync_result = await manager.inject_and_get(
        session_id=result["session_id"],
        conn_id=browser_data["conn_id"],
        data="Hello sync",
        timeout=10
    )
    print(f"   Result: {sync_result}")

    # 6. 测试异步发送 (timeout=0)
    print("\n[6] Test async send (timeout=0)...")
    async_result = await manager.inject_and_get(
        session_id=result["session_id"],
        conn_id=browser_data["conn_id"],
        data="Hello async",
        timeout=0
    )
    print(f"   Result: {async_result}")

    # 7. 等待异步响应
    print("\n[7] Waiting for async response...")
    await asyncio.sleep(1)  # 等待后台任务处理

    # 8. 获取待处理消息
    print("\n[8] Get pending messages...")
    msg = await manager.get_pending_message(result["session_id"], timeout=2)
    if msg:
        print(f"   Received: {msg}")
    else:
        print("   No pending messages")

    # 9. 测试被动消息接收
    print("\n[9] Test passive message (other MCP -> main MCP)...")
    # 模拟另一个MCP发送消息给主MCP
    await ws_other.send(json.dumps({
        "id": "passive-001",
        "type": "req",
        "target": result["conn_id"],  # 发送给主MCP
        "data": "Passive message from other MCP"
    }))

    await asyncio.sleep(0.5)

    # 10. 获取被动消息
    print("\n[10] Get passive message...")
    passive_msg = await manager.get_pending_message(result["session_id"], timeout=2)
    if passive_msg:
        print(f"   Received passive: {passive_msg}")
        # 11. 发送响应
        print("\n[11] Send response...")
        await manager.send_response(
            session_id=result["session_id"],
            request_id=passive_msg["id"],
            data="Response from main MCP"
        )
        print("   Response sent")
    else:
        print("   No passive message received")

    # 12. 测试长轮询（等待新消息）
    print("\n[12] Test long polling (timeout=3)...")

    async def send_later():
        await asyncio.sleep(1)
        await ws_other.send(json.dumps({
            "id": "delayed-001",
            "type": "req",
            "target": result["conn_id"],
            "data": "Delayed passive message"
        }))

    asyncio.create_task(send_later())
    long_poll_msg = await manager.get_pending_message(result["session_id"], timeout=3)
    if long_poll_msg:
        print(f"   Long poll received: {long_poll_msg}")
    else:
        print("   Long poll timeout (no message)")

    # 清理
    print("\n[13] Cleanup...")
    await manager.disconnect_monkey([result["session_id"]])
    browser_task.cancel()
    other_task.cancel()
    await ws_browser.close()
    await ws_other.close()
    server_task.cancel()

    try:
        await server_task
    except asyncio.CancelledError:
        pass

    print("\n" + "=" * 60)
    print("All tests completed!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_all_features())
