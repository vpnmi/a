"""
一次性：创建超级管理员账号。
用法（在 wb 项目根目录运行）：
    python scripts/create_admin_user.py

默认用户名 admin / 密码 asd123asd（与 _is_super_admin_user 的默认 WB_SUPER_ADMIN_USERS 匹配）。
已存在的用户名不会被覆盖。
"""

import os
import sys

# 确保能 import 到项目根下的模块（wb_auth_db 等）
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import wb_auth_db  # noqa: E402


ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "asd123asd"
ADMIN_DISPLAY = "超级管理员"


def main() -> int:
    ok, msg, uid = wb_auth_db.register_user(
        ADMIN_USERNAME,
        ADMIN_PASSWORD,
        display_name=ADMIN_DISPLAY,
    )
    if ok:
        print(f"[OK] admin 账号已创建 uid={uid}；"
              f"请用 username='{ADMIN_USERNAME}', password='{ADMIN_PASSWORD}' 登录。")
        return 0
    if "已存在" in (msg or "") or "Duplicate" in (msg or ""):
        print(f"[SKIP] admin 账号已存在，无需重复创建：{msg}")
        return 0
    print(f"[FAIL] 创建失败：{msg}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
