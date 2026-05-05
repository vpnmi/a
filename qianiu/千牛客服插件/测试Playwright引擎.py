"""
测试 Playwright 引擎
用于测试新的内嵌浏览器版本
"""

import sys
sys.path.append('.')

from qianniu_engine_playwright import QianniuEnginePlaywright
from qianniu_database import QianniuDatabase

def test_playwright_engine():
    """测试Playwright引擎"""
    print("=" * 60)
    print("测试 Playwright 引擎 - 查询员工消息")
    print("=" * 60)
    
    # 1. 初始化引擎
    print("\n[Step 1] 初始化 Playwright 引擎...")
    engine = QianniuEnginePlaywright()
    
    # 2. 启动浏览器
    print("\n[Step 2] 启动浏览器...")
    if not engine.start_browser():
        print("[Error] 浏览器启动失败！")
        return
    
    print("\n[Success] 浏览器启动成功！")
    
    # 3. 查询员工消息
    print("\n[Step 3] 查询员工消息...")
    staff_account = input("请输入员工账号（默认：定义新趋势）: ").strip() or "定义新趋势"
    
    result = engine.查询员工消息(staff_account)
    
    if result['status'] == 'success':
        messages = result['messages']
        print(f"\n[Success] 查询成功！共 {len(messages)} 条消息")
        
        if messages:
            # 显示前5条消息示例
            print("\n前5条消息示例:")
            for i, msg in enumerate(messages[:5], 1):
                print(f"\n[{i}] {msg['sender']} | {msg['sender_nick']}")
                print(f"    内容: {msg['content'][:50]}...")
            
            # 4. 保存到数据库
            print("\n[Step 4] 保存到数据库...")
            db = QianniuDatabase("千牛聊天记录.db")
            save_result = db.save_messages(messages)
            print(f"[DB] 新增 {save_result['saved']} 条，跳过 {save_result['skipped']} 条")
            db.close()
        else:
            print("\n未查询到消息")
    else:
        print(f"\n[Error] 查询失败: {result.get('msg', '未知错误')}")
    
    # 5. 关闭浏览器
    print("\n[Step 5] 关闭浏览器...")
    input("\n测试完成，按回车关闭浏览器...")
    engine.close()
    
    print("\n" + "=" * 60)
    print("测试完成！")
    print("=" * 60)


if __name__ == "__main__":
    try:
        test_playwright_engine()
    except KeyboardInterrupt:
        print("\n\n用户中断")
    except Exception as e:
        print(f"\n\n[Error] 测试失败: {e}")
        import traceback
        traceback.print_exc()
