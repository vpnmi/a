# -*- coding: utf-8 -*-
"""
Web 用户与关联店铺：MySQL 表 users / user_sessions / user_shops。
配置与 wb_db 相同，使用 wb_config.json 的 db。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import secrets

# 避免与项目根目录/第三方同名 config.py 冲突，优先显式导入 wb.config
try:
    from wb.config import get_api_token, get_db_config, load_config
except Exception:
    try:
        from .config import get_api_token, get_db_config, load_config
    except Exception:
        from config import get_api_token, get_db_config, load_config

_USERS = "wb_users"
_SESSIONS = "wb_user_sessions"
_SHOPS = "wb_user_shops"
_SHOP_WAREHOUSES = "wb_user_shop_warehouses"
_SEERFAR_PREFS = "wb_user_seerfar_prefs"
_BOOKMARKS = "wb_user_bookmarks"
_USER_COOKIES = "wb_user_cookies"

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_\u4e00-\u9fff]{3,32}$")


def _get_conn():
    # 走 wb_db 的进程级连接池；避免每次会话校验都做一次 3s 公网握手
    try:
        try:
            from wb.wb_db import get_pooled_conn
        except Exception:
            try:
                from .wb_db import get_pooled_conn
            except Exception:
                from wb_db import get_pooled_conn
        return get_pooled_conn()
    except Exception as e:
        print(f"[wb_auth_db] 连接失败: {e}", flush=True)
        return None


def _json_for_mtext(obj, max_len: int = 4 * 1024 * 1024) -> str | None:
    """序列化为 JSON 字符串，超长截断；失败返回 None。"""
    if obj is None:
        return None
    try:
        j = json.dumps(obj, ensure_ascii=False)
        if len(j) > max_len:
            j = j[:max_len]
        return j
    except TypeError:
        return None


def _migrate_auth_columns(conn) -> None:
    """为已有库补充列（CREATE IF NOT EXISTS 不会改旧表结构）。"""
    cur = conn.cursor()
    try:
        cur.execute(
            f"ALTER TABLE `{_SHOPS}` ADD COLUMN `seller_users_json` mediumtext COMMENT 'WB 用户列表 API 快照 JSON'"
        )
        conn.commit()
    except Exception as e:
        err = str(e)
        if "1060" not in err and "Duplicate column" not in err:
            print(f"[wb_auth_db] migrate seller_users_json: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
    try:
        cur.execute(
            f"ALTER TABLE `{_USERS}` ADD COLUMN `profile_json` mediumtext COMMENT '用户扩展资料 JSON'"
        )
        conn.commit()
    except Exception as e:
        err = str(e)
        if "1060" not in err and "Duplicate column" not in err:
            print(f"[wb_auth_db] migrate profile_json: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
    try:
        cur.close()
    except Exception:
        pass


def init_auth_tables(conn) -> None:
    """创建用户、会话、关联店铺表。"""
    cur = conn.cursor()
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_USERS}` (
          `id` int unsigned NOT NULL AUTO_INCREMENT,
          `username` varchar(64) NOT NULL COMMENT '登录名',
          `password_hash` varchar(255) NOT NULL COMMENT 'PBKDF2 salt:hash',
          `email` varchar(255) DEFAULT NULL,
          `display_name` varchar(100) DEFAULT NULL COMMENT '显示昵称',
          `profile_json` mediumtext COMMENT '用户扩展资料 JSON',
          `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`id`),
          UNIQUE KEY `uk_username` (`username`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB采集台用户';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_SESSIONS}` (
          `token` varchar(64) NOT NULL,
          `user_id` int unsigned NOT NULL,
          `expires_at` datetime NOT NULL,
          `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (`token`),
          KEY `idx_user` (`user_id`),
          KEY `idx_expires` (`expires_at`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录会话';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_SHOPS}` (
          `id` int unsigned NOT NULL AUTO_INCREMENT,
          `user_id` int unsigned NOT NULL,
          `wb_api_token` text NOT NULL COMMENT 'WB API Token',
          `seller_sid` varchar(128) DEFAULT NULL COMMENT 'seller-info sid',
          `shop_name` varchar(512) DEFAULT NULL COMMENT '店铺名/商标等',
          `seller_info_json` mediumtext COMMENT 'seller-info 完整 JSON',
          `seller_users_json` mediumtext COMMENT 'WB 用户列表 API 快照 JSON',
          `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`id`),
          KEY `idx_user_shop` (`user_id`),
          KEY `idx_sid` (`seller_sid`(64))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户关联WB店铺';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_SHOP_WAREHOUSES}` (
          `id` bigint unsigned NOT NULL AUTO_INCREMENT,
          `user_id` int unsigned NOT NULL,
          `seller_sid` varchar(128) NOT NULL,
          `warehouse_id` bigint NOT NULL,
          `warehouse_name` varchar(512) DEFAULT NULL,
          `warehouse_payload_json` mediumtext COMMENT 'WB 仓库原始 JSON',
          `synced_at` datetime DEFAULT CURRENT_TIMESTAMP,
          `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`id`),
          UNIQUE KEY `uk_user_sid_wid` (`user_id`,`seller_sid`,`warehouse_id`),
          KEY `idx_user_sid` (`user_id`,`seller_sid`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户店铺仓库缓存';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_SEERFAR_PREFS}` (
          `user_id` int unsigned NOT NULL,
          `login_name` varchar(255) DEFAULT NULL COMMENT 'Seerfar 登录名（邮箱或手机）',
          `password_plain` mediumtext COMMENT 'Seerfar 登录密码（明文，与 wb_user_shops.wb_api_token 同级敏感）',
          `bearer_token` mediumtext COMMENT 'Seerfar Bearer Token',
          `visitor_id` varchar(512) DEFAULT NULL COMMENT '可选请求头 visitorId',
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`user_id`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='选品市场-第三方选品 Seerfar 凭据';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_USER_COOKIES}` (
          `user_id` int unsigned NOT NULL,
          `cookie_text` mediumtext NOT NULL COMMENT 'WB www 域 Cookie 头（不含 Cookie: 前缀）',
          `source` varchar(32) NOT NULL DEFAULT 'desktop_push' COMMENT '来源：desktop_push / manual',
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`user_id`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='按用户存放的 WB 采集 Cookie';
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{_BOOKMARKS}` (
          `id` int unsigned NOT NULL AUTO_INCREMENT,
          `user_id` int unsigned NOT NULL,
          `title` varchar(512) DEFAULT NULL,
          `url` varchar(2048) NOT NULL,
          `sort_order` int NOT NULL DEFAULT 0,
          `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
          `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (`id`),
          KEY `idx_user_sort` (`user_id`, `sort_order`),
          KEY `idx_user_url` (`user_id`, `url`(255))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='桌面浏览器收藏夹（按用户）';
        """
    )
    conn.commit()
    cur.close()
    _migrate_auth_columns(conn)


