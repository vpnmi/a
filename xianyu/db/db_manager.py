# 数据库门面：连接、锁、建表迁移入口、业务委托。
# 仅连接远程 MySQL；未配置 DB_HOST/DB_USER 则启动报错，无本地库、无同步。
import hashlib
import json
import os
import platform
import threading
import uuid
from typing import List, Dict, Optional, Any
from loguru import logger

def get_device_identifier():
    """返回当前设备稳定标识（与 user_sessions 等表按设备区分登录态）。"""
    device_name = (platform.node() or "unknown").strip() or "unknown"
    raw = (device_name + "_" + str(uuid.getnode())).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:64]


def _report_current_device(db):
    """程序启动时上报本机设备：设备名=主机名，标识=稳定哈希，写入 devices 表（auth 连接）。"""
    try:
        device_identifier = get_device_identifier()
        device_name = (platform.node() or "unknown").strip() or "unknown"
        did = db.upsert_device(device_name, device_identifier)
        if did:
            logger.debug("设备已上报: id={} name={}", did, device_name)
    except Exception as e:
        logger.warning("设备上报跳过: %s", e)


def _has_remote_config() -> bool:
    """是否配置了远程数据库（DB_HOST、DB_USER 均非空）。仅连接远程，无本地库。"""
    h = (os.getenv('DB_HOST') or '').strip()
    u = (os.getenv('DB_USER') or '').strip()
    return bool(h and u)


def _get_mysql_config() -> dict:
    """从环境变量读取 MySQL 连接配置。charset=utf8mb4 用于支持 emoji 等 4 字节字符（含发布批次 JSON 一次性提交）。"""
    return {
        'host': os.getenv('DB_HOST', '127.0.0.1'),
        'port': int(os.getenv('DB_PORT', '3306')),
        'user': os.getenv('DB_USER', ''),
        'password': os.getenv('DB_PASSWORD', ''),
        'database': os.getenv('DB_NAME', 'xianyu'),
        'charset': 'utf8mb4',
    }


def _set_connection_charset_utf8mb4(conn):
    """建立连接后强制会话为 utf8mb4，确保存储过程参数等能接收 4 字节字符（emoji）。"""
    if conn is None:
        return
    try:
        cur = conn.cursor()
        cur.execute("SET NAMES utf8mb4")
        cur.close()
    except Exception:
        pass


