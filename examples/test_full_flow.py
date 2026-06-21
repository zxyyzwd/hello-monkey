#!/usr/bin/env python3
"""
完整流程测试：多浏览器 + MCP通信 + 消息路由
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
                print(f"   📩 浏览器{index}收到请求: {data.get('data', '')[:30]}...")
                # 模拟油猴脚本执行并返回结果
                await ws.send(json.dumps({
                    "id": data["id"],
                    "type": "res",
                    "target": data.get("target", ""),
                    "data": f"浏览器{index}已处理: {data.get('data', '')}"
                }))
    except Exception as e:
        pass  # 连接关闭


async def test_full_flow():
    """测试完整通信流程"""
    print("🧪 完整流程测试")
    print("=" * 60)

    # 1. 启动PC代理
    print("\n📡 启动PC代理 (port=8767)...")
    config = Config(host="0.0.0.0", port=8767, name="test-pc")
    proxy = PCProxy(config)
    server_task = asyncio.create_task(proxy.start())
    await asyncio.sleep(0.5)

    # 2. 模拟多个油猴脚本连接
    print("\n🌐 模拟3个浏览器连接...")
    import websockets

    browsers = []
    browser_tasks = []
    for i in range(3):
        ws = await websockets.connect("ws://127.0.0.1:8767")
        await ws.send(json.dumps({
            "type": "register",
            "role": "browser",
            "description": f"浏览器-{i+1}",
            "metadata": {"index": i + 1}
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        browsers.append({"ws": ws, "conn_id": data["conn_id"], "index": i + 1})
        # 启动浏览器监听任务
        browser_tasks.append(asyncio.create_task(mock_browser(ws, i + 1)))
        print(f"   浏览器{i+1}连接: {data['conn_id'][:12]}...")

    # 3. MCP连接
    print("\n🔌 MCP连接...")
    manager = ConnectionManager()
    result = await manager.connect_monkey(
        host_ip="127.0.0.1",
        port=8767,
        role="mcp",
        description="AI应用-测试"
    )

    print(f"   success: {result['success']}")
    connections = result.get("connections", [])
    print(f"\n📋 连接列表（共{len(connections)}个连接）:")
    for conn in connections:
        role = conn.get("role")
        desc = conn.get("description")
        print(f"   - {role}: {desc}")

    # 4. 向特定浏览器发送消息
    print("\n📨 向浏览器-2发送消息...")
    target_conn_id = browsers[1]["conn_id"]

    inject_result = await manager.inject_and_get(
        session_id=result["session_id"],
        conn_id=target_conn_id,
        data="你好，这是MCP的测试消息！",
        timeout=10
    )
    print(f"   结果: {json.dumps(inject_result, ensure_ascii=False)}")

    # 5. 向浏览器-3发送消息
    print("\n📨 向浏览器-3发送消息...")
    target_conn_id = browsers[2]["conn_id"]

    inject_result = await manager.inject_and_get(
        session_id=result["session_id"],
        conn_id=target_conn_id,
        data="测试消息2",
        timeout=10
    )
    print(f"   结果: {json.dumps(inject_result, ensure_ascii=False)}")

    # 6. 测试被动消息接收
    print("\n📨 测试被动消息接收（模拟浏览器主动发送）...")
    # 模拟浏览器-1发送主动消息给MCP
    await browsers[0]["ws"].send(json.dumps({
        "id": "browser-init-1",
        "type": "req",
        "target": result["conn_id"],  # 发送给MCP
        "data": "浏览器主动发消息给MCP"
    }))

    # 等待MCP的listen_for_messages接收并放入队列
    await asyncio.sleep(0.5)

    # 从队列获取消息
    msg = await manager.get_message(result["session_id"], timeout=2)
    if msg:
        print(f"   收到被动消息: {json.dumps(msg, ensure_ascii=False)}")
        # 回复
        await manager.send_response(
            session_id=result["session_id"],
            request_id=msg["id"],
            data="MCP已收到浏览器的主动消息"
        )
        print(f"   已回复浏览器")
    else:
        print(f"   未收到消息")

    # 7. 清理
    print("\n🧹 清理...")
    await manager.disconnect_monkey([result["session_id"]])
    for t in browser_tasks:
        t.cancel()
    for b in browsers:
        await b["ws"].close()
    server_task.cancel()

    try:
        await server_task
    except asyncio.CancelledError:
        pass

    print("\n✅ 完整流程测试完成!")


if __name__ == "__main__":
    asyncio.run(test_full_flow())
