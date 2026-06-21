#!/usr/bin/env python3
"""
测试PC代理连接列表功能
验证MCP连接时能获取到所有已注册的连接（包括油猴脚本）
"""

import asyncio
import sys
import json
sys.path.insert(0, '..')

from proxy.pc_proxy import PCProxy, Config
from hello_monkey_mcp.connection_manager import ConnectionManager


async def test_connections():
    """测试连接列表"""
    print("🧪 测试PC代理连接列表功能")
    print("=" * 60)

    # 1. 启动PC代理
    print("\n📡 启动PC代理...")
    config = Config(host="0.0.0.0", port=8766, name="test-pc")
    proxy = PCProxy(config)

    # 在后台运行代理
    server_task = asyncio.create_task(proxy.start())
    await asyncio.sleep(0.5)  # 等待代理启动

    # 2. 模拟油猴脚本连接
    print("\n🌐 模拟油猴脚本连接...")
    import websockets
    ws_browser = await websockets.connect("ws://127.0.0.1:8766")

    # 注册为browser角色
    await ws_browser.send(json.dumps({
        "type": "register",
        "role": "browser",
        "description": "Chrome-测试页面",
        "metadata": {"url": "https://example.com"}
    }))

    # 等待注册响应
    resp = await asyncio.wait_for(ws_browser.recv(), timeout=5)
    browser_data = json.loads(resp)
    print(f"   油猴注册结果: {json.dumps(browser_data, ensure_ascii=False)}")

    # 3. 模拟另一个MCP连接
    print("\n🔌 模拟MCP连接...")
    manager = ConnectionManager()

    # 直接连接到PC代理
    result = await manager.connect_monkey(
        host_ip="127.0.0.1",
        port=8766,
        role="mcp",
        description="测试MCP应用"
    )

    print(f"\n📋 MCP连接结果:")
    print(f"   success: {result.get('success')}")
    print(f"   session_id: {result.get('session_id', '')[:12]}...")
    print(f"   conn_id: {result.get('conn_id', '')[:12]}...")

    connections = result.get("connections", [])
    print(f"\n📋 连接列表（共{len(connections)}个连接）:")
    for conn in connections:
        role = conn.get("role", "unknown")
        desc = conn.get("description", "")
        print(f"   - {role}: {conn.get('conn_id', '')[:12]}... ({desc})")

    # 4. 验证结果
    print("\n✅ 验证结果:")
    browser_count = sum(1 for c in connections if c.get("role") == "browser")
    mcp_count = sum(1 for c in connections if c.get("role") == "mcp")

    print(f"   浏览器连接数: {browser_count}")
    print(f"   MCP连接数: {mcp_count}")

    if browser_count >= 1 and mcp_count >= 1:
        print("\n🎉 测试通过！MCP能正确获取到所有连接")
    else:
        print("\n❌ 测试失败！连接列表不完整")

    # 5. 清理
    print("\n🧹 清理...")
    await manager.disconnect_monkey([result["session_id"]])
    await ws_browser.close()
    server_task.cancel()

    try:
        await server_task
    except asyncio.CancelledError:
        pass

    print("\n✅ 测试完成!")


if __name__ == "__main__":
    asyncio.run(test_connections())