class DBManager:
    """数据库管理：仅连接远程 MySQL，无本地库。"""

    def __init__(self):
        """初始化：仅连接远程 MySQL。未配置 DB_HOST/DB_USER 则报错不启动。"""
        if not _has_remote_config():
            raise RuntimeError("未配置远程数据库。请在 .env 中设置 DB_HOST、DB_USER、DB_PASSWORD、DB_NAME 后再启动。")
        self.use_mysql = True
        self.mysql_config = _get_mysql_config()
        self.db_path = f"mysql://{self.mysql_config['host']}:{self.mysql_config['port']}/{self.mysql_config['database']}"
        logger.info("连接远程 MySQL: {}", self.db_path)
        self.conn = None
        self.conn_ro = None
        self._lock_ro = threading.Lock()
        self._lock_ro_init = threading.Lock()
        self.lock = threading.RLock()

        # 默认关闭逐条 SQL 日志，避免切换页面时控制台刷屏；需要排错时在 .env 设 SQL_LOG_ENABLED=true
        _sql_on = (os.getenv('SQL_LOG_ENABLED') or '').strip().lower() in ('1', 'true', 'yes', 'on')
        self.sql_log_enabled = _sql_on
        self.sql_log_level = 'INFO'
        if os.getenv('SQL_LOG_LEVEL'):
            self.sql_log_level = os.getenv('SQL_LOG_LEVEL', 'INFO').upper()
        if self.sql_log_enabled:
            logger.info("SQL逐条日志已开启，级别: %s", self.sql_log_level)
        else:
            logger.info("SQL逐条日志已关闭（排错可设 SQL_LOG_ENABLED=true）")

        self.init_db()

    def init_db(self):
        """初始化：连接远程 MySQL，并执行按需迁移（版本已最新则整段跳过；单步先判断再执行，避免大表卡住）。"""
        try:
            import time
            import pymysql
            t0 = time.perf_counter()
            logger.info("正在连接远程 MySQL…")
            self.conn = pymysql.connect(**self.mysql_config)
            logger.info("MySQL 连接完成，耗时 {:.2f} 秒", time.perf_counter() - t0)
            _set_connection_charset_utf8mb4(self.conn)
            t1 = time.perf_counter()
            from .db_schema_mysql import run_migrations_mysql
            run_migrations_mysql(self)
            logger.info("schema 检查/迁移完成，耗时 {:.2f} 秒", time.perf_counter() - t1)
            # 计数缓存：count_stats 表为空时（如首次迁移）全量矫正一次
            try:
                from .db_count_stats import recalculate_all_count_stats
                cur = self.conn.cursor()
                cur.execute("SELECT 1 FROM count_stats LIMIT 1")
                if cur.fetchone() is None:
                    t2 = time.perf_counter()
                    recalculate_all_count_stats(self)
                    logger.info("count_stats 首次矫正完成，耗时 {:.2f} 秒", time.perf_counter() - t2)
            except Exception as _e:
                logger.debug("count_stats 预热跳过: %s", _e)
            logger.info("数据库初始化成功（远程 MySQL）: {}", self.db_path)
            _report_current_device(self)
            logger.info("采集/发布/POI 等全部写入: 远程 MySQL")
        except Exception as e:
            logger.error("数据库初始化失败: %s", e)
            if self.conn:
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = None
            raise

    def use_remote_for_auth(self):
        """鉴权使用远程库。当前仅远程 MySQL，恒为 True。"""
        return self.use_mysql

    def get_remote_connection(self):
        """获取远程 MySQL 连接。"""
        return self.get_connection()

    def _execute_sql_remote(self, cursor, sql: str, params: tuple = None):
        """在远程（MySQL）游标上执行 SQL，占位符 ? 会转为 %s。执行前强制纠正常见拼写错误（INNTO/s..id/c..customer_uid/ppassword_hash 等）。"""
        sql = self._normalize_sql(sql).replace('?', '%s')
        sql = sql.replace("INTTO", "INTO").replace("INNTO", "INTO").replace("s..id", "s.id").replace("c..customer_uid", "c.customer_uid").replace("laabel", "label").replace(" idd ", " id ").replace(" idd,", " id,")
        sql = sql.replace("ppassword_hash", "password_hash").replace("device_iidentifier", "device_identifier").replace("= %s,,", "= %s,").replace("= %ss ", "= %s ").replace("= %ss)", "= %s)").replace("useers", "users").replace("scchema_version", "schema_version").replace("id,,", "id,").replace(",,", ",")
        # 若日志仍出现上述错写，说明进程未加载本文件，请完全退出后从项目目录用 python -B 重新启动
        self._log_sql(sql, params, "EXECUTE_REMOTE")
        if params:
            return cursor.execute(sql, params)
        return cursor.execute(sql)

    def get_auth_connection(self):
        """获取用于鉴权/多端共享表的连接（远程 MySQL）。"""
        conn = self.get_connection()
        cur = conn.cursor()
        def exec_fn(c, s, p=None):
            return self._execute_sql_remote(c, s, p)
        return (conn, cur, exec_fn)

    def close(self):
        """关闭数据库连接"""
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
        if self.conn_ro:
            try:
                self.conn_ro.close()
            except Exception:
                pass
            self.conn_ro = None

    def get_connection(self):
        """获取远程 MySQL 连接，已关闭则重连。加锁避免多线程（如订单从库加载）与主线程/其他操作竞争导致 conn 被置空后拿到 None。"""
        with self.lock:
            if self.conn is None:
                import pymysql
                self.conn = pymysql.connect(**self.mysql_config)
                _set_connection_charset_utf8mb4(self.conn)
            elif hasattr(self.conn, 'ping'):
                try:
                    self.conn.ping(reconnect=True)
                except Exception:
                    self.conn = None
                    return self.get_connection()
            return self.conn

    def invalidate_connection(self):
        """连接异常后调用，置空主连接使下次 get_connection() 重建，避免继续 read of closed file。"""
        with self.lock:
            if self.conn:
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = None

    def invalidate_connection_ro(self):
        """置空只读连接，使下次 get_connection_ro() 重建。清空采集队列等写操作后调用，避免只读连接读到旧快照。"""
        if self.conn_ro:
            try:
                self.conn_ro.close()
            except Exception:
                pass
            self.conn_ro = None

    def is_connection_error(self, e):
        """是否为连接类异常（2013、Packet sequence、read of closed file 等），用于决定是否 invalidate_connection。"""
        if e is None:
            return False
        msg = str(e).lower()
        if 'packet sequence' in msg or 'read of closed file' in msg or 'lost connection' in msg or '2013' in msg:
            return True
        try:
            import pymysql.err
            if isinstance(e, (pymysql.err.OperationalError, pymysql.err.InterfaceError)):
                return True
        except Exception:
            pass
        return False

    def get_poi_remote_connection(self):
        """POI 缓存：返回远程 MySQL 连接。"""
        return self.get_connection()

    def get_collected_write_connection(self):
        """采集/发布逐条写入用的连接（远程 MySQL）。"""
        return self.get_connection()

    def get_connection_ro(self):
        """只读连接。锁定规则：仅采集页队列表刷新使用；商品管理（全部/待发布/已发布）一律用主连接 get_connection()。"""
        import pymysql
        with self._lock_ro_init:
            if self.conn_ro is None:
                self.conn_ro = pymysql.connect(**self.mysql_config)
                _set_connection_charset_utf8mb4(self.conn_ro)
            elif hasattr(self.conn_ro, 'ping'):
                try:
                    self.conn_ro.ping(reconnect=True)
                except Exception:
                    self.conn_ro = None
                    self.conn_ro = pymysql.connect(**self.mysql_config)
                    _set_connection_charset_utf8mb4(self.conn_ro)
            return self.conn_ro

    def get_collected_write_target(self):
        """当前写入目标，便于界面/日志显示。仅远程时为 'remote'。"""
        return "remote"

    def _normalize_sql(self, sql: str) -> str:
        """统一纠错：表名/列名/关键字拼写；将 datetime('now') 转为 NOW()。"""
        s = (sql.replace("FFROM", "FROM").replace("FRROM", "FROM").replace("FROMM", "FROM")
             .replace("puush_messages", "push_messages")
             .replace("result__json", "result_json")
             .replace("coollected_items", "collected_items")
             .replace("collectted_items", "collected_items")
             .replace("sourcce_item_id", "source_item_id")
             .replace("puublish_record", "publish_record")
             .replace("mine_jsson", "mine_json")
             .replace("myy_shop_items", "my_shop_items")
             .replace("souurce_shop_id", "source_shop_id").replace("my_itemm_id", "my_item_id")
             .replace("orrder_id", "order_id").replace("itemm_id", "item_id")
             .replace("shhops", "shops")
             .replace("deevices", "devices")
             .replace("collectt_task_queue", "collect_task_queue")
             .replace("collectt_id", "collect_id")
             .replace("colllect_id", "collect_id")
             .replace("keyyword", "keyword")
             .replace("COUNT(**)", "COUNT(*)")
             .replace("COUUNT(", "COUNT(")
             .replace("id,,", "id,").replace("INTTO", "INTO")
             .replace("vvalue", "value").replace("INNSERT", "INSERT").replace("INNTO", "INTO")
             .replace("SEELECT", "SELECT").replace("SELECTT", "SELECT").replace("UPPDATE", "UPDATE")
             .replace("DELETEE", "DELETE").replace("UPDATEE", "UPDATE").replace("INSERTT", "INSERT")
             .replace("s..id", "s.id").replace("c..customer_uid", "c.customer_uid")
             .replace("laabel", "label").replace("ppassword_hash", "password_hash")
             .replace("device_iidentifier", "device_identifier").replace("= ?,,", "= ?,").replace("= %s,,", "= %s,")
             .replace("useers", "users").replace("scchema_version", "schema_version"))
        # 列名 idd 易与 id 混淆，仅整词替换（避免误伤 identifier 等）
        if " idd " in s or s.strip().startswith("idd ") or " idd," in s or "(idd)" in s:
            s = s.replace(" idd ", " id ").replace(" idd,", " id,").replace("(idd)", "(id)")
        s = s.replace("datetime('now')", "NOW()")
        return s

    def _log_sql(self, sql: str, params: tuple = None, operation: str = "EXECUTE"):
        """记录SQL执行日志"""
        if not self.sql_log_enabled:
            return

        # 格式化参数：数量过多时不展开 id 列表，避免日志刷屏
        params_str = ""
        if params:
            if isinstance(params, (list, tuple)):
                n = len(params)
                if n > 0:
                    if n > 12:
                        params_str = f" | 参数: 共 {n} 个"
                    else:
                        formatted_params = []
                        for param in params:
                            if isinstance(param, str) and len(param) > 100:
                                formatted_params.append(f"{param[:100]}...")
                            else:
                                formatted_params.append(repr(param))
                        params_str = f" | 参数: [{', '.join(formatted_params)}]"

        # 格式化SQL（移除多余空白）；纠错拼写再转义 %，避免日志层把 %s 当格式符解析
        _s = ' '.join(sql.split())
        _s = _s.replace("ppassword_hash", "password_hash").replace("device_iidentifier", "device_identifier")
        _s = _s.replace("= %s,,", "= %s,").replace("= %ss ", "= %s ").replace("= %ss)", "= %s)").replace("useers", "users").replace("scchema_version", "schema_version")
        formatted_sql = _s.replace('%', '%%')

        # 根据配置的日志级别输出
        log_message = f"SQL {operation}: {formatted_sql}{params_str}"

        if self.sql_log_level == 'DEBUG':
            logger.debug(log_message)
        elif self.sql_log_level == 'INFO':
            logger.info(log_message)
        elif self.sql_log_level == 'WARNING':
            logger.warning(log_message)
        else:
            logger.debug(log_message)

    def _execute_sql(self, cursor, sql: str, params: tuple = None):
        """执行SQL并记录日志。MySQL 时占位符 ? 转为 %s。先纠错再记录、执行。"""
        sql = self._normalize_sql(sql)
        self._log_sql(sql, params, "EXECUTE")
        if self.use_mysql:
            sql = sql.replace('?', '%s')
        if params:
            return cursor.execute(sql, params)
        return cursor.execute(sql)

    def _executemany_sql(self, cursor, sql: str, params_list):
        """批量执行SQL并记录日志。先纠错再记录、执行。MySQL 时占位符 ? 转为 %s。"""
        sql = self._normalize_sql(sql)
        self._log_sql(sql, f"批量执行 {len(params_list)} 条记录", "EXECUTEMANY")
        if self.use_mysql:
            sql = sql.replace('?', '%s')
        return cursor.executemany(sql, params_list)
    
    # -------------------- Cookie操作（委托 db_cookies） --------------------
    def save_cookie(self, *args, **kwargs):
        from .db_cookies import save_cookie as _f
        return _f(self, *args, **kwargs)
    def delete_cookie(self, *args, **kwargs):
        from .db_cookies import delete_cookie as _f
        return _f(self, *args, **kwargs)
    def get_cookie(self, *args, **kwargs):
        from .db_cookies import get_cookie as _f
        return _f(self, *args, **kwargs)
    def get_all_cookies(self, *args, **kwargs):
        from .db_cookies import get_all_cookies as _f
        return _f(self, *args, **kwargs)
    def get_cookie_by_id(self, *args, **kwargs):
        from .db_cookies import get_cookie_by_id as _f
        return _f(self, *args, **kwargs)
    def get_cookie_details(self, *args, **kwargs):
        from .db_cookies import get_cookie_details as _f
        return _f(self, *args, **kwargs)
    def update_auto_confirm(self, *args, **kwargs):
        from .db_cookies import update_auto_confirm as _f
        return _f(self, *args, **kwargs)
    def get_auto_confirm(self, *args, **kwargs):
        from .db_cookies import get_auto_confirm as _f
        return _f(self, *args, **kwargs)
    def save_keywords(self, *args, **kwargs):
        from .db_cookies import save_keywords as _f
        return _f(self, *args, **kwargs)
    def save_keywords_with_item_id(self, *args, **kwargs):
        from .db_cookies import save_keywords_with_item_id as _f
        return _f(self, *args, **kwargs)
    def get_keywords(self, *args, **kwargs):
        from .db_cookies import get_keywords as _f
        return _f(self, *args, **kwargs)
    def get_keywords_with_item_id(self, *args, **kwargs):
        from .db_cookies import get_keywords_with_item_id as _f
        return _f(self, *args, **kwargs)
    def check_keyword_duplicate(self, *args, **kwargs):
        from .db_cookies import check_keyword_duplicate as _f
        return _f(self, *args, **kwargs)
    def get_all_keywords(self, *args, **kwargs):
        from .db_cookies import get_all_keywords as _f
        return _f(self, *args, **kwargs)
    def save_cookie_status(self, *args, **kwargs):
        from .db_cookies import save_cookie_status as _f
        return _f(self, *args, **kwargs)
    def get_cookie_status(self, *args, **kwargs):
        from .db_cookies import get_cookie_status as _f
        return _f(self, *args, **kwargs)
    def get_all_cookie_status(self, *args, **kwargs):
        from .db_cookies import get_all_cookie_status as _f
        return _f(self, *args, **kwargs)
    def save_ai_reply_settings(self, *args, **kwargs):
        from .db_cookies import save_ai_reply_settings as _f
        return _f(self, *args, **kwargs)
    def get_ai_reply_settings(self, *args, **kwargs):
        from .db_cookies import get_ai_reply_settings as _f
        return _f(self, *args, **kwargs)
    def get_all_ai_reply_settings(self, *args, **kwargs):
        from .db_cookies import get_all_ai_reply_settings as _f
        return _f(self, *args, **kwargs)
    def save_default_reply(self, *args, **kwargs):
        from .db_cookies import save_default_reply as _f
        return _f(self, *args, **kwargs)
    def get_default_reply(self, *args, **kwargs):
        from .db_cookies import get_default_reply as _f
        return _f(self, *args, **kwargs)
    def get_all_default_replies(self, *args, **kwargs):
        from .db_cookies import get_all_default_replies as _f
        return _f(self, *args, **kwargs)
    def delete_default_reply(self, *args, **kwargs):
        from .db_cookies import delete_default_reply as _f
        return _f(self, *args, **kwargs)
    def create_notification_channel(self, *args, **kwargs):
        from .db_cookies import create_notification_channel as _f
        return _f(self, *args, **kwargs)
    def get_notification_channels(self, *args, **kwargs):
        from .db_cookies import get_notification_channels as _f
        return _f(self, *args, **kwargs)
    def get_notification_channel(self, *args, **kwargs):
        from .db_cookies import get_notification_channel as _f
        return _f(self, *args, **kwargs)
    def update_notification_channel(self, *args, **kwargs):
        from .db_cookies import update_notification_channel as _f
        return _f(self, *args, **kwargs)
    def delete_notification_channel(self, *args, **kwargs):
        from .db_cookies import delete_notification_channel as _f
        return _f(self, *args, **kwargs)
    def set_message_notification(self, *args, **kwargs):
        from .db_cookies import set_message_notification as _f
        return _f(self, *args, **kwargs)
    def get_account_notifications(self, *args, **kwargs):
        from .db_cookies import get_account_notifications as _f
        return _f(self, *args, **kwargs)
    def get_all_message_notifications(self, *args, **kwargs):
        from .db_cookies import get_all_message_notifications as _f
        return _f(self, *args, **kwargs)
    def delete_message_notification(self, *args, **kwargs):
        from .db_cookies import delete_message_notification as _f
        return _f(self, *args, **kwargs)
    def delete_account_notifications(self, *args, **kwargs):
        from .db_cookies import delete_account_notifications as _f
        return _f(self, *args, **kwargs)

    # -------------------- 备份/系统设置/用户/验证码（委托 db_users） --------------------
    def export_backup(self, *args, **kwargs):
        from .db_users import export_backup as _f
        return _f(self, *args, **kwargs)
    def import_backup(self, *args, **kwargs):
        from .db_users import import_backup as _f
        return _f(self, *args, **kwargs)
    def get_system_setting(self, *args, **kwargs):
        from .db_users import get_system_setting as _f
        return _f(self, *args, **kwargs)
    def set_system_setting(self, *args, **kwargs):
        from .db_users import set_system_setting as _f
        return _f(self, *args, **kwargs)
    def get_all_system_settings(self, *args, **kwargs):
        from .db_users import get_all_system_settings as _f
        return _f(self, *args, **kwargs)
    def list_app_versions(self, *args, **kwargs):
        from .db_app_versions import list_app_versions as _f
        return _f(self, *args, **kwargs)
    def add_app_version(self, *args, **kwargs):
        from .db_app_versions import add_app_version as _f
        return _f(self, *args, **kwargs)
    def update_app_version(self, *args, **kwargs):
        from .db_app_versions import update_app_version as _f
        return _f(self, *args, **kwargs)
    def delete_app_version(self, *args, **kwargs):
        from .db_app_versions import delete_app_version as _f
        return _f(self, *args, **kwargs)
    def get_latest_newer_than(self, *args, **kwargs):
        from .db_app_versions import get_latest_newer_than as _f
        return _f(self, *args, **kwargs)

    def get_app_version_by_version(self, *args, **kwargs):
        from .db_app_versions import get_app_version_by_version as _f
        return _f(self, *args, **kwargs)
    def create_user(self, *args, **kwargs):
        from .db_users import create_user as _f
        return _f(self, *args, **kwargs)
    def can_create_user_with_role(self, *args, **kwargs):
        from .db_users import can_create_user_with_role as _f
        return _f(self, *args, **kwargs)
    def get_user_by_id(self, *args, **kwargs):
        from .db_users import get_user_by_id as _f
        return _f(self, *args, **kwargs)
    def get_users_by_ids(self, *args, **kwargs):
        from .db_users import get_users_by_ids as _f
        return _f(self, *args, **kwargs)
    def list_users_by_parent(self, *args, **kwargs):
        from .db_users import list_users_by_parent as _f
        return _f(self, *args, **kwargs)
    def get_all_users(self, *args, **kwargs):
        from .db_users import get_all_users as _f
        return _f(self, *args, **kwargs)
    def get_all_users_for_admin(self, *args, **kwargs):
        from .db_users import get_all_users_for_admin as _f
        return _f(self, *args, **kwargs)
    def update_user_parent(self, *args, **kwargs):
        from .db_users import update_user_parent as _f
        return _f(self, *args, **kwargs)
    def update_user_role(self, *args, **kwargs):
        from .db_users import update_user_role as _f
        return _f(self, *args, **kwargs)
    def get_user_by_username(self, *args, **kwargs):
        from .db_users import get_user_by_username as _f
        return _f(self, *args, **kwargs)
    def get_user_by_email(self, *args, **kwargs):
        from .db_users import get_user_by_email as _f
        return _f(self, *args, **kwargs)
    def verify_user_password(self, *args, **kwargs):
        from .db_users import verify_user_password as _f
        return _f(self, *args, **kwargs)
    def update_user_password(self, *args, **kwargs):
        from .db_users import update_user_password as _f
        return _f(self, *args, **kwargs)
    def generate_verification_code(self, *args, **kwargs):
        from .db_users import generate_verification_code as _f
        return _f(self, *args, **kwargs)
    def generate_captcha(self, *args, **kwargs):
        from .db_users import generate_captcha as _f
        return _f(self, *args, **kwargs)
    def save_captcha(self, *args, **kwargs):
        from .db_users import save_captcha as _f
        return _f(self, *args, **kwargs)
    def verify_captcha(self, *args, **kwargs):
        from .db_users import verify_captcha as _f
        return _f(self, *args, **kwargs)
    def save_verification_code(self, *args, **kwargs):
        from .db_users import save_verification_code as _f
        return _f(self, *args, **kwargs)
    def verify_email_code(self, *args, **kwargs):
        from .db_users import verify_email_code as _f
        return _f(self, *args, **kwargs)
    def send_verification_email(self, *args, **kwargs):
        from .db_users import send_verification_email as _f
        return _f(self, *args, **kwargs)

    # -------------------- 店铺（委托 db_shops） --------------------
    def insert_shop(self, *args, **kwargs):
        from .db_shops import insert_shop as _f
        return _f(self, *args, **kwargs)
    def get_shops_by_user_id(self, *args, **kwargs):
        from .db_shops import get_shops_by_user_id as _f
        return _f(self, *args, **kwargs)

    def get_all_shops(self):
        from .db_shops import get_all_shops as _f
        return _f(self)

    def get_shop_nickname_by_unb(self, user_id: int, unb: str) -> str:
        from .db_shops import get_shop_nickname_by_unb as _f
        return _f(self, user_id, unb)

    def update_shop_nickname_by_unb(self, user_id: int, unb: str, nickname: str) -> bool:
        from .db_shops import update_shop_nickname_by_unb as _f
        return _f(self, user_id, unb, nickname)

    def get_shops_unb_to_nickname(self, user_id: int) -> dict:
        from .db_shops import get_shops_unb_to_nickname as _f
        return _f(self, user_id)

    def shop_has_device_bind(self, unb: str) -> bool:
        """该店铺 unb 是否在库中绑定了设备（device_id 非空），用于无 Redis 时判断「可能在线」的兜底。"""
        from .db_shops import shop_has_device_bind as _f
        return _f(self, unb)

    def get_user_id_by_shop_unb(self, unb: str):
        """按店铺 unb 查归属用户 id，用于同步订单只下发到该用户账号下的连接。"""
        from .db_shops import get_user_id_by_unb as _f
        return _f(self, unb)

    def update_shop(self, *args, **kwargs):
        from .db_shops import update_shop as _f
        return _f(self, *args, **kwargs)
    def delete_shop(self, *args, **kwargs):
        from .db_shops import delete_shop as _f
        return _f(self, *args, **kwargs)
    def set_shop_owner(self, *args, **kwargs):
        from .db_shops import set_shop_owner as _f
        return _f(self, *args, **kwargs)

    def get_visible_shop_uids(self, user_id: int, role=None, parent_user_id=None):
        from .db_shops import get_visible_shop_uids as _f
        return _f(self, user_id, role, parent_user_id)

    def get_visible_shops_with_nickname(self, user_id: int, role=None, parent_user_id=None):
        from .db_shops import get_visible_shops_with_nickname as _f
        return _f(self, user_id, role, parent_user_id)

    def get_subordinate_user_ids(self, user_id: int):
        from .db_users import get_subordinate_user_ids as _f
        return _f(self, user_id)

    # -------------------- 登录态/失败原因/详情拉取/详情缓存/IM 绑定（迁库） --------------------
    def get_current_user_from_db(self, device_identifier: str):
        from .db_user_sessions import get_current_user_from_db as _f
        return _f(self, device_identifier)

    def set_current_user_in_db(self, device_identifier: str, user_id: int, username: str, role=None, parent_user_id=None) -> bool:
        from .db_user_sessions import set_current_user_in_db as _f
        return _f(self, device_identifier, user_id, username, role, parent_user_id)

    def clear_current_user_in_db(self, device_identifier: str) -> bool:
        from .db_user_sessions import clear_current_user_in_db as _f
        return _f(self, device_identifier)

    def get_all_publish_fail_reasons(self):
        from .db_publish_fail_reasons import get_all_publish_fail_reasons as _f
        return _f(self)

    def get_publish_fail_reasons_by_keys(self, keys: list) -> dict:
        """根据 fail_key 列表查询失败原因"""
        from .db_publish_fail_reasons import get_publish_fail_reasons_by_keys as _f
        return _f(self, keys)

    def set_publish_fail_reasons(self, reasons: dict) -> bool:
        from .db_publish_fail_reasons import set_publish_fail_reasons as _f
        return _f(self, reasons)

    def get_detail_pull_records(self):
        from .db_detail_pull_records import get_detail_pull_records as _f
        return _f(self)

    def add_detail_pull_record(self, item_id: str, pulled_at: str = None) -> bool:
        from .db_detail_pull_records import add_detail_pull_record as _f
        return _f(self, item_id, pulled_at)

    def get_all_item_detail_cache(self):
        from .db_item_detail_cache import get_all_item_detail_cache as _f
        return _f(self)

    def set_item_detail_cache(self, item_id: str, detail: dict) -> bool:
        from .db_item_detail_cache import set_item_detail_cache as _f
        return _f(self, item_id, detail)

    def get_uid_bindings(self, user_id: int):
        from .db_im_bindings import get_uid_bindings as _f
        return _f(self, user_id)

    def set_all_uid_bindings(self, user_id: int, data: dict) -> bool:
        from .db_im_bindings import set_all_uid_bindings as _f
        return _f(self, user_id, data)

    def get_binding_by_uid(self, user_id: int, uid: str):
        from .db_im_bindings import get_binding_by_uid as _f
        return _f(self, user_id, uid)

    def save_uid_binding(self, user_id: int, uid: str, label: str, custom_name=None) -> bool:
        from .db_im_bindings import save_uid_binding as _f
        return _f(self, user_id, uid, label, custom_name)

    def update_uid_binding_custom_name(self, user_id: int, uid: str, custom_name: str) -> bool:
        from .db_im_bindings import update_uid_binding_custom_name as _f
        return _f(self, user_id, uid, custom_name)

    def get_im_user_cache(self, user_id: int, sync_key: str):
        from .db_im_bindings import get_im_user_cache as _f
        return _f(self, user_id, sync_key)

    def set_im_user_cache(self, user_id: int, sync_key: str, uid=None, nickname=None, avatar_url=None, extra_json=None) -> bool:
        from .db_im_bindings import set_im_user_cache as _f
        return _f(self, user_id, sync_key, uid, nickname, avatar_url, extra_json)

    def clear_im_user_cache_for_user(self, user_id: int) -> bool:
        """清除该用户全部 IM 店铺标签缓存，关闭全部店铺后调用以便下次添加为全新标签。"""
        from .db_im_bindings import clear_im_user_cache_for_user as _f
        return _f(self, user_id)

    def delete_im_user_cache_tab(self, user_id: int, sync_key: str) -> bool:
        """删除指定 tab_N 的 IM 用户缓存（关闭单个标签时调用）。"""
        from .db_im_bindings import delete_im_user_cache_tab as _f
        return _f(self, user_id, sync_key)

    def get_im_tab_state(self, user_id: int):
        from .db_im_bindings import get_im_tab_state_from_user_settings as _f
        return _f(self, user_id)

    def set_im_tab_state(self, user_id: int, state_json: str) -> bool:
        from .db_im_bindings import set_im_tab_state_to_user_settings as _f
        return _f(self, user_id, state_json)

    def ensure_im_customer(self, user_id: int, customer_uid: str, nickname=None, avatar_url=None, last_ip=None, customer_extra_json=None,
                          encrypted_user_id=None, ip_location=None, introduction=None, followers=None, following=None,
                          follow_status=None, attention_privacy_protected=None, page_head_json=None, tags=None):
        """仅更新/创建 im_customers 一条（昵称、头像、user.page.head 建档等），不落消息。用于列表推送里拿到对方头像时回写。返回 customer id。"""
        from .db_im_chat import ensure_customer as _f
        r = _f(self, user_id, (customer_uid or "").strip(), nickname=nickname, avatar_url=avatar_url, last_ip=last_ip, customer_extra_json=customer_extra_json,
               encrypted_user_id=encrypted_user_id, ip_location=ip_location, introduction=introduction, followers=followers, following=following,
               follow_status=follow_status, attention_privacy_protected=attention_privacy_protected, page_head_json=page_head_json, tags=tags)
        return r[0] if isinstance(r, tuple) else r

    def get_im_customer_avatar(self, user_id: int, customer_uid: str):
        """按 user_id + customer_uid 查 im_customers 的 avatar_url。有则返回（可能空串），无记录则返回 None。用于避免重复拉取头像。"""
        from .db_im_chat import get_im_customer_avatar as _f
        return _f(self, user_id, (customer_uid or "").strip())

    def persist_im_incoming_message(self, user_id, cookie_id, my_shop_id, customer_uid, nickname, content, msg_type="text", remote_msg_id=None, client_ip=None, cid=None, item_id=None, reminder_url=None, avatar_url=None, customer_extra=None):
        from .db_im_chat import persist_incoming_message as _f
        return _f(self, user_id, cookie_id, my_shop_id, customer_uid, nickname, content, msg_type, remote_msg_id, client_ip, cid=cid, item_id=item_id, reminder_url=reminder_url, avatar_url=avatar_url, customer_extra=customer_extra)

    def persist_im_outgoing_message(self, user_id, cookie_id, my_shop_id, customer_uid, content, msg_type="text", cid=None, item_id=None, reminder_url=None, remote_msg_id=None):
        from .db_im_chat import persist_outgoing_message as _f
        return _f(self, user_id, cookie_id, my_shop_id, customer_uid, content, msg_type, cid=cid, item_id=item_id, reminder_url=reminder_url, remote_msg_id=remote_msg_id)

    def get_recent_customer_uid_for_shop(self, user_id, my_shop_id: str):
        """按 (user_id, my_shop_id) 取最近一条会话的 customer_uid，用于己方回显落库时推断对方。"""
        from .db_im_chat import get_recent_customer_uid_for_shop as _f
        return _f(self, user_id, my_shop_id)

    def update_im_message_read_status(self, remote_msg_ids: list, read_by_self: bool = None, read_by_peer: bool = None) -> int:
        """已读推送反写：按 remote_msg_id 列表更新对应消息的已读状态。返回更新行数。"""
        from .db_im_chat import update_message_read_status as _f
        return _f(self, remote_msg_ids, read_by_self=read_by_self, read_by_peer=read_by_peer)

    def set_default_shop(self, *args, **kwargs):
        from .db_shops import set_default_shop as _f
        return _f(self, *args, **kwargs)

    # -------------------- 设备（委托 db_devices，必须放远程） --------------------
    def upsert_device(self, *args, **kwargs):
        from .db_devices import upsert_device as _f
        return _f(self, *args, **kwargs)
    def get_device_by_id(self, *args, **kwargs):
        from .db_devices import get_device_by_id as _f
        return _f(self, *args, **kwargs)
    def get_devices_by_ids(self, *args, **kwargs):
        from .db_devices import get_devices_by_ids as _f
        return _f(self, *args, **kwargs)
    def list_all_devices(self, *args, **kwargs):
        from .db_devices import list_all_devices as _f
        return _f(self, *args, **kwargs)
    def list_devices_for_user(self, *args, **kwargs):
        from .db_devices import list_devices_for_user as _f
        return _f(self, *args, **kwargs)
    def assign_device_to_user(self, *args, **kwargs):
        from .db_devices import assign_device_to_user as _f
        return _f(self, *args, **kwargs)
    def get_current_device(self, *args, **kwargs):
        from .db_devices import get_current_device as _f
        return _f(self, *args, **kwargs)

    # -------------------- cards（委托 db_cards） --------------------
    def create_card(self, *args, **kwargs):
        from .db_cards import create_card as _f
        return _f(self, *args, **kwargs)
    def get_all_cards(self, *args, **kwargs):
        from .db_cards import get_all_cards as _f
        return _f(self, *args, **kwargs)
    def get_card_by_id(self, *args, **kwargs):
        from .db_cards import get_card_by_id as _f
        return _f(self, *args, **kwargs)
    def update_card(self, *args, **kwargs):
        from .db_cards import update_card as _f
        return _f(self, *args, **kwargs)
    def create_delivery_rule(self, *args, **kwargs):
        from .db_cards import create_delivery_rule as _f
        return _f(self, *args, **kwargs)
    def get_all_delivery_rules(self, *args, **kwargs):
        from .db_cards import get_all_delivery_rules as _f
        return _f(self, *args, **kwargs)
    def get_delivery_rules_by_keyword(self, *args, **kwargs):
        from .db_cards import get_delivery_rules_by_keyword as _f
        return _f(self, *args, **kwargs)
    def get_delivery_rule_by_id(self, *args, **kwargs):
        from .db_cards import get_delivery_rule_by_id as _f
        return _f(self, *args, **kwargs)
    def update_delivery_rule(self, *args, **kwargs):
        from .db_cards import update_delivery_rule as _f
        return _f(self, *args, **kwargs)
    def increment_delivery_times(self, *args, **kwargs):
        from .db_cards import increment_delivery_times as _f
        return _f(self, *args, **kwargs)
    def get_delivery_rules_by_keyword_and_spec(self, *args, **kwargs):
        from .db_cards import get_delivery_rules_by_keyword_and_spec as _f
        return _f(self, *args, **kwargs)
    def delete_card(self, *args, **kwargs):
        from .db_cards import delete_card as _f
        return _f(self, *args, **kwargs)
    def delete_delivery_rule(self, *args, **kwargs):
        from .db_cards import delete_delivery_rule as _f
        return _f(self, *args, **kwargs)
    def consume_batch_data(self, *args, **kwargs):
        from .db_cards import consume_batch_data as _f
        return _f(self, *args, **kwargs)

    def save_item_basic_info(self, cookie_id: str, item_id: str, item_title: str = None,
                            item_description: str = None, item_category: str = None,
                            item_price: str = None, item_detail: str = None) -> bool:
        """保存或更新商品基本信息，使用原子操作避免并发问题

        Args:
            cookie_id: Cookie ID
            item_id: 商品ID
            item_title: 商品标题
            item_description: 商品描述
            item_category: 商品分类
            item_price: 商品价格
            item_detail: 商品详情JSON

        Returns:
            bool: 操作是否成功
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()

                # 使用 INSERT OR IGNORE + UPDATE 的原子操作模式
                # 首先尝试插入，如果已存在则忽略
                cursor.execute('''
                INSERT OR IGNORE INTO item_info (cookie_id, item_id, item_title, item_description,
                                               item_category, item_price, item_detail, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ''', (cookie_id, item_id, item_title or '', item_description or '',
                      item_category or '', item_price or '', item_detail or ''))

                # 如果是新插入的记录，直接返回成功
                if cursor.rowcount > 0:
                    self.conn.commit()
                    logger.info(f"新增商品基本信息: {item_id} - {item_title}")
                    return True

                # 记录已存在，使用原子UPDATE操作，只更新非空字段且不覆盖现有非空值
                update_parts = []
                params = []

                # 使用 CASE WHEN 语句进行条件更新，避免覆盖现有数据
                if item_title:
                    update_parts.append("item_title = CASE WHEN (item_title IS NULL OR item_title = '') THEN ? ELSE item_title END")
                    params.append(item_title)

                if item_description:
                    update_parts.append("item_description = CASE WHEN (item_description IS NULL OR item_description = '') THEN ? ELSE item_description END")
                    params.append(item_description)

                if item_category:
                    update_parts.append("item_category = CASE WHEN (item_category IS NULL OR item_category = '') THEN ? ELSE item_category END")
                    params.append(item_category)

                if item_price:
                    update_parts.append("item_price = CASE WHEN (item_price IS NULL OR item_price = '') THEN ? ELSE item_price END")
                    params.append(item_price)

                # 对于item_detail，只有在现有值为空时才更新
                if item_detail:
                    update_parts.append("item_detail = CASE WHEN (item_detail IS NULL OR item_detail = '' OR TRIM(item_detail) = '') THEN ? ELSE item_detail END")
                    params.append(item_detail)

                if update_parts:
                    update_parts.append("updated_at = CURRENT_TIMESTAMP")
                    params.extend([cookie_id, item_id])

                    sql = f"UPDATE item_info SET {', '.join(update_parts)} WHERE cookie_id = ? AND item_id = ?"
                    self._execute_sql(cursor, sql, params)

                    if cursor.rowcount > 0:
                        logger.info(f"更新商品基本信息: {item_id} - {item_title}")
                    else:
                        logger.debug(f"商品信息无需更新: {item_id}")

                self.conn.commit()
                return True

        except Exception as e:
            logger.error(f"保存商品基本信息失败: {e}")
            self.conn.rollback()
            return False

    def save_item_info(self, cookie_id: str, item_id: str, item_data = None) -> bool:
        """保存或更新商品信息

        Args:
            cookie_id: Cookie ID
            item_id: 商品ID
            item_data: 商品详情数据，可以是字符串或字典，也可以为None

        Returns:
            bool: 操作是否成功
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()

                # 检查商品是否已存在
                cursor.execute('''
                SELECT id, item_detail FROM item_info
                WHERE cookie_id = ? AND item_id = ?
                ''', (cookie_id, item_id))

                existing = cursor.fetchone()

                if existing:
                    # 如果传入的商品详情有值，则用最新数据覆盖
                    if item_data is not None and item_data:
                        # 处理字符串类型的详情数据
                        if isinstance(item_data, str):
                            cursor.execute('''
                            UPDATE item_info SET
                                item_detail = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE cookie_id = ? AND item_id = ?
                            ''', (item_data, cookie_id, item_id))
                        else:
                            # 处理字典类型的详情数据（向后兼容）
                            cursor.execute('''
                            UPDATE item_info SET
                                item_title = ?, item_description = ?, item_category = ?,
                                item_price = ?, item_detail = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE cookie_id = ? AND item_id = ?
                            ''', (
                                item_data.get('title', ''),
                                item_data.get('description', ''),
                                item_data.get('category', ''),
                                item_data.get('price', ''),
                                json.dumps(item_data, ensure_ascii=False),
                                cookie_id, item_id
                            ))
                        logger.info(f"更新商品信息（覆盖）: {item_id}")
                    else:
                        # 如果商品详情没有数据，则不更新，只记录存在
                        logger.debug(f"商品信息已存在，无新数据，跳过更新: {item_id}")
                        return True
                else:
                    # 新增商品信息
                    if isinstance(item_data, str):
                        # 直接保存字符串详情
                        cursor.execute('''
                        INSERT INTO item_info (cookie_id, item_id, item_detail)
                        VALUES (?, ?, ?)
                        ''', (cookie_id, item_id, item_data))
                    else:
                        # 处理字典类型的详情数据（向后兼容）
                        cursor.execute('''
                        INSERT INTO item_info (cookie_id, item_id, item_title, item_description,
                                             item_category, item_price, item_detail)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ''', (
                            cookie_id, item_id,
                            item_data.get('title', '') if item_data else '',
                            item_data.get('description', '') if item_data else '',
                            item_data.get('category', '') if item_data else '',
                            item_data.get('price', '') if item_data else '',
                            json.dumps(item_data, ensure_ascii=False) if item_data else ''
                        ))
                    logger.info(f"新增商品信息: {item_id}")

                self.conn.commit()
                return True

        except Exception as e:
            logger.error(f"保存商品信息失败: {e}")
            return False

    def get_item_info(self, cookie_id: str, item_id: str) -> Optional[Dict]:
        """获取商品信息

        Args:
            cookie_id: Cookie ID
            item_id: 商品ID

        Returns:
            Dict: 商品信息，如果不存在返回None
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute('''
                SELECT * FROM item_info
                WHERE cookie_id = ? AND item_id = ?
                ''', (cookie_id, item_id))

                row = cursor.fetchone()
                if row:
                    columns = [description[0] for description in cursor.description]
                    item_info = dict(zip(columns, row))

                    # 解析item_detail JSON
                    if item_info.get('item_detail'):
                        try:
                            item_info['item_detail_parsed'] = json.loads(item_info['item_detail'])
                        except:
                            item_info['item_detail_parsed'] = {}

                    return item_info
                return None

        except Exception as e:
            logger.error(f"获取商品信息失败: {e}")
            return None

    def update_item_multi_spec_status(self, cookie_id: str, item_id: str, is_multi_spec: bool) -> bool:
        """更新商品的多规格状态"""
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute('''
                UPDATE item_info
                SET is_multi_spec = ?, updated_at = CURRENT_TIMESTAMP
                WHERE cookie_id = ? AND item_id = ?
                ''', (is_multi_spec, cookie_id, item_id))

                if cursor.rowcount > 0:
                    self.conn.commit()
                    logger.info(f"更新商品多规格状态成功: {item_id} -> {is_multi_spec}")
                    return True
                else:
                    logger.warning(f"商品不存在，无法更新多规格状态: {item_id}")
                    return False

        except Exception as e:
            logger.error(f"更新商品多规格状态失败: {e}")
            self.conn.rollback()
            return False

    def get_item_multi_spec_status(self, cookie_id: str, item_id: str) -> bool:
        """获取商品的多规格状态"""
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute('''
                SELECT is_multi_spec FROM item_info
                WHERE cookie_id = ? AND item_id = ?
                ''', (cookie_id, item_id))

                row = cursor.fetchone()
                if row:
                    return bool(row[0]) if row[0] is not None else False
                return False

        except Exception as e:
            logger.error(f"获取商品多规格状态失败: {e}")
            return False

    def get_items_by_cookie(self, cookie_id: str) -> List[Dict]:
        """获取指定Cookie的所有商品信息

        Args:
            cookie_id: Cookie ID

        Returns:
            List[Dict]: 商品信息列表
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute('''
                SELECT * FROM item_info
                WHERE cookie_id = ?
                ORDER BY updated_at DESC
                ''', (cookie_id,))

                columns = [description[0] for description in cursor.description]
                items = []

                for row in cursor.fetchall():
                    item_info = dict(zip(columns, row))

                    # 解析item_detail JSON
                    if item_info.get('item_detail'):
                        try:
                            item_info['item_detail_parsed'] = json.loads(item_info['item_detail'])
                        except:
                            item_info['item_detail_parsed'] = {}

                    items.append(item_info)

                return items

        except Exception as e:
            logger.error(f"获取Cookie商品信息失败: {e}")
            return []

    def get_all_items(self) -> List[Dict]:
        """获取所有商品信息

        Returns:
            List[Dict]: 所有商品信息列表
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute('''
                SELECT * FROM item_info
                ORDER BY updated_at DESC
                ''')

                columns = [description[0] for description in cursor.description]
                items = []

                for row in cursor.fetchall():
                    item_info = dict(zip(columns, row))

                    # 解析item_detail JSON
                    if item_info.get('item_detail'):
                        try:
                            item_info['item_detail_parsed'] = json.loads(item_info['item_detail'])
                        except:
                            item_info['item_detail_parsed'] = {}

                    items.append(item_info)

                return items

        except Exception as e:
            logger.error(f"获取所有商品信息失败: {e}")
            return []

    def update_item_detail(self, cookie_id: str, item_id: str, item_detail: str) -> bool:
        """更新商品详情（不覆盖商品标题等基本信息）

        Args:
            cookie_id: Cookie ID
            item_id: 商品ID
            item_detail: 商品详情JSON字符串

        Returns:
            bool: 操作是否成功
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                # 只更新item_detail字段，不影响其他字段
                cursor.execute('''
                UPDATE item_info SET
                    item_detail = ?, updated_at = CURRENT_TIMESTAMP
                WHERE cookie_id = ? AND item_id = ?
                ''', (item_detail, cookie_id, item_id))

                if cursor.rowcount > 0:
                    self.conn.commit()
                    logger.info(f"更新商品详情成功: {item_id}")
                    return True
                else:
                    logger.warning(f"未找到要更新的商品: {item_id}")
                    return False

        except Exception as e:
            logger.error(f"更新商品详情失败: {e}")
            self.conn.rollback()
            return False

    def update_item_title_only(self, cookie_id: str, item_id: str, item_title: str) -> bool:
        """仅更新商品标题（并发安全）

        Args:
            cookie_id: Cookie ID
            item_id: 商品ID
            item_title: 商品标题

        Returns:
            bool: 操作是否成功
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                # 使用 INSERT OR REPLACE 确保记录存在，但只更新标题字段
                cursor.execute('''
                INSERT INTO item_info (cookie_id, item_id, item_title, item_description,
                                     item_category, item_price, item_detail, created_at, updated_at)
                VALUES (?, ?, ?,
                       COALESCE((SELECT item_description FROM item_info WHERE cookie_id = ? AND item_id = ?), ''),
                       COALESCE((SELECT item_category FROM item_info WHERE cookie_id = ? AND item_id = ?), ''),
                       COALESCE((SELECT item_price FROM item_info WHERE cookie_id = ? AND item_id = ?), ''),
                       COALESCE((SELECT item_detail FROM item_info WHERE cookie_id = ? AND item_id = ?), ''),
                       COALESCE((SELECT created_at FROM item_info WHERE cookie_id = ? AND item_id = ?), CURRENT_TIMESTAMP),
                       CURRENT_TIMESTAMP)
                ON CONFLICT(cookie_id, item_id) DO UPDATE SET
                    item_title = excluded.item_title,
                    updated_at = CURRENT_TIMESTAMP
                ''', (cookie_id, item_id, item_title,
                      cookie_id, item_id, cookie_id, item_id, cookie_id, item_id,
                      cookie_id, item_id, cookie_id, item_id))

                self.conn.commit()
                logger.info(f"更新商品标题成功: {item_id} - {item_title}")
                return True

        except Exception as e:
            logger.error(f"更新商品标题失败: {e}")
            self.conn.rollback()
            return False

    # -------------------- items（委托 db_items） --------------------
    def save_item_basic_info(self, *args, **kwargs):
        from .db_items import save_item_basic_info as _f
        return _f(self, *args, **kwargs)
    def save_item_info(self, *args, **kwargs):
        from .db_items import save_item_info as _f
        return _f(self, *args, **kwargs)
    def get_item_info(self, *args, **kwargs):
        from .db_items import get_item_info as _f
        return _f(self, *args, **kwargs)
    def update_item_multi_spec_status(self, *args, **kwargs):
        from .db_items import update_item_multi_spec_status as _f
        return _f(self, *args, **kwargs)
    def get_item_multi_spec_status(self, *args, **kwargs):
        from .db_items import get_item_multi_spec_status as _f
        return _f(self, *args, **kwargs)
    def get_items_by_cookie(self, *args, **kwargs):
        from .db_items import get_items_by_cookie as _f
        return _f(self, *args, **kwargs)
    def get_all_items(self, *args, **kwargs):
        from .db_items import get_all_items as _f
        return _f(self, *args, **kwargs)
    def update_item_detail(self, *args, **kwargs):
        from .db_items import update_item_detail as _f
        return _f(self, *args, **kwargs)
    def update_item_title_only(self, *args, **kwargs):
        from .db_items import update_item_title_only as _f
        return _f(self, *args, **kwargs)
    def batch_save_item_basic_info(self, *args, **kwargs):
        from .db_items import batch_save_item_basic_info as _f
        return _f(self, *args, **kwargs)
    def delete_item_info(self, *args, **kwargs):
        from .db_items import delete_item_info as _f
        return _f(self, *args, **kwargs)
    def batch_delete_item_info(self, *args, **kwargs):
        from .db_items import batch_delete_item_info as _f
        return _f(self, *args, **kwargs)

    def get_user_settings(self, *args, **kwargs):
        from .db_users import get_user_settings as _f
        return _f(self, *args, **kwargs)
    def get_user_setting(self, *args, **kwargs):
        from .db_users import get_user_setting as _f
        return _f(self, *args, **kwargs)
    def set_user_setting(self, *args, **kwargs):
        from .db_users import set_user_setting as _f
        return _f(self, *args, **kwargs)
    def get_all_users(self, *args, **kwargs):
        from .db_users import get_all_users as _f
        return _f(self, *args, **kwargs)
    def get_user_by_id(self, *args, **kwargs):
        from .db_users import get_user_by_id as _f
        return _f(self, *args, **kwargs)
    def delete_user_and_data(self, *args, **kwargs):
        from .db_users import delete_user_and_data as _f
        return _f(self, *args, **kwargs)

    # -------------------- collected（委托 db_collected） --------------------
    def insert_collected_item(self, *args, **kwargs):
        from .db_collected import insert_collected_item as _f
        return _f(self, *args, **kwargs)
    def sync_collected_rows_to_remote(self, row_ids: list):
        from .db_collected import sync_collected_rows_to_remote as _f
        return _f(self, row_ids)
    def sync_item_info_batch_to_remote(self, cookie_id: str, source_item_ids: list):
        from .db_collected import sync_item_info_batch_to_remote as _f
        return _f(self, cookie_id, source_item_ids)
    def sync_publish_batch_to_remote(self, success_list: list):
        from .db_collected import sync_publish_batch_to_remote as _f
        return _f(self, success_list)
    def get_collected_items(self, *args, **kwargs):
        from .db_collected import get_collected_items as _f
        return _f(self, *args, **kwargs)
    def get_collected_items_updated_after(self, *args, **kwargs):
        from .db_collected import get_collected_items_updated_after as _f
        return _f(self, *args, **kwargs)
    def get_collected_count(self, *args, **kwargs):
        from .db_collected import get_collected_count as _f
        return _f(self, *args, **kwargs)

    def get_mysql_table_row_estimate(self, table_name: str) -> int:
        """读 information_schema.TABLES.TABLE_ROWS，InnoDB 下为估算值。供「全部采集」角标用，避免大表 COUNT(*)。"""
        allowed = frozenset({"collected_items", "item1688"})
        if table_name not in allowed:
            raise ValueError("get_mysql_table_row_estimate: 不支持的表名")
        schema = (self.mysql_config.get("database") or "").strip()
        if not schema:
            raise RuntimeError("get_mysql_table_row_estimate: DB_NAME 为空")
        with self.lock:
            conn = self.get_connection()
            cursor = conn.cursor()
            self._execute_sql(
                cursor,
                "SELECT TABLE_ROWS FROM information_schema.TABLES WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?",
                (schema, table_name),
            )
            row = cursor.fetchone()
            if not row or row[0] is None:
                return 0
            return max(0, int(row[0]))
    def get_collected_count_and_items_ro(self, limit: int, offset: int, publish_status: str = None, exclude_collect_ids: list = None, exclude_source_item_ids: list = None, list_only: bool = False, pending_collector_usernames: list = None, scope_user_ids: list = None):
        """只读、线程安全：独立连接查 count+列表。list_only=True 时只查展示用字段。"""
        from .db_collected import get_collected_count_and_items_ro as _f
        return _f(self, limit, offset, publish_status, exclude_collect_ids=exclude_collect_ids, exclude_source_item_ids=exclude_source_item_ids, list_only=list_only, pending_collector_usernames=pending_collector_usernames, scope_user_ids=scope_user_ids)
    def get_collected_items_by_ids(self, *args, **kwargs):
        from .db_collected import get_collected_items_by_ids as _f
        return _f(self, *args, **kwargs)
    def get_collected_items_by_ids_list(self, *args, **kwargs):
        from .db_collected import get_collected_items_by_ids_list as _f
        return _f(self, *args, **kwargs)
    def get_collected_items_by_source_item_ids(self, *args, **kwargs):
        from .db_collected import get_collected_items_by_source_item_ids as _f
        return _f(self, *args, **kwargs)
    def get_collected_items_by_source_item_ids_list(self, *args, **kwargs):
        from .db_collected import get_collected_items_by_source_item_ids_list as _f
        return _f(self, *args, **kwargs)
    def soft_delete_collected_items(self, *args, **kwargs):
        from .db_collected import soft_delete_collected_items as _f
        return _f(self, *args, **kwargs)

    def soft_delete_item1688(self, ids: list) -> int:
        """软删除 1688 采集记录"""
        from .db_collected import soft_delete_item1688 as _f
        return _f(self, ids)

    def get_item1688_by_ids(self, ids: list) -> list:
        """根据 id 列表查询 1688 采集记录（含完整数据）"""
        from .db_collected import get_item1688_by_ids as _f
        return _f(self, ids)

    def mark_collected_items_publish_failed(self, collect_ids: list, source_item_ids: list) -> int:
        from .db_collected import mark_collected_items_publish_failed as _f
        return _f(self, collect_ids, source_item_ids)
    def get_publish_fail_ids_from_db(self, scope_user_ids: list = None, pending_collector_usernames: list = None) -> set:
        from .db_collected import get_publish_fail_ids_from_db as _f
        return _f(self, scope_user_ids, pending_collector_usernames)

    def get_collected_fail_count(self, scope_user_ids: list = None, pending_collector_usernames: list = None) -> int:
        """闲鱼发布失败条数（与失败列表一致）"""
        from .db_collected import get_collected_fail_count as _f
        return _f(self, scope_user_ids, pending_collector_usernames)

    def set_collected_items_relay_chat(self, *args, **kwargs):
        from .db_collected import set_collected_items_relay_chat as _f
        return _f(self, *args, **kwargs)
    def merge_amap_poi_cache_with_remote(self):
        from .db_collected import merge_amap_poi_cache_with_remote as _f
        return _f(self)
    def get_all_amap_poi_cache(self, *args, **kwargs):
        from .db_collected import get_all_amap_poi_cache as _f
        return _f(self, *args, **kwargs)
    def get_amap_poi_cache(self, *args, **kwargs):
        from .db_collected import get_amap_poi_cache as _f
        return _f(self, *args, **kwargs)
    def set_amap_poi_cache(self, *args, **kwargs):
        from .db_collected import set_amap_poi_cache as _f
        return _f(self, *args, **kwargs)
    def update_collected_item_my_item_id(self, *args, **kwargs):
        from .db_collected import update_collected_item_my_item_id as _f
        return _f(self, *args, **kwargs)
    def insert_publish_record(self, *args, **kwargs):
        from .db_collected import insert_publish_record as _f
        return _f(self, *args, **kwargs)

    # item1688 采集表方法
    def insert_item1688(self, data: dict) -> int:
        """插入 1688 采集记录，返回 id"""
        from .db_collected import insert_item1688 as _f
        return _f(self, data)

    def get_item1688_by_offer_id(self, offer_id: str) -> Optional[dict]:
        """根据 offer_id 查询 1688 采集记录"""
        from .db_collected import get_item1688_by_offer_id as _f
        return _f(self, offer_id)

    def get_item1688_existing_by_offer_ids(self, offer_ids: list) -> dict:
        """根据 offer_id 列表查已存在的记录，返回 offer_id -> item1688 id，用于详情采集前去重与认领"""
        from .db_collected import get_item1688_existing_by_offer_ids as _f
        return _f(self, offer_ids)

    def get_item1688_ids_by_offer_ids(self, offer_ids: list) -> list:
        """根据 offer_id 列表查 item1688 主键 id，用于失败持久化"""
        from .db_collected import get_item1688_ids_by_offer_ids as _f
        return _f(self, offer_ids)

    def add_item1688_pending_claim(self, item1688_id: int, collector_username: str) -> bool:
        """B 账号发现该条已存在时认领到 B 的待发，返回是否新插入"""
        from .db_collected import add_item1688_pending_claim as _f
        return _f(self, item1688_id, collector_username)

    def get_item1688_pending_list(self, limit: int = 100, collector_username: str = None) -> list:
        """查询待发布的 1688 采集列表"""
        from .db_collected import get_item1688_pending_list as _f
        return _f(self, limit, collector_username)

    def update_item1688_publish_status(self, id: int, my_item_id: str, status: int = 1) -> bool:
        """更新 1688 采集记录的发布状态"""
        from .db_collected import update_item1688_publish_status as _f
        return _f(self, id, my_item_id, status)

    def get_item1688_list(self, publish_status: int = None, collector_username: str = None,
                          collector_usernames: list = None, user_id: int = None,
                          limit: int = 100, offset: int = 0, list_only: bool = True) -> list:
        """查询 1688 采集列表。collector_usernames 与闲鱼权限一致；user_id 与 collector 条件 OR，谁采集谁可见。"""
        from .db_collected import get_item1688_list as _f
        return _f(self, publish_status, collector_username, collector_usernames, user_id, limit, offset, list_only)

    def get_item1688_count(self, publish_status: int = None, collector_username: str = None,
                           collector_usernames: list = None, user_id: int = None) -> int:
        """查询 1688 采集表条数。collector_usernames、user_id 同上。"""
        from .db_collected import get_item1688_count as _f
        return _f(self, publish_status, collector_username, collector_usernames, user_id)

    def get_item1688_fail_count(self) -> int:
        """查询 1688 采集表发布失败条数"""
        from .db_collected import get_item1688_fail_count as _f
        return _f(self)

    def get_item1688_fail_list(self, limit: int = 500, offset: int = 0) -> list:
        """查询 1688 发布失败列表，用于「失败」页展示"""
        from .db_collected import get_item1688_fail_list as _f
        return _f(self, limit, offset)

    def flush_publish_batch_to_db(self, success_list: list) -> int:
        """发布批次结束后，将内存中的成功列表一次性写入当前数据库。返回写入条数。"""
        from .db_collected import flush_publish_batch_to_db as _f
        return _f(self, success_list)

    def insert_publish_success_single(self, rec: dict):
        """发一条插一条：单条发布成功后立即写入数据库。返回 (True, None) 或 (False, 错误信息)。"""
        from .db_collected import insert_publish_success_single as _f
        return _f(self, rec)

    def get_sell_orders(self, user_key: str) -> list:
        """按 user_key（cookie unb）读取卖出订单缓存。返回与 API 同结构的 list[dict]（orderId、title、shopName 等）。"""
        if not (user_key or "").strip():
            return []
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            self._execute_sql_remote(cursor, (
                "SELECT order_id, trade_time_str, item_id, shop_name, title, source_item_id, amount, pay_status_str, "
                "receiver_address, receiver_phone, receiver_name, order_json FROM sell_orders WHERE user_key = ? ORDER BY trade_time_str DESC, order_id DESC"
            ), ((user_key or "").strip(),))
            rows = cursor.fetchall()
            out = []
            for r in rows:
                if r and len(r) >= 12 and r[11]:
                    try:
                        out.append(json.loads(r[11]))
                        continue
                    except Exception:
                        pass
                out.append({
                    "orderId": (r[0] or "").strip(),
                    "tradeTimeStr": (r[1] or "").strip(),
                    "itemId": (r[2] or "").strip(),
                    "shopName": (r[3] or "").strip(),
                    "title": (r[4] or "").strip(),
                    "sourceItemId": (r[5] or "").strip() or "-",
                    "amount": (r[6] or "").strip(),
                    "payStatusStr": (r[7] or "").strip(),
                    "receiverAddress": (r[8] or "").strip(),
                    "receiverPhone": (r[9] or "").strip(),
                    "receiverName": (r[10] or "").strip(),
                })
            # 补全缺失的 sourceItemId（旧缓存或 API 无该字段）：用本店商品 id 反查 collected_items/publish_record
            need_src = [o for o in out if not (o.get("sourceItemId") or "").strip() or (o.get("sourceItemId") or "").strip() == "-"]
            if need_src and getattr(self, "get_source_info_by_my_item_ids", None):
                from .db_collected import canonical_my_item_id
                my_ids = list({canonical_my_item_id(o.get("itemId") or "") for o in need_src if canonical_my_item_id(o.get("itemId") or "")})
                if my_ids:
                    src_map = self.get_source_info_by_my_item_ids(my_ids) or {}
                    for o in need_src:
                        mid = canonical_my_item_id(o.get("itemId") or "")
                        info = src_map.get(mid) or {}
                        o["sourceItemId"] = (info.get("source_item_id") or "").strip() or "-"
            return out
        finally:
            cursor.close()

    def get_sell_stats_by_item_ids(self, user_key: str, item_ids: list) -> dict:
        """按 user_key（店铺 unb）和本店商品 ID 列表，从 sell_orders 汇总销售件数与销售金额。返回 {item_id: (件数, 金额)}。"""
        if not (user_key or "").strip() or not item_ids:
            return {}
        ids = [str(i).strip() for i in item_ids if str(i).strip()]
        if not ids:
            return {}
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join(["?"] * len(ids))
            sql = (
                "SELECT item_id, COUNT(*) AS cnt, COALESCE(SUM(CAST(NULLIF(TRIM(amount), '') AS DECIMAL(10,2))), 0) AS total "
                "FROM sell_orders WHERE user_key = ? AND item_id IN (" + placeholders + ") GROUP BY item_id"
            )
            self._execute_sql_remote(cursor, sql, ((user_key or "").strip(), *ids))
            rows = cursor.fetchall()
            return {str(r[0] or ""): (int(r[1] or 0), float(r[2] or 0)) for r in rows if r[0]}
        except Exception as e:
            if getattr(self, "_log_sql", None):
                self._log_sql("get_sell_stats_by_item_ids error: " + str(e), None, "ERROR")
            return {}
        finally:
            cursor.close()

    def save_sell_orders(self, user_key: str, orders: list) -> int:
        """按 user_key 覆盖写入卖出订单缓存（先删后插）。orders 为 list[dict]，与 API 结构一致。返回写入条数。批量 INSERT 只打一条汇总日志，避免刷屏。可被后台线程调用，内部已加锁。"""
        key = (user_key or "").strip()
        if not key:
            return 0
        with self.lock:
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                self._execute_sql_remote(cursor, "DELETE FROM sell_orders WHERE user_key = ?", (key,))
                if not orders:
                    conn.commit()
                    return 0
                sql = (
                    "INSERT INTO sell_orders (user_key, order_id, trade_time_str, item_id, shop_name, title, source_item_id, amount, pay_status_str, "
                    "receiver_address, receiver_phone, receiver_name, order_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                )
                save_log_enabled = getattr(self, "sql_log_enabled", True)
                self.sql_log_enabled = False
                try:
                    for o in orders:
                        oid = str(o.get("orderId") or "").strip()
                        if not oid:
                            continue
                        order_json_str = json.dumps(o, ensure_ascii=False)
                        self._execute_sql_remote(cursor, sql, (
                            key,
                            oid,
                            (o.get("tradeTimeStr") or "").strip()[:64],
                            (o.get("itemId") or "").strip()[:64],
                            (o.get("shopName") or "").strip()[:255],
                            (o.get("title") or "").strip()[:512],
                            (o.get("sourceItemId") or "-").strip()[:64],
                            str(o.get("amount") or "")[:32],
                            (o.get("payStatusStr") or "").strip()[:128],
                            (o.get("receiverAddress") or "").strip()[:512],
                            (o.get("receiverPhone") or "").strip()[:64],
                            (o.get("receiverName") or "").strip()[:128],
                            order_json_str,
                        ))
                finally:
                    self.sql_log_enabled = save_log_enabled
                if save_log_enabled and getattr(self, "_log_sql", None):
                    self._log_sql("INSERT INTO sell_orders (批量) user_key=%s 共 %d 条" % (key, len(orders)), None, "EXECUTE_REMOTE")
                conn.commit()
                return len(orders)
            finally:
                cursor.close()

    def _ensure_bought_orders_table(self):
        """若 bought_orders 表不存在则创建（兼容未跑过完整 schema 的库）。"""
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS bought_orders (
                    user_key VARCHAR(255) NOT NULL,
                    order_id VARCHAR(64) NOT NULL,
                    trade_time_str VARCHAR(64),
                    item_id VARCHAR(64),
                    shop_name VARCHAR(255),
                    title VARCHAR(512),
                    source_item_id VARCHAR(64),
                    amount VARCHAR(32),
                    pay_status_str VARCHAR(128),
                    receiver_address VARCHAR(512),
                    receiver_phone VARCHAR(64),
                    receiver_name VARCHAR(128),
                    order_json TEXT,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_key(64), order_id(64))
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            try:
                cursor.execute(
                    "CREATE INDEX idx_bought_orders_user_key ON bought_orders(user_key(64))"
                )
            except Exception:
                pass
            conn.commit()
            cursor.close()
        except Exception as e:
            if getattr(self, "_log_sql", None):
                self._log_sql("ensure bought_orders table: %s" % e, None, "WARNING")

    def get_bought_orders(self, user_key: str) -> list:
        """按 user_key（cookie unb）读取已买订单缓存。返回与 API 同结构的 list[dict]。"""
        if not (user_key or "").strip():
            return []
        self._ensure_bought_orders_table()
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            self._execute_sql_remote(cursor, (
                "SELECT order_id, trade_time_str, item_id, shop_name, title, source_item_id, amount, pay_status_str, "
                "receiver_address, receiver_phone, receiver_name, order_json FROM bought_orders WHERE user_key = ? ORDER BY trade_time_str DESC, order_id DESC"
            ), ((user_key or "").strip(),))
            rows = cursor.fetchall()
            out = []
            for r in rows:
                if r and len(r) >= 12 and r[11]:
                    try:
                        out.append(json.loads(r[11]))
                        continue
                    except Exception:
                        pass
                out.append({
                    "orderId": (r[0] or "").strip(),
                    "tradeTimeStr": (r[1] or "").strip(),
                    "itemId": (r[2] or "").strip(),
                    "shopName": (r[3] or "").strip(),
                    "title": (r[4] or "").strip(),
                    "sourceItemId": (r[5] or "").strip() or "-",
                    "amount": (r[6] or "").strip(),
                    "payStatusStr": (r[7] or "").strip(),
                    "receiverAddress": (r[8] or "").strip(),
                    "receiverPhone": (r[9] or "").strip(),
                    "receiverName": (r[10] or "").strip(),
                })
            return out
        finally:
            cursor.close()

    def save_bought_orders(self, user_key: str, orders: list) -> int:
        """按 user_key 覆盖写入已买订单缓存（先删后插）。返回写入条数。"""
        key = (user_key or "").strip()
        if not key:
            return 0
        self._ensure_bought_orders_table()
        with self.lock:
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                self._execute_sql_remote(cursor, "DELETE FROM bought_orders WHERE user_key = ?", (key,))
                if not orders:
                    conn.commit()
                    return 0
                sql = (
                    "INSERT INTO bought_orders (user_key, order_id, trade_time_str, item_id, shop_name, title, source_item_id, amount, pay_status_str, "
                    "receiver_address, receiver_phone, receiver_name, order_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                )
                save_log_enabled = getattr(self, "sql_log_enabled", True)
                self.sql_log_enabled = False
                try:
                    for o in orders:
                        oid = str(o.get("orderId") or "").strip()
                        if not oid:
                            continue
                        order_json_str = json.dumps(o, ensure_ascii=False)
                        self._execute_sql_remote(cursor, sql, (
                            key,
                            oid,
                            (o.get("tradeTimeStr") or "").strip()[:64],
                            (o.get("itemId") or "").strip()[:64],
                            (o.get("shopName") or "").strip()[:255],
                            (o.get("title") or "").strip()[:512],
                            (o.get("sourceItemId") or "-").strip()[:64],
                            str(o.get("amount") or "")[:32],
                            (o.get("payStatusStr") or "").strip()[:128],
                            (o.get("receiverAddress") or "").strip()[:512],
                            (o.get("receiverPhone") or "").strip()[:64],
                            (o.get("receiverName") or "").strip()[:128],
                            order_json_str,
                        ))
                finally:
                    self.sql_log_enabled = save_log_enabled
                if save_log_enabled and getattr(self, "_log_sql", None):
                    self._log_sql("INSERT INTO bought_orders (批量) user_key=%s 共 %d 条" % (key, len(orders)), None, "EXECUTE_REMOTE")
                conn.commit()
                return len(orders)
            finally:
                cursor.close()

    def get_published_shops_by_collect_ids(self, *args, **kwargs):
        from .db_collected import get_published_shops_by_collect_ids as _f
        return _f(self, *args, **kwargs)
    def update_collected_item_source_info(self, *args, **kwargs):
        from .db_collected import update_collected_item_source_info as _f
        return _f(self, *args, **kwargs)
    def update_collected_item_publish_snapshot(self, *args, **kwargs):
        from .db_collected import update_collected_item_publish_snapshot as _f
        return _f(self, *args, **kwargs)
    def set_collected_item_ai_rewritten(self, row_id: int):
        from .db_collected import set_collected_item_ai_rewritten as _f
        return _f(self, row_id)
    def get_all_collected_item_ids_to_skip(self, *args, **kwargs):
        from .db_collected import get_all_collected_item_ids_to_skip as _f
        return _f(self, *args, **kwargs)
    def insert_collect_task(self, *args, **kwargs):
        from .db_collected import insert_collect_task as _f
        return _f(self, *args, **kwargs)
    def insert_collect_tasks_batch(self, *args, **kwargs):
        from .db_collected import insert_collect_tasks_batch as _f
        return _f(self, *args, **kwargs)
    def get_collect_task_queue_all(self, *args, **kwargs):
        from .db_collected import get_collect_task_queue_all as _f
        return _f(self, *args, **kwargs)
    def get_collect_task_queue_all_ro(self, *args, **kwargs):
        from .db_collected import get_collect_task_queue_all_ro as _f
        return _f(self, *args, **kwargs)
    def get_next_pending_collect_task(self, *args, **kwargs):
        from .db_collected import get_next_pending_collect_task as _f
        return _f(self, *args, **kwargs)
    def update_collect_task_status(self, *args, **kwargs):
        from .db_collected import update_collect_task_status as _f
        return _f(self, *args, **kwargs)
    def update_collect_task_set_edge_publish(self, *args, **kwargs):
        from .db_collected import update_collect_task_set_edge_publish as _f
        return _f(self, *args, **kwargs)
    def delete_collect_task(self, *args, **kwargs):
        from .db_collected import delete_collect_task as _f
        return _f(self, *args, **kwargs)
    def delete_all_collect_tasks(self, *args, **kwargs):
        from .db_collected import delete_all_collect_tasks as _f
        return _f(self, *args, **kwargs)
    # 1688 采集任务队列持久化
    def insert_collect_1688_task(self, task: dict) -> int:
        from .db_collected import insert_collect_1688_task as _f
        return _f(self, task)
    def get_collect_1688_tasks(self) -> list:
        from .db_collected import get_collect_1688_tasks as _f
        return _f(self)
    def update_collect_1688_task_status(self, task_id: int, status: str):
        from .db_collected import update_collect_1688_task_status as _f
        return _f(self, task_id, status)
    def delete_all_collect_1688_tasks(self) -> int:
        from .db_collected import delete_all_collect_1688_tasks as _f
        return _f(self)
    def get_source_info_by_my_item_ids(self, *args, **kwargs):
        from .db_collected import get_source_info_by_my_item_ids as _f
        return _f(self, *args, **kwargs)
    def get_item1688_id_set(self, *args, **kwargs):
        from .db_collected import get_item1688_id_set as _f
        return _f(self, *args, **kwargs)
    def get_relay_info_by_my_item_id(self, *args, **kwargs):
        from .db_collected import get_relay_info_by_my_item_id as _f
        return _f(self, *args, **kwargs)
    def get_item_title_by_item_id(self, *args, **kwargs):
        from .db_collected import get_item_title_by_item_id as _f
        return _f(self, *args, **kwargs)
    def get_title_and_relay_by_item_id(self, *args, **kwargs):
        from .db_collected import get_title_and_relay_by_item_id as _f
        return _f(self, *args, **kwargs)
    def get_titles_and_relay_by_item_ids(self, *args, **kwargs):
        from .db_collected import get_titles_and_relay_by_item_ids as _f
        return _f(self, *args, **kwargs)
    def get_my_item_id_by_source(self, *args, **kwargs):
        from .db_collected import get_my_item_id_by_source as _f
        return _f(self, *args, **kwargs)
    def save_my_shop_items_from_api(self, *args, **kwargs):
        from .db_collected import save_my_shop_items_from_api as _f
        return _f(self, *args, **kwargs)
    def insert_one_my_shop_item(self, *args, **kwargs):
        from .db_collected import insert_one_my_shop_item as _f
        return _f(self, *args, **kwargs)
    def get_my_shop_items(self, *args, **kwargs):
        from .db_collected import get_my_shop_items as _f
        return _f(self, *args, **kwargs)
    def get_my_shop_item_updated_at_map(self, *args, **kwargs):
        from .db_collected import get_my_shop_item_updated_at_map as _f
        return _f(self, *args, **kwargs)
    def get_my_shop_items_count(self, *args, **kwargs):
        from .db_collected import get_my_shop_items_count as _f
        return _f(self, *args, **kwargs)
    def get_collected_published_count(self, *args, **kwargs):
        from .db_collected import get_collected_published_count as _f
        return _f(self, *args, **kwargs)
    def recover_my_shop_items_from_collected(self, *args, **kwargs):
        from .db_collected import recover_my_shop_items_from_collected as _f
        return _f(self, *args, **kwargs)
    def get_last_my_shop_id_from_my_shop_items(self, *args, **kwargs):
        from .db_collected import get_last_my_shop_id_from_my_shop_items as _f
        return _f(self, *args, **kwargs)
    def delete_my_shop_items_by_item_ids(self, *args, **kwargs):
        from .db_collected import delete_my_shop_items_by_item_ids as _f
        return _f(self, *args, **kwargs)
    def save_analytics_snapshot(self, *args, **kwargs):
        from .db_collected import save_analytics_snapshot as _f
        return _f(self, *args, **kwargs)
    def get_latest_analytics_snapshot(self, *args, **kwargs):
        from .db_collected import get_latest_analytics_snapshot as _f
        return _f(self, *args, **kwargs)

    def get_custom_category(self, scope: str, scope_key: str) -> str:
        from .db_collected import get_custom_category as _f
        return _f(self, scope, scope_key)

    def set_custom_category(self, scope: str, scope_key: str, category_name: str) -> None:
        from .db_collected import set_custom_category as _f
        return _f(self, scope, scope_key, category_name)

    def get_custom_category_names(self) -> list:
        from .db_collected import get_custom_category_names as _f
        return _f(self)

    def get_custom_categories_batch(self, scope: str, scope_keys: list) -> dict:
        from .db_collected import get_custom_categories_batch as _f
        return _f(self, scope, scope_keys)

    def get_custom_category_tree(self):
        from .db_collected import get_custom_category_tree as _f
        return _f(self)

    def create_custom_category(self, parent_id: int, name: str) -> int:
        from .db_collected import create_custom_category as _f
        return _f(self, parent_id, name)

    def delete_custom_category(self, category_id: int) -> bool:
        from .db_collected import delete_custom_category as _f
        return _f(self, category_id)

    def rename_custom_category(self, category_id: int, new_name: str) -> bool:
        from .db_collected import rename_custom_category as _f
        return _f(self, category_id, new_name)

    # AI 客服知识库
    def ai_kb_get_global_prompt(self, user_id: int, cookie_id: str = ""):
        from .db_ai_kb import get_global_prompt as _f
        return _f(self, user_id, cookie_id)

    def ai_kb_set_global_prompt(self, user_id: int, prompt_text: str, cookie_id: str = ""):
        from .db_ai_kb import set_global_prompt as _f
        return _f(self, user_id, prompt_text, cookie_id)

    def ai_kb_get_category_prompt(self, user_id: int, category_id: int):
        from .db_ai_kb import get_category_prompt as _f
        return _f(self, user_id, category_id)

    def ai_kb_set_category_prompt(self, user_id: int, category_id: int, prompt_text: str):
        from .db_ai_kb import set_category_prompt as _f
        return _f(self, user_id, category_id, prompt_text)

    def ai_kb_list_entries(self, user_id: int, category_id: int):
        from .db_ai_kb import list_kb_entries as _f
        return _f(self, user_id, category_id)

    def ai_kb_get_entry(self, entry_id: int, user_id: int):
        from .db_ai_kb import get_kb_entry as _f
        return _f(self, entry_id, user_id)

    def ai_kb_create_entry(self, user_id: int, category_id: int, title: str, content: str = "", keywords: str = "", sort_order: int = 0):
        from .db_ai_kb import create_kb_entry as _f
        return _f(self, user_id, category_id, title, content, keywords, sort_order)

    def ai_kb_update_entry(self, entry_id: int, user_id: int, title: str = None, content: str = None, keywords: str = None, sort_order: int = None):
        from .db_ai_kb import update_kb_entry as _f
        return _f(self, entry_id, user_id, title, content, keywords, sort_order)

    def ai_kb_delete_entry(self, entry_id: int, user_id: int):
        from .db_ai_kb import delete_kb_entry as _f
        return _f(self, entry_id, user_id)

    def ai_kb_get_item_prompt(self, user_id: int, cookie_id: str, item_id: str):
        from .db_ai_kb import get_item_prompt as _f
        return _f(self, user_id, cookie_id, item_id)

    def ai_kb_set_item_prompt(self, user_id: int, cookie_id: str, item_id: str, prompt_text: str):
        from .db_ai_kb import set_item_prompt as _f
        return _f(self, user_id, cookie_id, item_id, prompt_text)

    def ai_kb_get_category_id_by_item(self, user_id: int, cookie_id: str, item_id: str):
        from .db_ai_kb import get_category_id_by_item as _f
        return _f(self, user_id, cookie_id, item_id)

    def ai_kb_add_category_items(self, user_id: int, category_id: int, cookie_id: str, item_ids: list):
        from .db_ai_kb import add_ai_category_items as _f
        return _f(self, user_id, category_id, cookie_id, item_ids)

    def recalculate_count_stats(self):
        """用真实 COUNT 重算 count_stats 并写回，用于矫正缓存。返回 { key: value }。"""
        from .db_count_stats import recalculate_all_count_stats
        return recalculate_all_count_stats(self)

    def save_relay_session(self, *args, **kwargs):
        from .db_collected import save_relay_session as _f
        return _f(self, *args, **kwargs)
    def get_relay_session(self, *args, **kwargs):
        from .db_collected import get_relay_session as _f
        return _f(self, *args, **kwargs)
    def save_relay_binding(self, *args, **kwargs):
        from .db_collected import save_relay_binding as _f
        return _f(self, *args, **kwargs)
    def get_relay_binding_by_source(self, *args, **kwargs):
        from .db_collected import get_relay_binding_by_source as _f
        return _f(self, *args, **kwargs)

    def get_table_data(self, table_name: str):
        """获取指定表的所有数据"""
        with self.lock:
            try:
                cursor = self.conn.cursor()

                # 获取表结构
                cursor.execute(f"PRAGMA table_info({table_name})")
                columns_info = cursor.fetchall()
                columns = [col[1] for col in columns_info]  # 列名

                # 获取表数据
                cursor.execute(f"SELECT * FROM {table_name}")
                rows = cursor.fetchall()

                # 转换为字典列表
                data = []
                for row in rows:
                    row_dict = {}
                    for i, value in enumerate(row):
                        row_dict[columns[i]] = value
                    data.append(row_dict)

                return data, columns

            except Exception as e:
                logger.error(f"获取表数据失败: {table_name} - {e}")
                return [], []

    def delete_table_record(self, table_name: str, record_id: str):
        """删除指定表的指定记录"""
        with self.lock:
            try:
                cursor = self.conn.cursor()

                # 根据表名确定主键字段
                primary_key_map = {
                    'users': 'id',
                    'cookies': 'id',
                    'keywords': 'id',
                    'default_replies': 'id',
                    'ai_reply_settings': 'id',
                    'message_notifications': 'id',
                    'cards': 'id',
                    'delivery_rules': 'id',
                    'notification_channels': 'id',
                    'user_settings': 'id',
                    'email_verifications': 'id',
                    'captcha_codes': 'id'
                }

                primary_key = primary_key_map.get(table_name, 'id')

                # 删除记录
                cursor.execute(f"DELETE FROM {table_name} WHERE {primary_key} = ?", (record_id,))

                if cursor.rowcount > 0:
                    self.conn.commit()
                    logger.info(f"删除表记录成功: {table_name}.{record_id}")
                    return True
                else:
                    logger.warning(f"删除表记录失败，记录不存在: {table_name}.{record_id}")
                    return False

            except Exception as e:
                logger.error(f"删除表记录失败: {table_name}.{record_id} - {e}")
                self.conn.rollback()
                return False

    def clear_table_data(self, table_name: str):
        """清空指定表的所有数据。仅支持远程 MySQL。"""
        with self.lock:
            try:
                cursor = self.conn.cursor()
                cursor.execute(f"DELETE FROM {table_name}")
                if getattr(self, "use_mysql", False):
                    import re
                    if re.match(r"^[a-zA-Z0-9_]+$", table_name):
                        cursor.execute(f"ALTER TABLE `{table_name}` AUTO_INCREMENT = 1")
                self.conn.commit()
                logger.info(f"清空表数据成功: {table_name}")
                return True
            except Exception as e:
                logger.error(f"清空表数据失败: {table_name} - {e}")
                self.conn.rollback()
                return False

    # ------------------------- 推送消息表（委托 db_push） -------------------------

    def insert_push_message(self, raw_message: Optional[str] = None, parsed_message: Optional[str] = None,
                            biz_type: str = 'recv_raw', cookie_id: Optional[str] = None,
                            raw_id: Optional[int] = None) -> Optional[int]:
        """插入一条推送消息。可只存原始、只存解析、或两者同存；解析行可用 raw_id 关联到原始行。"""
        from .db_push import insert_push_message as _insert
        return _insert(self, raw_message, parsed_message, biz_type, cookie_id, raw_id)

    def get_latest_unlinked_raw_id(self, biz_type: str = 'recv_raw') -> Optional[int]:
        """获取最近一条尚未被解析行关联的原始消息的 id（用于新解析行设置 raw_id）。"""
        from .db_push import get_latest_unlinked_raw_id as _get
        return _get(self, biz_type)

    def get_push_messages(self, limit: int = 100, biz_type: Optional[str] = None,
                          since_id: Optional[int] = None) -> List[Dict]:
        """查询推送消息列表；可按 biz_type 过滤、since_id 分页。"""
        from .db_push import get_push_messages as _get
        return _get(self, limit, biz_type, since_id)


# 全局单例：仅连接远程 MySQL，未配置则启动报错
db_manager = DBManager()

import atexit
atexit.register(lambda: db_manager.close())