# ─────────────────────────── 用户 Cookie（桌面同步推送，Web 采集使用）─────────────────
def upsert_user_wb_cookie(user_id: int, cookie_text: str, source: str = "desktop_push") -> tuple[bool, str]:
    """写入或覆盖某用户的 WB www 域 Cookie；空字符串视为清除。"""
    s = (cookie_text or "").strip()
    src = (source or "desktop_push").strip()[:32] or "desktop_push"
    conn = _get_conn()
    if conn is None:
        return False, "数据库不可用"
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            if not s:
                cur.execute(
                    f"DELETE FROM `{_USER_COOKIES}` WHERE `user_id`=%s",
                    (int(user_id),),
                )
            else:
                cur.execute(
                    f"""
                    INSERT INTO `{_USER_COOKIES}` (`user_id`,`cookie_text`,`source`)
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE `cookie_text`=VALUES(`cookie_text`),
                                            `source`=VALUES(`source`)
                    """,
                    (int(user_id), s, src),
                )
        conn.commit()
        return True, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_user_wb_cookie(user_id: int) -> str:
    """返回当前用户的 Cookie 头（不含前缀）；无则空串。"""
    conn = _get_conn()
    if conn is None:
        return ""
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `cookie_text` FROM `{_USER_COOKIES}` WHERE `user_id`=%s",
                (int(user_id),),
            )
            row = cur.fetchone()
        if not row or row[0] is None:
            return ""
        return str(row[0])
    except Exception as e:
        print(f"[wb_auth_db] get_user_wb_cookie: {e}", flush=True)
        return ""
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_user_wb_cookie_meta(user_id: int) -> dict:
    """返回当前用户 Cookie 元信息：has/length/source/updated_at。"""
    out = {"has": False, "length": 0, "source": "", "updated_at": ""}
    conn = _get_conn()
    if conn is None:
        return out
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `cookie_text`,`source`,`updated_at` FROM `{_USER_COOKIES}` WHERE `user_id`=%s",
                (int(user_id),),
            )
            row = cur.fetchone()
        if not row:
            return out
        ck = str(row[0] or "")
        out["has"] = bool(ck.strip())
        out["length"] = len(ck)
        out["source"] = str(row[1] or "")
        ts = row[2]
        out["updated_at"] = ts.isoformat() if hasattr(ts, "isoformat") else (str(ts) if ts else "")
        return out
    except Exception as e:
        print(f"[wb_auth_db] get_user_wb_cookie_meta: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ─────────────────────────── 收藏夹（桌面顶部「收藏夹」按钮）────────────────────────────
def list_user_bookmarks(user_id: int) -> list[dict]:
    """按 sort_order, id 升序返回当前用户全部收藏。"""
    conn = _get_conn()
    if conn is None:
        return []
    try:
        init_auth_tables(conn)
        cur = conn.cursor()
        try:
            cur.execute(
                f"SELECT `id`,`title`,`url`,`sort_order`,`created_at` "
                f"FROM `{_BOOKMARKS}` WHERE `user_id`=%s "
                f"ORDER BY `sort_order` ASC, `id` ASC",
                (int(user_id),),
            )
            rows = cur.fetchall() or []
        finally:
            cur.close()
        out = []
        for r in rows:
            out.append({
                "id": int(r[0]),
                "title": (r[1] or "") if r[1] is not None else "",
                "url": r[2] or "",
                "sort_order": int(r[3] or 0),
                "created_at": str(r[4]) if r[4] is not None else "",
            })
        return out
    except Exception as e:
        print(f"[wb_auth_db] list_user_bookmarks: {e}", flush=True)
        return []


def add_user_bookmark(user_id: int, url: str, title: str | None = None) -> tuple[bool, str, int]:
    """新增收藏；返回 (ok, message, new_id)。
    URL 完全相同（同用户）时去重，返回已有 id。"""
    u = (url or "").strip()
    if not u:
        return False, "URL 不能为空", 0
    if len(u) > 2048:
        return False, "URL 过长", 0
    t = (title or "").strip()
    if len(t) > 512:
        t = t[:512]
    conn = _get_conn()
    if conn is None:
        return False, "数据库不可用", 0
    try:
        init_auth_tables(conn)
        cur = conn.cursor()
        try:
            # 同用户 + 同 URL 去重
            cur.execute(
                f"SELECT `id` FROM `{_BOOKMARKS}` WHERE `user_id`=%s AND `url`=%s LIMIT 1",
                (int(user_id), u),
            )
            row = cur.fetchone()
            if row:
                # 仅更新标题
                if t:
                    cur.execute(
                        f"UPDATE `{_BOOKMARKS}` SET `title`=%s WHERE `id`=%s",
                        (t, int(row[0])),
                    )
                    conn.commit()
                return True, "已存在，已更新标题" if t else "已存在", int(row[0])
            # sort_order 取 max+1
            cur.execute(
                f"SELECT COALESCE(MAX(`sort_order`),0)+1 FROM `{_BOOKMARKS}` WHERE `user_id`=%s",
                (int(user_id),),
            )
            so_row = cur.fetchone()
            so = int(so_row[0]) if so_row and so_row[0] is not None else 1
            cur.execute(
                f"INSERT INTO `{_BOOKMARKS}` (`user_id`,`title`,`url`,`sort_order`) VALUES (%s,%s,%s,%s)",
                (int(user_id), t or None, u, so),
            )
            new_id = int(cur.lastrowid or 0)
            conn.commit()
            return True, "", new_id
        finally:
            cur.close()
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[wb_auth_db] add_user_bookmark: {e}", flush=True)
        return False, f"写入失败：{e}", 0


def update_user_bookmark(
    user_id: int,
    bookmark_id: int,
    *,
    title: str | None = None,
    url: str | None = None,
) -> tuple[bool, str]:
    """部分更新当前用户的某条收藏；title/url 任一为 None 表示该字段不变。
    URL 写入前去重检查：若同 user_id 下别的行已是该 URL，拒绝（避免破坏唯一语义）。"""
    if title is None and url is None:
        return True, ""
    sets: list[str] = []
    args: list = []
    new_url: str | None = None
    if url is not None:
        u = (url or "").strip()
        if not u:
            return False, "URL 不能为空"
        if len(u) > 2048:
            return False, "URL 过长"
        new_url = u
        sets.append("`url`=%s")
        args.append(u)
    new_title: str | None = None
    if title is not None:
        t = (title or "").strip()
        if len(t) > 512:
            t = t[:512]
        new_title = t
        sets.append("`title`=%s")
        args.append(t or None)
    conn = _get_conn()
    if conn is None:
        return False, "数据库不可用"
    try:
        init_auth_tables(conn)
        cur = conn.cursor()
        try:
            if new_url is not None:
                cur.execute(
                    f"SELECT `id` FROM `{_BOOKMARKS}` WHERE `user_id`=%s AND `url`=%s AND `id`<>%s LIMIT 1",
                    (int(user_id), new_url, int(bookmark_id)),
                )
                if cur.fetchone():
                    return False, "已存在另一条相同 URL 的收藏，拒绝改重"
            args.extend([int(bookmark_id), int(user_id)])
            sql = f"UPDATE `{_BOOKMARKS}` SET {', '.join(sets)} WHERE `id`=%s AND `user_id`=%s"
            cur.execute(sql, tuple(args))
            n = int(cur.rowcount or 0)
            conn.commit()
        finally:
            cur.close()
        # rowcount=0 时区分两种情况：行不存在 / 值未变（MySQL 默认相同值不计为 affected）
        if n <= 0:
            cur2 = conn.cursor()
            try:
                cur2.execute(
                    f"SELECT 1 FROM `{_BOOKMARKS}` WHERE `id`=%s AND `user_id`=%s LIMIT 1",
                    (int(bookmark_id), int(user_id)),
                )
                exists = cur2.fetchone() is not None
            finally:
                cur2.close()
            if not exists:
                return False, "未找到该收藏（或不属于当前账号）"
        return True, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[wb_auth_db] update_user_bookmark: {e}", flush=True)
        return False, f"更新失败：{e}"


def delete_user_bookmark(user_id: int, bookmark_id: int) -> tuple[bool, str]:
    conn = _get_conn()
    if conn is None:
        return False, "数据库不可用"
    try:
        init_auth_tables(conn)
        cur = conn.cursor()
        try:
            cur.execute(
                f"DELETE FROM `{_BOOKMARKS}` WHERE `id`=%s AND `user_id`=%s",
                (int(bookmark_id), int(user_id)),
            )
            n = int(cur.rowcount or 0)
            conn.commit()
        finally:
            cur.close()
        if n <= 0:
            return False, "未找到该收藏（或不属于当前账号）"
        return True, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[wb_auth_db] delete_user_bookmark: {e}", flush=True)
        return False, f"删除失败：{e}"


def _hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return salt.hex() + ":" + dk.hex()


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, hash_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
        return dk.hex() == hash_hex
    except Exception:
        return False


def register_user(username: str, password: str, email: str | None = None, display_name: str | None = None) -> tuple[bool, str, int | None]:
    """
    注册新用户。
    返回 (成功, 消息, user_id)。
    """
    u = (username or "").strip()
    if not _USERNAME_RE.match(u):
        return False, "用户名须 3～32 位，仅字母数字下划线或中文", None
    if len(password or "") < 6:
        return False, "密码至少 6 位", None

    conn = _get_conn()
    if not conn:
        return False, "数据库未配置或连接失败", None
    try:
        init_auth_tables(conn)
        ph = _hash_password(password)
        em = (email or "").strip() or None
        dn = (display_name or "").strip() or None
        if dn and len(dn) > 100:
            dn = dn[:100]
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO `{_USERS}` (`username`, `password_hash`, `email`, `display_name`) VALUES (%s,%s,%s,%s)",
                (u, ph, em, dn),
            )
            uid = cur.lastrowid
        conn.commit()
        return True, "注册成功", int(uid)
    except Exception as e:
        err = str(e)
        if "Duplicate" in err or "1062" in err:
            return False, "用户名已存在", None
        print(f"[wb_auth_db] register_user: {e}", flush=True)
        return False, f"注册失败: {e}", None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def login_user(username: str, password: str, session_days: int = 7) -> tuple[bool, str, dict | None, str | None]:
    """
    校验密码并创建会话。
    返回 (成功, 消息, user公开信息dict, session_token)。
    user dict: id, username, email, display_name
    """
    u = (username or "").strip()
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置或连接失败", None, None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `id`,`username`,`password_hash`,`email`,`display_name` FROM `{_USERS}` WHERE `username`=%s LIMIT 1",
                (u,),
            )
            row = cur.fetchone()
        if not row or not _verify_password(password, row[2]):
            return False, "用户名或密码错误", None, None

        uid = int(row[0])
        token = secrets.token_urlsafe(48)[:64]
        exp = datetime.datetime.now() + datetime.timedelta(days=max(1, min(30, session_days)))

        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO `{_SESSIONS}` (`token`, `user_id`, `expires_at`) VALUES (%s,%s,%s)",
                (token, uid, exp),
            )
        conn.commit()

        user = {
            "id": uid,
            "username": row[1],
            "email": row[3],
            "display_name": row[4],
        }
        return True, "登录成功", user, token
    except Exception as e:
        print(f"[wb_auth_db] login_user: {e}", flush=True)
        return False, f"登录失败: {e}", None, None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def logout_session(token: str) -> bool:
    if not (token or "").strip():
        return False
    conn = _get_conn()
    if not conn:
        return False
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{_SESSIONS}` WHERE `token`=%s", (token.strip(),))
            n = cur.rowcount
        conn.commit()
        return n > 0
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


class _DbError:
    """哨兵：数据库连接不可用（区别于 session 无效）。"""
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance


DB_ERROR = _DbError()
"""get_user_by_session_safe 返回此值表示 DB 暂时不可用，非 session 无效。"""


def get_user_by_session(token: str) -> dict | None:
    """有效会话则返回 user 信息 dict，否则 None。含 profile（扩展资料 JSON）。"""
    result = get_user_by_session_safe(token)
    if result is DB_ERROR:
        return None
    return result  # type: ignore[return-value]


def get_user_by_id_safe(user_id: int):
    """
    按 id 读取用户 dict。常用于超管 impersonate 场景（已知目标 uid）。
    返回结构与 get_user_by_session_safe 一致；不存在返回 None；DB 异常返回 DB_ERROR。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    if uid <= 0:
        return None
    conn = _get_conn()
    if not conn:
        return DB_ERROR
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id`, `username`, `email`, `display_name`, `profile_json`
                FROM `{_USERS}` WHERE `id`=%s LIMIT 1
                """,
                (uid,),
            )
            row = cur.fetchone()
        if not row:
            return None
        profile: dict = {}
        if len(row) > 4 and row[4]:
            try:
                p = json.loads(row[4]) if isinstance(row[4], str) else {}
                if isinstance(p, dict):
                    profile = p
            except (json.JSONDecodeError, TypeError):
                profile = {}
        return {
            "id": int(row[0]),
            "username": row[1],
            "email": row[2],
            "display_name": row[3],
            "profile": profile,
        }
    except Exception as e:
        print(f"[wb_auth_db] get_user_by_id_safe: {e}", flush=True)
        return DB_ERROR
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_all_users() -> list[dict]:
    """
    返回所有用户（仅公开字段 + 店铺数量）。超管多租户管理用。
    不返回 password_hash / profile 等敏感字段。
    """
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT u.`id`, u.`username`, u.`email`, u.`display_name`,
                       u.`created_at`, u.`updated_at`,
                       (SELECT COUNT(*) FROM `{_SHOPS}` s WHERE s.`user_id`=u.`id`) AS shop_count
                FROM `{_USERS}` u
                ORDER BY u.`id` ASC
                """
            )
            rows = cur.fetchall() or []

        def _dt(v):
            if v is None:
                return ""
            return v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else str(v)

        return [
            {
                "id": int(r[0]),
                "username": r[1],
                "email": r[2],
                "display_name": r[3],
                "created_at": _dt(r[4]),
                "updated_at": _dt(r[5]),
                "shop_count": int(r[6] or 0),
            }
            for r in rows
        ]
    except Exception as e:
        print(f"[wb_auth_db] list_all_users: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_all_shops() -> list[dict]:
    """
    跨用户列出所有 WB 店铺。带 owner_user_id / owner_username。超管用。
    """
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT s.`id`, s.`seller_sid`, s.`shop_name`, s.`created_at`, s.`updated_at`,
                       CHAR_LENGTH(s.`wb_api_token`) AS tok_len,
                       RIGHT(s.`wb_api_token`, 4) AS tok_tail,
                       s.`seller_info_json`,
                       s.`user_id`, u.`username`
                FROM `{_SHOPS}` s
                JOIN `{_USERS}` u ON u.`id` = s.`user_id`
                ORDER BY s.`user_id` ASC, s.`id` DESC
                """
            )
            rows = cur.fetchall() or []

        def _dt(v):
            if v is None:
                return ""
            return v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else str(v)

        out: list[dict] = []
        for r in rows:
            ln = int(r[5] or 0)
            tail = (r[6] or "") if len(r) > 6 else ""
            jraw = r[7] if len(r) > 7 else None
            disp_name = r[2]
            if (not disp_name or not str(disp_name).strip()) and jraw:
                try:
                    jd = json.loads(jraw) if isinstance(jraw, str) else {}
                    if isinstance(jd, dict):
                        disp_name = jd.get("tradeMark") or jd.get("name") or jd.get("corName") or disp_name
                except (json.JSONDecodeError, TypeError):
                    pass
            reg_co = registered_company_from_seller_info_json(jraw)
            out.append(
                {
                    "id": int(r[0]),
                    "seller_sid": r[1],
                    "shop_name": disp_name or "—",
                    "seller_registered_name": reg_co or "—",
                    "created_at": _dt(r[3]),
                    "updated_at": _dt(r[4]),
                    "token_hint": ("…" + tail) if tail else (f"({ln} 字符)" if ln else ""),
                    "owner_user_id": int(r[8]),
                    "owner_username": r[9],
                }
            )
        return out
    except Exception as e:
        print(f"[wb_auth_db] list_all_shops: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_user_by_session_safe(token: str):
    """
    有效会话返回 user dict；session 无效返回 None；DB 不可用返回 DB_ERROR。
    调用方可区分"真正未登录"与"数据库暂时故障"，避免因 DB 抖动误判为退出登录。
    """
    t = (token or "").strip()
    if not t:
        return None
    conn = _get_conn()
    if not conn:
        return DB_ERROR
    try:
        init_auth_tables(conn)
        now = datetime.datetime.now()
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT u.`id`, u.`username`, u.`email`, u.`display_name`, u.`profile_json`
                FROM `{_SESSIONS}` s
                JOIN `{_USERS}` u ON u.`id` = s.`user_id`
                WHERE s.`token`=%s AND s.`expires_at` > %s
                LIMIT 1
                """,
                (t, now),
            )
            row = cur.fetchone()
        if not row:
            return None
        profile: dict = {}
        if len(row) > 4 and row[4]:
            try:
                p = json.loads(row[4]) if isinstance(row[4], str) else {}
                if isinstance(p, dict):
                    profile = p
            except (json.JSONDecodeError, TypeError):
                profile = {}
        return {
            "id": int(row[0]),
            "username": row[1],
            "email": row[2],
            "display_name": row[3],
            "profile": profile,
        }
    except Exception as e:
        print(f"[wb_auth_db] get_user_by_session: {e}", flush=True)
        return DB_ERROR
    finally:
        try:
            conn.close()
        except Exception:
            pass


