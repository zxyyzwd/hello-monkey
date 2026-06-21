#!/usr/bin/env python3
"""
演示如何使用MCP Monkey Server
"""

import asyncio
import sys
sys.path.insert(0, '..')

from hello_monkey_mcp.connection_manager import ConnectionManager

async def demo():
    """演示流程"""
    print("🎯 MCP Monkey Server 演示")
    print("=" * 50)

    # 1. 加载配置
    manager = ConnectionManager()
    await manager.load_config()

    # 2. 连接PC
    print("\n1️⃣ 连接PC代理...")
    result = await manager.connect_monkey(
        host_ip="127.0.0.1",
        port=8765,
        role="mcp",
        description="AI应用-演示"
    )
    print(f"连接结果: {json.dumps(result, indent=2, ensure_ascii=False)}")

    if not result.get("success"):
        print("❌ 连接失败，请检查PC代理是否运行")
        return

    session_id = result["session_id"]
    conn_id = result["conn_id"]

    # 3. 发送消息
    print(f"\n2️⃣ 发送消息到 {conn_id[:8]}...")
    inject_result = await manager.inject_and_get(
        session_id=session_id,
        conn_id=conn_id,
        data="Hello from MCP!",
        timeout=120
    )
    print(f"发送结果: {json.dumps(inject_result, indent=2, ensure_ascii=False)}")

    # 4. 列出所有会话
    print(f"\n3️⃣ 列出所有会话...")
    sessions = manager.get_all_sessions()
    print(f"活跃会话: {json.dumps(sessions, indent=2, ensure_ascii=False)}")

    # 5. 断开连接
    print(f"\n4️⃣ 断开连接...")
    disconnect_result = await manager.disconnect_monkey([session_id])
    print(f"断开结果: {json.dumps(disconnect_result, indent=2, ensure_ascii=False)}")

    print("\n✅ 演示完成!")

if __name__ == "__main__":
    import json
    asyncio.run(demo())