def merge_user_profile_json(user_id: int, patch: dict | None) -> tuple[bool, str]:
    """
    合并写入 wb_users.profile_json（与 email/display_name 并列的扩展字段）。
    patch 为 dict，浅层合并到已有 JSON 对象。
    """
    if not isinstance(patch, dict) or not patch:
        return False, "merge 须为非空对象"
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "用户无效"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(f"SELECT `profile_json` FROM `{_USERS}` WHERE `id`=%s LIMIT 1", (uid,))
            row = cur.fetchone()
            if not row:
                return False, "用户不存在"
            base: dict = {}
            raw = row[0]
            if raw:
                try:
                    o = json.loads(raw) if isinstance(raw, str) else {}
                    if isinstance(o, dict):
                        base = o
                except (json.JSONDecodeError, TypeError):
                    base = {}
            base.update(patch)
            newj = _json_for_mtext(base)
            if newj is None:
                return False, "profile 序列化失败"
            cur.execute(
                f"UPDATE `{_USERS}` SET `profile_json`=%s, `updated_at`=CURRENT_TIMESTAMP WHERE `id`=%s",
                (newj, uid),
            )
        conn.commit()
        return True, "用户资料已保存"
    except Exception as e:
        print(f"[wb_auth_db] merge_user_profile_json: {e}", flush=True)
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_user_id_by_username(username: str) -> int | None:
    """按登录名查询 wb_users.id；无则 None。"""
    u = (username or "").strip()
    if not u:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(f"SELECT `id` FROM `{_USERS}` WHERE `username`=%s LIMIT 1", (u,))
            row = cur.fetchone()
        if row and row[0] is not None:
            return int(row[0])
        return None
    except Exception as e:
        print(f"[wb_auth_db] get_user_id_by_username: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def find_user_id_by_wb_api_token(wb_api_token: str) -> int | None:
    """已绑定店铺中是否存在完全相同 Token 的行，有则返回其 user_id（与网页同一账号）。"""
    tok = (wb_api_token or "").strip()
    if not tok:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `user_id` FROM `{_SHOPS}` WHERE `wb_api_token`=%s LIMIT 1",
                (tok,),
            )
            row = cur.fetchone()
        if row and row[0] is not None:
            return int(row[0])
        return None
    except Exception as e:
        print(f"[wb_auth_db] find_user_id_by_wb_api_token: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def find_user_id_by_seller_sid(seller_sid: str) -> int | None:
    """按店铺 sid 查已绑定行，返回 user_id（密钥轮换后仍可对齐网页账号）。"""
    want = (seller_sid or "").strip()[:128]
    if not want:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `user_id` FROM `{_SHOPS}` WHERE `seller_sid`=%s LIMIT 1",
                (want,),
            )
            row = cur.fetchone()
        if row and row[0] is not None:
            return int(row[0])
        return None
    except Exception as e:
        print(f"[wb_auth_db] find_user_id_by_seller_sid: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def resolve_wb_sync_user_only_user_id() -> int | None:
    """若 wb_users 仅一条记录，视为单机单账号，返回该 id。"""
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(f"SELECT `id` FROM `{_USERS}` ORDER BY `id` ASC LIMIT 2")
            rows = cur.fetchall() or []
        if len(rows) == 1:
            return int(rows[0][0])
        return None
    except Exception as e:
        print(f"[wb_auth_db] resolve_wb_sync_user_only_user_id: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def resolve_wb_sync_user_id() -> int | None:
    """
    桌面端与网页「我的店铺」同步时使用的用户 id。
    顺序：wb_sync_user_id → wb_sync_username → 与 wb_config 当前 api_token 相同的店铺行
         → wb_users 仅 1 条时取该用户。
    """
    cfg = load_config()
    v = cfg.get("wb_sync_user_id")
    if v is not None and str(v).strip() != "":
        try:
            return int(v)
        except (TypeError, ValueError):
            pass
    un = (cfg.get("wb_sync_username") or "").strip()
    if un:
        uid = get_user_id_by_username(un)
        if uid is not None:
            return uid
    tok = (get_api_token() or "").strip()
    if tok:
        uid = find_user_id_by_wb_api_token(tok)
        if uid is not None:
            return uid
    return resolve_wb_sync_user_only_user_id()


def resolve_wb_sync_user_id_for_persist(
    wb_api_token: str,
    seller_info: dict | None = None,
) -> int | None:
    """
    保存 seller-info / 用户列表到库时解析用户。
    在 resolve_wb_sync_user_id 基础上：用本次请求的 Token 再匹配；仍未知则用 seller_info.sid 匹配已有店铺。
    """
    uid = resolve_wb_sync_user_id()
    if uid is not None:
        return uid
    tok = (wb_api_token or "").strip()
    if tok:
        uid = find_user_id_by_wb_api_token(tok)
        if uid is not None:
            return uid
    if isinstance(seller_info, dict):
        sid = seller_info.get("sid") or seller_info.get("SID")
        if sid is not None:
            uid = find_user_id_by_seller_sid(str(sid))
            if uid is not None:
                return uid
    return resolve_wb_sync_user_only_user_id()


def user_has_shop_sid(user_id: int, seller_sid: str) -> bool:
    """当前用户是否已绑定该 seller sid（发布前校验）。"""
    want = (seller_sid or "").strip()
    if not want:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    for s in list_user_shops(uid):
        got = (s.get("seller_sid") or "")
        if str(got).strip() == want:
            return True
    return False


def add_user_shop(
    user_id: int,
    wb_api_token: str,
    seller_info: dict | None = None,
    seller_users: dict | None = None,
) -> tuple[bool, str, int | None]:
    """
    为用户绑定一个 WB 店铺（写入 Token + seller-info 快照；可选 seller_users 快照）。
    seller_users 为 get_seller_users 返回的 data（含 users、total）；传 None 表示不修改该列。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "用户无效", None
    tok = (wb_api_token or "").strip()
    if not tok:
        return False, "WB Token 为空", None

    sid = None
    name = None
    if isinstance(seller_info, dict):
        sid = seller_info.get("sid") or seller_info.get("SID")
        if sid is not None:
            sid = str(sid)[:128]
        name = seller_info.get("tradeMark") or seller_info.get("name") or seller_info.get("corName")
        if name is not None:
            name = str(name)[:512]

    j = _json_for_mtext(seller_info) if seller_info is not None else None
    suj = _json_for_mtext(seller_users) if seller_users is not None else None

    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败", None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            # 1）同一用户 + 完全相同 Token → 视为同一店铺，只更新快照（一个 key 一间店）
            cur.execute(
                f"SELECT `id` FROM `{_SHOPS}` WHERE `user_id`=%s AND `wb_api_token`=%s LIMIT 1",
                (uid, tok),
            )
            ex_tok = cur.fetchone()
            if ex_tok:
                eid = int(ex_tok[0])
                if suj is not None:
                    cur.execute(
                        f"""
                        UPDATE `{_SHOPS}` SET `seller_sid`=%s, `shop_name`=%s, `seller_info_json`=%s,
                        `seller_users_json`=%s, `updated_at`=CURRENT_TIMESTAMP
                        WHERE `id`=%s
                        """,
                        (sid, name, j, suj, eid),
                    )
                else:
                    cur.execute(
                        f"""
                        UPDATE `{_SHOPS}` SET `seller_sid`=%s, `shop_name`=%s, `seller_info_json`=%s, `updated_at`=CURRENT_TIMESTAMP
                        WHERE `id`=%s
                        """,
                        (sid, name, j, eid),
                    )
                conn.commit()
                return True, "店铺信息已更新（同一密钥）", eid

            # 2）同一用户 + 同一 seller_sid（且 sid 非空）→ 更新 Token 与快照
            if sid:
                cur.execute(
                    f"SELECT `id` FROM `{_SHOPS}` WHERE `user_id`=%s AND `seller_sid`=%s LIMIT 1",
                    (uid, sid),
                )
                ex = cur.fetchone()
                if ex:
                    eid = int(ex[0])
                    if suj is not None:
                        cur.execute(
                            f"""
                            UPDATE `{_SHOPS}` SET `wb_api_token`=%s, `shop_name`=%s, `seller_info_json`=%s,
                            `seller_users_json`=%s, `updated_at`=CURRENT_TIMESTAMP
                            WHERE `id`=%s
                            """,
                            (tok, name, j, suj, eid),
                        )
                    else:
                        cur.execute(
                            f"""
                            UPDATE `{_SHOPS}` SET `wb_api_token`=%s, `shop_name`=%s, `seller_info_json`=%s, `updated_at`=CURRENT_TIMESTAMP
                            WHERE `id`=%s
                            """,
                            (tok, name, j, eid),
                        )
                    conn.commit()
                    return True, "店铺已更新", eid

            if suj is not None:
                cur.execute(
                    f"""
                    INSERT INTO `{_SHOPS}` (`user_id`, `wb_api_token`, `seller_sid`, `shop_name`, `seller_info_json`, `seller_users_json`)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    """,
                    (uid, tok, sid, name, j, suj),
                )
            else:
                cur.execute(
                    f"""
                    INSERT INTO `{_SHOPS}` (`user_id`, `wb_api_token`, `seller_sid`, `shop_name`, `seller_info_json`)
                    VALUES (%s,%s,%s,%s,%s)
                    """,
                    (uid, tok, sid, name, j),
                )
            new_id = cur.lastrowid
        conn.commit()
        return True, "店铺已保存", int(new_id)
    except Exception as e:
        print(f"[wb_auth_db] add_user_shop: {e}", flush=True)
        return False, str(e), None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_user_shop_seller_users_json(
    user_id: int, wb_api_token: str, users_payload: dict | None
) -> tuple[bool, str]:
    """
    仅更新 wb_user_shops.seller_users_json（须已存在该 user_id + Token 行）。
    users_payload 一般为 { users: [...], total: N }。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "用户无效"
    tok = (wb_api_token or "").strip()
    if not tok:
        return False, "WB Token 为空"
    suj = _json_for_mtext(users_payload if isinstance(users_payload, dict) else {})
    if suj is None:
        suj = "{}"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{_SHOPS}` SET `seller_users_json`=%s, `updated_at`=CURRENT_TIMESTAMP
                WHERE `user_id`=%s AND `wb_api_token`=%s
                """,
                (suj, uid, tok),
            )
            n = cur.rowcount
        conn.commit()
        if n <= 0:
            return False, "未找到该 Token 的店铺记录，请先加载卖家信息或添加店铺"
        return True, "WB 用户列表已写入数据库"
    except Exception as e:
        print(f"[wb_auth_db] update_user_shop_seller_users_json: {e}", flush=True)
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def registered_company_from_seller_info_json(jraw) -> str:
    """
    从 seller-info 快照 JSON 中取注册主体名称（WB 文档字段 name，非法人场景亦可能为 ИП 全称）。
    """
    if not jraw:
        return ""
    try:
        jd = json.loads(jraw) if isinstance(jraw, str) else {}
        if not isinstance(jd, dict):
            return ""
        v = jd.get("name")
        if v is None or (isinstance(v, str) and not v.strip()):
            v = jd.get("corName")
        if v is None:
            return ""
        s = str(v).strip()
        return s[:512] if s else ""
    except (json.JSONDecodeError, TypeError):
        return ""


def list_user_shops(user_id: int) -> list[dict]:
    """列出用户的店铺（不含完整 Token，仅尾部掩码）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id`, `seller_sid`, `shop_name`, `created_at`, `updated_at`,
                       CHAR_LENGTH(`wb_api_token`) AS tok_len,
                       RIGHT(`wb_api_token`, 4) AS tok_tail,
                       `seller_info_json`
                FROM `{_SHOPS}`
                WHERE `user_id`=%s
                ORDER BY `id` DESC
                """,
                (uid,),
            )
            rows = cur.fetchall() or []

        def _dt(v):
            if v is None:
                return ""
            return v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else str(v)

        out: list[dict] = []
        for r in rows:
            # id, seller_sid, shop_name, created_at, updated_at, tok_len, tok_tail, seller_info_json
            ln = int(r[5] or 0)
            tail = (r[6] or "") if len(r) > 6 else ""
            jraw = r[7] if len(r) > 7 else None
            disp_name = r[2]
            if (not disp_name or not str(disp_name).strip()) and jraw:
                try:
                    jd = json.loads(jraw) if isinstance(jraw, str) else {}
                    if isinstance(jd, dict):
                        disp_name = jd.get("tradeMark") or jd.get("name") or jd.get("corName") or disp_name
                except (json.JSONDecodeError, TypeError):
                    pass
            reg_co = registered_company_from_seller_info_json(jraw)
            out.append(
                {
                    "id": int(r[0]),
                    "seller_sid": r[1],
                    "shop_name": disp_name or "—",
                    "seller_registered_name": reg_co or "—",
                    "created_at": _dt(r[3]),
                    "updated_at": _dt(r[4]),
                    "token_hint": ("…" + tail) if tail else (f"({ln} 字符)" if ln else ""),
                }
            )
        return out
    except Exception as e:
        print(f"[wb_auth_db] list_user_shops: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def replace_user_shop_warehouses(
    user_id: int, seller_sid: str, warehouses: list[dict] | None
) -> tuple[bool, str, int]:
    """覆盖写入某店铺仓库缓存（按 user_id + seller_sid）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "用户无效", 0
    sid = (seller_sid or "").strip()[:128]
    if not sid:
        return False, "seller_sid 不能为空", 0
    arr = warehouses if isinstance(warehouses, list) else []
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败", 0
    try:
        init_auth_tables(conn)
        rows: list[tuple] = []
        for w in arr:
            if not isinstance(w, dict):
                continue
            wid_raw = w.get("id")
            try:
                wid = int(wid_raw)
            except (TypeError, ValueError):
                continue
            if wid <= 0:
                continue
            wname = (str(w.get("name") or "").strip()[:512]) or None
            wj = _json_for_mtext(w)
            rows.append((uid, sid, wid, wname, wj))
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{_SHOP_WAREHOUSES}` WHERE `user_id`=%s AND `seller_sid`=%s",
                (uid, sid),
            )
            if rows:
                cur.executemany(
                    f"""
                    INSERT INTO `{_SHOP_WAREHOUSES}`
                    (`user_id`,`seller_sid`,`warehouse_id`,`warehouse_name`,`warehouse_payload_json`,`synced_at`)
                    VALUES (%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)
                    """,
                    rows,
                )
        conn.commit()
        return True, "仓库缓存已更新", len(rows)
    except Exception as e:
        print(f"[wb_auth_db] replace_user_shop_warehouses: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_user_shop_warehouses(user_id: int, seller_sid: str) -> list[dict]:
    """读取某店铺仓库缓存。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    sid = (seller_sid or "").strip()[:128]
    if not sid:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `warehouse_id`,`warehouse_name`,`warehouse_payload_json`,`synced_at`
                FROM `{_SHOP_WAREHOUSES}`
                WHERE `user_id`=%s AND `seller_sid`=%s
                ORDER BY `warehouse_id` ASC
                """,
                (uid, sid),
            )
            rows = cur.fetchall() or []
        out: list[dict] = []
        for r in rows:
            wid = int(r[0])
            nm = (str(r[1] or "").strip()) if len(r) > 1 else ""
            raw = r[2] if len(r) > 2 else None
            synced = r[3] if len(r) > 3 else None
            payload = None
            if isinstance(raw, str) and raw.strip():
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    payload = None
            rec = {"id": wid, "name": nm or f"仓库 {wid}"}
            if isinstance(payload, dict):
                for k, v in payload.items():
                    if k in ("id", "name"):
                        continue
                    rec[k] = v
            if synced is not None:
                rec["synced_at"] = (
                    synced.strftime("%Y-%m-%d %H:%M:%S")
                    if hasattr(synced, "strftime")
                    else str(synced)
                )
            out.append(rec)
        return out
    except Exception as e:
        print(f"[wb_auth_db] list_user_shop_warehouses: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_shop_db_id_for_user_sid(user_id: int, seller_sid: str) -> int | None:
    """
    当前用户在 wb_user_shops 中、与 seller_sid 匹配的主键 id（用于卖家编码前缀）。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    want = (seller_sid or "").strip()
    if not want:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `id` FROM `{_SHOPS}` WHERE `user_id`=%s AND `seller_sid`=%s LIMIT 1",
                (uid, want),
            )
            r = cur.fetchone()
        if not r or r[0] is None:
            return None
        return int(r[0])
    except Exception as e:
        print(f"[wb_auth_db] get_shop_db_id_for_user_sid: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_wb_api_token_for_shop(user_id: int, seller_sid: str) -> str | None:
    """
    按绑定店铺 seller_sid 取该用户绑定的 WB API Token（仅服务端使用）。
    用于发布到对应卖家店铺（Content API）。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    want = (seller_sid or "").strip()
    if not want:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `wb_api_token` FROM `{_SHOPS}`
                WHERE `user_id`=%s AND `seller_sid`=%s AND CHAR_LENGTH(TRIM(`wb_api_token`))>0
                ORDER BY `id` DESC
                LIMIT 1
                """,
                (uid, want),
            )
            row = cur.fetchone()
        if not row or not row[0]:
            return None
        return str(row[0]).strip() or None
    except Exception as e:
        print(f"[wb_auth_db] get_wb_api_token_for_shop: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_any_wb_api_token(user_id: int) -> str | None:
    """
    取该用户任意一条已绑定店铺的完整 Content API Token（仅服务端使用，勿返回给前端）。
    用于拉取类目树 object/all、charcs 等。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `wb_api_token` FROM `{_SHOPS}`
                WHERE `user_id`=%s AND CHAR_LENGTH(TRIM(`wb_api_token`))>0
                ORDER BY `id` DESC
                LIMIT 1
                """,
                (uid,),
            )
            row = cur.fetchone()
        if not row or not row[0]:
            return None
        return str(row[0]).strip() or None
    except Exception as e:
        print(f"[wb_auth_db] get_any_wb_api_token: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_seerfar_credentials(user_id: int) -> dict[str, str] | None:
    """
    返回当前用户已保存的 Seerfar 凭据（明文）。
    仅供已登录会话通过 API 取回以填充前端；勿写入日志。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `login_name`, `password_plain`, `bearer_token`, `visitor_id`
                FROM `{_SEERFAR_PREFS}` WHERE `user_id`=%s LIMIT 1
                """,
                (uid,),
            )
            row = cur.fetchone()
        if not row:
            return {
                "login_name": "",
                "password_plain": "",
                "bearer_token": "",
                "visitor_id": "",
            }
        return {
            "login_name": str(row[0] or "").strip(),
            "password_plain": str(row[1] or ""),
            "bearer_token": str(row[2] or "").strip(),
            "visitor_id": str(row[3] or "").strip(),
        }
    except Exception as e:
        print(f"[wb_auth_db] get_seerfar_credentials: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_seerfar_credentials(
    user_id: int,
    login_name: str,
    password_plain: str,
    bearer_token: str,
    visitor_id: str,
) -> tuple[bool, str]:
    """整行覆盖写入（与前端表单一致）。password_plain 允许为空字符串（清空）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "无效 user_id"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    ln = (login_name or "").strip()
    pw = password_plain if password_plain is not None else ""
    bt = (bearer_token or "").strip()
    vid = (visitor_id or "").strip()
    try:
        init_auth_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{_SEERFAR_PREFS}`
                  (`user_id`, `login_name`, `password_plain`, `bearer_token`, `visitor_id`)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                  `login_name` = VALUES(`login_name`),
                  `password_plain` = VALUES(`password_plain`),
                  `bearer_token` = VALUES(`bearer_token`),
                  `visitor_id` = VALUES(`visitor_id`),
                  `updated_at` = CURRENT_TIMESTAMP
                """,
                (uid, ln or None, pw, bt or None, vid or None),
            )
        conn.commit()
        return True, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass
