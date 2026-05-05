# -*- coding: utf-8 -*-
"""WB 采集数据写入 MySQL。配置来自 wb_config.json 的 db。"""
import datetime
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
# 避免与项目根目录/第三方同名 config.py 冲突，优先显式导入 wb.config
try:
    from wb.config import get_db_config
except Exception:
    try:
        from .config import get_db_config
    except Exception:
        from config import get_db_config

try:
    from .card_json_extract import extract_weight_volume_from_wildberries_card_json
except ImportError:
    from card_json_extract import extract_weight_volume_from_wildberries_card_json

TABLE_NAME = "wb_collected_products"
USER_ITEM_TABLE = "wb_collected_user_items"
# 按店发布事实表：供发布记录/去重等（「已编辑」列表不再按店过滤）
USER_ITEM_PUBLISHED_SHOP_TABLE = "wb_collected_user_item_published_shop"
# 采集箱列表三态：0=我的采集 1=已编辑 2=批量列队（入列后不回撤，与店铺无关）
COLLECT_STAGE_DRAFT = 0
COLLECT_STAGE_EDITED = 1
COLLECT_STAGE_QUEUE = 2

# init_table 含大量 ALTER/MODIFY；若每次列表请求都执行会导致选品市场等接口明显变慢。
_wb_schema_init_lock = threading.Lock()
_wb_schema_ready = False

# 选品市场 COUNT(*) 结果短时缓存。Key = (count_sql, repr(count_args))。
# 远端 MySQL 上 COUNT(*) 可能数秒；60s 内再打开同一视图直接命中。
_sm_count_cache_lock = threading.Lock()
_sm_count_cache: dict[tuple[str, str], tuple[float, int]] = {}


def _sm_count_cache_ttl_sec() -> float:
    raw = (os.environ.get("WB_SM_COUNT_TTL") or "").strip()
    if raw:
        try:
            v = float(raw)
            if v >= 0:
                return v
        except ValueError:
            pass
    return 60.0


def _sm_count_cache_get(sql: str, args: tuple) -> int | None:
    ttl = _sm_count_cache_ttl_sec()
    if ttl <= 0:
        return None
    key = (sql, repr(args))
    now = time.monotonic()
    with _sm_count_cache_lock:
        hit = _sm_count_cache.get(key)
    if hit and (now - hit[0]) < ttl:
        return hit[1]
    return None


def _sm_count_cache_put(sql: str, args: tuple, total: int) -> None:
    ttl = _sm_count_cache_ttl_sec()
    if ttl <= 0:
        return
    key = (sql, repr(args))
    with _sm_count_cache_lock:
        _sm_count_cache[key] = (time.monotonic(), int(total))
        # 简单容量上限，防止过滤组合爆炸导致内存膨胀
        if len(_sm_count_cache) > 256:
            oldest = min(_sm_count_cache.items(), key=lambda kv: kv[1][0])[0]
            _sm_count_cache.pop(oldest, None)


def _wb_sql_verbose_page_log() -> bool:
    """WB_WEB_VERBOSE=1 时打印 query_collected_products_page 单行耗时（与 wbweb 调试开关一致）。"""
    return (os.environ.get("WB_WEB_VERBOSE") or "").strip().lower() in ("1", "true", "yes", "on")


def _db_timeout_seconds() -> float:
    raw = (os.environ.get("WB_DB_CONNECT_TIMEOUT") or "").strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
    return 3.0


def _db_rw_timeout_seconds() -> float:
    raw = (os.environ.get("WB_DB_RW_TIMEOUT") or "").strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
    return 8.0


def _db_connect_kwargs(cfg: dict, *, cursorclass=None) -> dict:
    kwargs = {
        "host": cfg["host"],
        "port": cfg["port"],
        "user": cfg["user"],
        "password": cfg["password"],
        "database": cfg["database"],
        "charset": cfg.get("charset", "utf8mb4"),
        "connect_timeout": _db_timeout_seconds(),
        "read_timeout": _db_rw_timeout_seconds(),
        "write_timeout": _db_rw_timeout_seconds(),
    }
    if cursorclass is not None:
        kwargs["cursorclass"] = cursorclass
    return kwargs


# ---------------------------------------------------------------------------
# 进程级连接池（DBUtils.PooledDB 单例）
# 远端 MySQL（公网）握手偶发 3s+；原来每请求新建连接 → 踩超时就 500/503。
# 池里常开 mincached 条，ping=4（每次取游标前 ping）自动踢掉被服务端掐死的闲连接。
# ---------------------------------------------------------------------------
_DEFAULT_POOL = None  # type: ignore[var-annotated]
_DICT_POOL = None  # type: ignore[var-annotated]
_DEFAULT_POOL_LOCK = threading.Lock()
_DEFAULT_POOL_CFG_SIG: tuple | None = None
_DICT_POOL_CFG_SIG: tuple | None = None


def _pool_mincached() -> int:
    try:
        v = int((os.environ.get("WB_DB_POOL_MIN") or "").strip() or "2")
        return max(0, min(32, v))
    except ValueError:
        return 2


def _pool_maxcached() -> int:
    try:
        v = int((os.environ.get("WB_DB_POOL_MAX") or "").strip() or "8")
        return max(1, min(64, v))
    except ValueError:
        return 8


def _pool_cfg_signature(cfg: dict) -> tuple:
    return (
        str(cfg.get("host") or ""),
        int(cfg.get("port") or 3306),
        str(cfg.get("user") or ""),
        str(cfg.get("password") or ""),
        str(cfg.get("database") or ""),
        str(cfg.get("charset") or "utf8mb4"),
        float(_db_timeout_seconds()),
        float(_db_rw_timeout_seconds()),
    )


def _ensure_steady_db_attr_proxy() -> None:
    """
    DBUtils.SteadyDBConnection 没有 __getattr__，挡住了 pymysql.Connection.autocommit / get_autocommit
    等方法（老代码里多处调用 `conn.autocommit(False)` 开事务），会报 "no attribute 'autocommit'"。
    这里给它补一个 __getattr__ 透传到底层 pymysql 连接，且只打补丁一次。
    """
    from dbutils.steady_db import SteadyDBConnection as _S
    if getattr(_S, "_wb_attr_proxy_patched", False):
        return

    def _proxy(self, name):  # type: ignore[no-redef]
        # self._con 是底层真实 pymysql.Connection
        con = object.__getattribute__(self, "_con")
        return getattr(con, name)

    _S.__getattr__ = _proxy  # type: ignore[assignment]
    _S._wb_attr_proxy_patched = True  # type: ignore[attr-defined]


def _build_pool(cfg: dict, *, cursorclass=None):
    from dbutils.pooled_db import PooledDB
    import pymysql

    _ensure_steady_db_attr_proxy()
    return PooledDB(
        creator=pymysql,
        mincached=_pool_mincached(),
        maxcached=_pool_maxcached(),
        maxconnections=0,           # 0=不限，交由 maxcached 控制
        blocking=True,
        ping=4,                     # 每次创建 cursor 前 ping 一次，踢掉死连接
        setsession=[],
        **_db_connect_kwargs(cfg, cursorclass=cursorclass),
    )


_POOL_DISABLED = False  # DBUtils 缺失时自动降级为「每请求新建连接」
_POOL_KEEPALIVE_STARTED = False
_POOL_KEEPALIVE_LOCK = threading.Lock()


def _pool_keepalive_interval_sec() -> float:
    """后台 keepalive 触发间隔。0 或负数禁用。"""
    raw = (os.environ.get("WB_DB_KEEPALIVE_SEC") or "").strip()
    if raw:
        try:
            v = float(raw)
            return v
        except ValueError:
            pass
    return 30.0


def _start_pool_keepalive_once() -> None:
    """
    启动后台 keepalive 线程：每 WB_DB_KEEPALIVE_SEC（默认 30s）向池取一条连接跑 SELECT 1。
    为什么：远端 MySQL 的 wait_timeout 会把长时间闲置的连接从服务端侧掐断，
    DBUtils.PooledDB + ping=4 只能在下次"创建游标时"发现死连接——此时 pymysql 的 ping 在死 socket 上会等 read_timeout（默认 15s）才认输，
    表现为"闲置几分钟后第一次请求要卡 15~20 秒，后续飞快"（跟选品市场不卡的差别就在这）。
    后台每 30s 主动 SELECT 1 持续激活连接，OS 端 TCP 不会被对端静默 RESET，DBUtils.ping 触发时也会命中活连接。
    """
    global _POOL_KEEPALIVE_STARTED
    with _POOL_KEEPALIVE_LOCK:
        if _POOL_KEEPALIVE_STARTED:
            return
        iv = _pool_keepalive_interval_sec()
        if iv <= 0:
            _POOL_KEEPALIVE_STARTED = True
            return

        def _loop() -> None:
            import time as _t
            while True:
                try:
                    _t.sleep(iv)
                    # 对两种池都顺手 ping 一下
                    for kind in ("default", "dict"):
                        try:
                            conn = _get_from_pool(kind)
                        except Exception:
                            conn = None
                        if conn is None:
                            continue
                        try:
                            with conn.cursor() as cur:
                                cur.execute("SELECT 1")
                                cur.fetchone()
                        except Exception as e:
                            # 单次失败无所谓，下一轮再试；不要让守护线程挂掉
                            print(f"[WB DB][keepalive] {kind} ping 失败: {e}", flush=True)
                        finally:
                            try:
                                conn.close()
                            except Exception:
                                pass
                except Exception as e_outer:
                    # 外层异常兜底，继续循环
                    print(f"[WB DB][keepalive] 外层异常（继续运行）: {e_outer}", flush=True)

        th = threading.Thread(target=_loop, name="wb-db-pool-keepalive", daemon=True)
        th.start()
        _POOL_KEEPALIVE_STARTED = True
        print(
            f"[WB DB] keepalive 已启动：每 {iv:.0f}s 主动 SELECT 1 防远端 wait_timeout 静默掐断连接",
            flush=True,
        )


def _fresh_conn(cfg: dict):
    """回退路径：未启用池时直接 pymysql.connect 新建一条。"""
    import pymysql
    return pymysql.connect(**_db_connect_kwargs(cfg))


def _fresh_conn_dict(cfg: dict):
    import pymysql
    from pymysql.cursors import DictCursor
    return pymysql.connect(**_db_connect_kwargs(cfg, cursorclass=DictCursor))


def _get_from_pool(kind: str):
    """
    kind = 'default' | 'dict'；返回 DBUtils 池连接（close() 归还池）。
    未装 DBUtils 自动降级为每请求新建；未配置 DB 返回 None。
    """
    global _DEFAULT_POOL, _DEFAULT_POOL_CFG_SIG
    global _DICT_POOL, _DICT_POOL_CFG_SIG, _POOL_DISABLED
    cfg = get_db_config()
    if not cfg:
        return None
    if _POOL_DISABLED:
        try:
            return _fresh_conn(cfg) if kind == "default" else _fresh_conn_dict(cfg)
        except Exception as e:
            print(f"[WB DB] 连接失败: {e}", flush=True)
            return None
    sig = _pool_cfg_signature(cfg)
    try:
        with _DEFAULT_POOL_LOCK:
            try:
                if kind == "dict":
                    if _DICT_POOL is None or _DICT_POOL_CFG_SIG != sig:
                        from pymysql.cursors import DictCursor
                        _DICT_POOL = _build_pool(cfg, cursorclass=DictCursor)
                        _DICT_POOL_CFG_SIG = sig
                    pool = _DICT_POOL
                else:
                    if _DEFAULT_POOL is None or _DEFAULT_POOL_CFG_SIG != sig:
                        _DEFAULT_POOL = _build_pool(cfg)
                        _DEFAULT_POOL_CFG_SIG = sig
                    pool = _DEFAULT_POOL
            except ModuleNotFoundError as me:
                _POOL_DISABLED = True
                print(
                    f"[WB DB] 连接池不可用（{me}），降级为每请求新建连接；"
                    f"可 `python -m pip install DBUtils` 启用池化",
                    flush=True,
                )
                return _fresh_conn(cfg) if kind == "default" else _fresh_conn_dict(cfg)
        return pool.connection()
    except Exception as e:
        print(f"[WB DB] 连接失败: {e}", flush=True)
        return None


def get_pooled_conn():
    """默认 cursor 的池化连接；未配置 / 连接失败返回 None。"""
    return _get_from_pool("default")


def get_pooled_conn_dict():
    """DictCursor 池化连接；未配置 / 连接失败返回 None。"""
    return _get_from_pool("dict")


def _collapse_user_item_prefixed_columns(out: dict) -> None:
    """
    SELECT c.*, ui.`title`, ... 时 PyMySQL DictCursor 对重名列：先出现的为裸名（来自 c），
    后出现为「表名.列名」。裸名 title/dim_length/weight 等会一直是总表采集值，用户编辑在用户表 ui，须用 ui 覆盖。
    表名与 MySQL 元数据一致，可能大小写与常量不同，故按「首段 == USER_ITEM_TABLE」不区分大小写匹配。
    """
    tnorm = USER_ITEM_TABLE.lower()
    # 某些驱动/元数据场景下，DictCursor 重名列前缀可能是表别名 ui，而不是物理表名。
    tnorm_aliases = {tnorm, "ui"}
    to_del: list[str] = []
    for k in list(out.keys()):
        if not isinstance(k, str) or "." not in k:
            continue
        tname, col = k.split(".", 1)
        if tname.lower() not in tnorm_aliases:
            continue
        out[col] = out[k]
        to_del.append(k)
    for k in to_del:
        del out[k]


CHARC_LABEL_ZH_TABLE = "wb_charc_label_zh"
CONTENT_DIRECTORY_CACHE_TABLE = "wb_content_directory_cache"
# 浏览器页「搜索 catalog」批量采集：批次 + 每任务 nm 列表
BROWSER_SEARCH_COLLECT_RUN_TABLE = "wb_browser_search_collect_run"
BROWSER_SEARCH_COLLECT_TASK_TABLE = "wb_browser_search_collect_task"
# 网页「第三方选品」等提交的 nm 批次：桌面端点「刷新列队」拉取并入本地任务
COLLECT_NM_QUEUE_TASK_TABLE = "wb_collect_nm_queue_task"
# 网页「采集wb」按用户的列队：服务端 worker 用每个用户自己的 Cookie 拉 v18/search + card.json
WB_COLLECT_TASK_TABLE = "wb_collect_tasks"
SHOP_PRODUCT_SYNC_RUN_TABLE = "wb_shop_product_sync_run"
SHOP_PRODUCT_TABLE = "wb_shop_products"
# moveNm 合并提交后本地待同步：同步后组内 imt 均等于 target_imt 则整批删除
SHOP_MERGE_PENDING_TABLE = "wb_shop_merge_pending"
EXCEL_TASK_REMARK_TABLE = "wb_excel_task_remark"
EXCEL_TASK_STORE_TABLE = "wb_excel_tasks"
# 按自然日（YYYYMMDD）全局单调递增的序号底（与 uk_task_id 全局唯一一致；删除任务后不回退）
EXCEL_TASK_ID_SEQ_TABLE = "wb_excel_task_id_seq"
FBS_ASSEMBLY_ORDER_TABLE = "wb_fbs_assembly_orders"
FBS_SUPPLY_TABLE = "wb_fbs_supplies"
FBS_SYNC_RUN_TABLE = "wb_fbs_sync_run"
# 全站共享：WB 末级类目 subject_id → 外包装尺寸/毛重（DeepSeek 估过后写入，供批量估包与后续商品复用）
SUBJECT_PACKAGE_DIMS_TABLE = "wb_subject_package_dims"
# Marketplace GET /api/v3/offices 备选网点目录（设置页拉取后写入，选品市场地区列读此表）
OFFICE_CATALOG_TABLE = "wb_office_catalog"
# GET /api/v3/warehouses 已绑定卖家仓（商品 sizes 里 wh 多为 warehouse_id，不是 offices 的 id）
WAREHOUSE_CATALOG_TABLE = "wb_warehouse_catalog"
# 总表 nm_id ↔ wh_id（从 sizes_json/raw_json 解析），供选品市场按仓/地区 EXISTS 筛选走索引
COLLECTED_PRODUCT_WH_TABLE = "wb_collected_product_wh"
INTERNAL_MIGRATIONS_TABLE = "wb_internal_migrations"

# card.json 全量快照最大长度（longtext 理论更大，控制单行体积）
_MAX_CARD_JSON_SNAPSHOT = 6 * 1024 * 1024
# v4 product 中未单独建列的字段打包 JSON 上限
_MAX_V4_SUPPLEMENT = 512 * 1024
# seller-info 快照缓存秒数（同一采集批次大量 nm 时减少重复请求）
_COLLECT_SELLER_SNAPSHOT_TTL_SEC = 300.0
# charcs 按 (subject_id, locale) 缓存（同款多 SKU 共用类目模板，避免每个 nm 都打 Content API）
_charcs_cache_lock = threading.Lock()
_charcs_schema_cache: dict[tuple[int, str], dict] = {}  # (sid, loc_key) -> {"t": monotonic, "json": str}


def _charcs_cache_ttl_sec() -> float:
    try:
        return max(60.0, float(os.environ.get("WB_CHARCS_CACHE_TTL", "3600")))
    except ValueError:
        return 3600.0


def clear_charcs_schema_cache(subject_id: int | None = None) -> None:
    """
    清空 charcs 内存缓存。subject_id 为 None 时清空全部。
    （类目模板极少变；若 WB 侧更新属性结构可调用或重启进程。）
    """
    with _charcs_cache_lock:
        if subject_id is None:
            _charcs_schema_cache.clear()
            return
        try:
            sid = int(subject_id)
        except (TypeError, ValueError):
            return
        for k in list(_charcs_schema_cache.keys()):
            if isinstance(k, tuple) and len(k) >= 1 and k[0] == sid:
                _charcs_schema_cache.pop(k, None)


_seller_snap_lock = threading.Lock()
_seller_snap_cache: dict = {"t": 0.0, "json": None, "data": {}}

# v4 已在表中有独立列或 raw_json 已覆盖的常见键，剩余打包进 v4_product_supplement_json
_V4_PRODUCT_CORE_KEYS = frozenset(
    {
        "id",
        "root",
        "name",
        "brand",
        "brandId",
        "entity",
        "subjectId",
        "subjectParentId",
        "volume",
        "weight",
        "sizes",
        "pics",
        "description",
        "compositions",
        "colors",
        "skus",
        "price",
    }
)

# v4 里可辅助对照发布 characteristics 的字段（整段仍见 raw_json）
_CATALOG_ATTR_KEYS = (
    "description",
    "compositions",
    "options",
    "colors",
    "groupedOptions",
    "fullName",
    "legalName",
    "matchId",
    "typeName",
    "contents",
    "ingredients",
    "needKiz",
)


def _migrate_publish_columns(conn):
    """为发布相关字段增加列（旧表兼容）。不用 AFTER，避免依赖上一列是否已存在。"""
    steps = [
        (
            "description",
            "ADD COLUMN `description` mediumtext DEFAULT NULL COMMENT '商品描述(映射发布 description)'",
        ),
        (
            "compositions_json",
            "ADD COLUMN `compositions_json` mediumtext DEFAULT NULL COMMENT 'v4 成分信息 JSON'",
        ),
        (
            "charcs_schema_json",
            "ADD COLUMN `charcs_schema_json` mediumtext DEFAULT NULL COMMENT '类目属性模板 JSON（content/object/charcs）'",
        ),
        (
            "catalog_attrs_json",
            "ADD COLUMN `catalog_attrs_json` mediumtext DEFAULT NULL COMMENT 'v4 采集属性摘录 JSON（options 等）'",
        ),
        (
            "product_specs_kv_json",
            "ADD COLUMN `product_specs_kv_json` mediumtext DEFAULT NULL COMMENT '商详页特征表键值 JSON(WB侧属性)'",
        ),
        (
            "card_create_date_utc",
            "ADD COLUMN `card_create_date_utc` datetime(6) DEFAULT NULL COMMENT 'card.json 创建时间（UTC）'",
        ),
        (
            "card_update_date_utc",
            "ADD COLUMN `card_update_date_utc` datetime(6) DEFAULT NULL COMMENT 'card.json 更新时间（UTC）'",
        ),
    ]
    for col_name, alter_tail in steps:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {alter_tail}")
            conn.commit()
        except Exception:
            pass


def _description_from_v4(p: dict):
    d = (p.get("description") or "").strip()
    if d:
        return d
    comp = p.get("compositions")
    if isinstance(comp, list):
        lines = []
        for x in comp:
            if isinstance(x, str) and x.strip():
                lines.append(x.strip())
            elif isinstance(x, dict):
                lines.append(json.dumps(x, ensure_ascii=False))
        if lines:
            return "\n".join(lines)
    return None


def _compositions_json_str(p: dict):
    c = p.get("compositions")
    if c is None:
        return None
    try:
        return json.dumps(c, ensure_ascii=False)
    except TypeError:
        return None


def _catalog_attrs_json_str(p: dict):
    out = {}
    for k in _CATALOG_ATTR_KEYS:
        if k in p and p[k] is not None:
            out[k] = p[k]
    if not out:
        return None
    try:
        return json.dumps(out, ensure_ascii=False)
    except TypeError:
        return None


# MySQL BIGINT 有符号范围；card.json 的 brand_hash 常为十六进制串（含字母），不能写入 brand_id 列
_BIGINT_MIN = -(2**63)
_BIGINT_MAX = 2**63 - 1


def _normalize_mysql_bigint_brand_id(val):
    """
    仅当值为可安全写入 `brand_id` BIGINT 列的整数时返回 int，否则返回 None。
    WB card 的 selling.brand_hash 等非纯数字 ID 会返回 None，避免 Data truncated。
    """
    if val is None:
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        if _BIGINT_MIN <= val <= _BIGINT_MAX:
            return val
        return None
    if isinstance(val, float):
        if val != val:  # NaN
            return None
        if val == int(val):
            return _normalize_mysql_bigint_brand_id(int(val))
        return None
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit() or (s[0] == "-" and s[1:].isdigit()):
        try:
            i = int(s)
            if _BIGINT_MIN <= i <= _BIGINT_MAX:
                return i
        except (ValueError, OverflowError):
            pass
    return None


def _description_merged_v4_card(p: dict, card: dict | None):
    """描述：优先 v4，否则 card.json 的 description（卖家 Описание）。"""
    d = _description_from_v4(p)
    if d and str(d).strip():
        return (str(d).strip())[: 16 * 1024 * 1024]
    if isinstance(card, dict):
        c = (card.get("description") or "").strip()
        if c:
            return c[: 16 * 1024 * 1024]
    return None


def _compositions_merged_json_str(p: dict, card: dict | None):
    cj = _compositions_json_str(p)
    if cj:
        return cj
    if isinstance(card, dict) and card.get("compositions") is not None:
        try:
            return json.dumps(card["compositions"], ensure_ascii=False)
        except TypeError:
            pass
    return None


def _v4_product_supplement_json_str(p: dict) -> str | None:
    """v4 product 对象中未单独落库的键，打包 JSON（便于查物流/促销等线索）。"""
    if not isinstance(p, dict):
        return None
    rest = {k: v for k, v in p.items() if k not in _V4_PRODUCT_CORE_KEYS}
    if not rest:
        return None
    try:
        s = json.dumps(rest, ensure_ascii=False)
    except TypeError:
        return None
    if len(s) > _MAX_V4_SUPPLEMENT:
        s = s[:_MAX_V4_SUPPLEMENT]
    return s


def _get_collect_seller_snapshot() -> tuple[str | None, dict]:
    """
    拉取当前配置 Token 对应卖家信息（采集侧账号/店铺快照）。
    带短时缓存；无 Token 或失败返回 (None, {})。
    """
    now = time.monotonic()
    with _seller_snap_lock:
        if (
            now - float(_seller_snap_cache.get("t") or 0) < _COLLECT_SELLER_SNAPSHOT_TTL_SEC
            and _seller_snap_cache.get("json") is not None
        ):
            return _seller_snap_cache["json"], dict(_seller_snap_cache.get("data") or {})

    info_json: str | None = None
    data: dict = {}
    try:
        try:
            try:
                from wb.config import get_api_token
            except Exception:
                try:
                    from .config import get_api_token
                except Exception:
                    from config import get_api_token
            from wb_api import get_seller_info
        except ImportError:
            from .config import get_api_token
            from .wb_api import get_seller_info

        tok = get_api_token()
        if tok:
            r = get_seller_info(tok)
            if r.get("success") and isinstance(r.get("data"), dict):
                data = r["data"]
                try:
                    info_json = json.dumps(data, ensure_ascii=False)
                except TypeError:
                    info_json = None
                if info_json and len(info_json) > 4 * 1024 * 1024:
                    info_json = info_json[: 4 * 1024 * 1024]
    except Exception:
        pass

    with _seller_snap_lock:
        _seller_snap_cache["t"] = time.monotonic()
        _seller_snap_cache["json"] = info_json
        _seller_snap_cache["data"] = dict(data)
    return info_json, data


def _extract_collect_seller_row_fields(info: dict) -> dict:
    """从 seller-info 字典拆出可检索列（字段名随 WB 接口版本可能略有差异，做多键兜底）。"""
    if not isinstance(info, dict):
        return {
            "collect_shop_trade_mark": None,
            "collect_seller_juridical_address": None,
            "collect_seller_fact_address": None,
            "collect_seller_country_hint": None,
        }
    tm = (
        info.get("tradeMark")
        or info.get("trade_mark")
        or info.get("name")
        or info.get("corName")
        or info.get("supplierName")
        or ""
    )
    tm = str(tm).strip()[:500] if tm else None
    jur = (
        info.get("jureAddress")
        or info.get("juridicalAddress")
        or info.get("legalAddress")
        or info.get("jurAddress")
        or ""
    )
    jur = str(jur).strip()[:2000] if jur else None
    fact = info.get("factAddress") or info.get("fact_address") or info.get("fact") or ""
    fact = str(fact).strip()[:2000] if fact else None
    country = (
        info.get("countryCode")
        or info.get("country")
        or info.get("countryName")
        or ""
    )
    country = str(country).strip()[:64] if country else None
    return {
        "collect_shop_trade_mark": tm,
        "collect_seller_juridical_address": jur,
        "collect_seller_fact_address": fact,
        "collect_seller_country_hint": country,
    }


def _apply_card_json_weight_volume_to_row(row: dict) -> None:
    """
    读取/展示用：若 weight、volume 为空，从已解析的 card_json.options 等补全（不覆盖已保存值）。
    """
    if not isinstance(row, dict):
        return
    card = row.get("card_json")
    if isinstance(card, str) and card.strip():
        try:
            card = json.loads(card)
            row["card_json"] = card
        except json.JSONDecodeError:
            card = None
    if not isinstance(card, dict):
        return

    def _num_empty(col: str) -> bool:
        v = row.get(col)
        if v is None:
            return True
        if isinstance(v, str) and not str(v).strip():
            return True
        try:
            return float(v) <= 0
        except (TypeError, ValueError):
            return False

    ex = extract_weight_volume_from_wildberries_card_json(card)
    if _num_empty("weight"):
        wk = ex.get("weight_kg")
        if wk is not None and float(wk) >= 0.001:
            row["weight"] = float(wk)
    if _num_empty("volume"):
        vc = ex.get("volume_cm3")
        if vc is not None and int(vc) > 0:
            row["volume"] = int(vc)


def _card_snapshot_db_fields(card: dict | None) -> dict:
    """从 card.json 拆出独立列 + 分段 JSON。"""
    empty = {
        "card_json": None,
        "vendor_code": None,
        "imt_id": None,
        "product_slug": None,
        "card_subj_name": None,
        "card_subj_root_name": None,
        "card_sizes_table_json": None,
        "card_selling_json": None,
        "card_media_json": None,
        "card_certificate_json": None,
        "card_colors_meta_json": None,
        "card_data_json": None,
        "card_flags_json": None,
    }
    if not isinstance(card, dict):
        return empty
    out = dict(empty)
    try:
        raw = json.dumps(card, ensure_ascii=False)
        if len(raw) > _MAX_CARD_JSON_SNAPSHOT:
            raw = raw[:_MAX_CARD_JSON_SNAPSHOT]
        out["card_json"] = raw
    except TypeError:
        pass
    vc = card.get("vendor_code") or card.get("vendorCode")
    if vc:
        out["vendor_code"] = str(vc).strip()[:256] or None
    try:
        imt = card.get("imt_id") or card.get("imtId")
        if imt is not None and str(imt).strip():
            out["imt_id"] = int(imt)
    except (TypeError, ValueError):
        pass
    slug = card.get("slug")
    if slug:
        out["product_slug"] = str(slug).strip()[:512] or None
    sn = card.get("subj_name") or card.get("subjName")
    srn = card.get("subj_root_name") or card.get("subjRootName")
    if sn:
        out["card_subj_name"] = str(sn).strip()[:400] or None
    if srn:
        out["card_subj_root_name"] = str(srn).strip()[:400] or None

    def _dump_part(key: str) -> str | None:
        v = card.get(key)
        if v is None:
            return None
        try:
            s = json.dumps(v, ensure_ascii=False)
            return s[: 4 * 1024 * 1024] if len(s) > 4 * 1024 * 1024 else s
        except TypeError:
            return None

    out["card_sizes_table_json"] = _dump_part("sizes_table")
    out["card_selling_json"] = _dump_part("selling")
    out["card_media_json"] = _dump_part("media")
    out["card_certificate_json"] = _dump_part("certificate")
    try:
        colors_meta = {
            k: card.get(k)
            for k in ("nm_colors_names", "colors", "full_colors", "contents")
            if k in card and card.get(k) is not None
        }
        if colors_meta:
            out["card_colors_meta_json"] = json.dumps(colors_meta, ensure_ascii=False)[
                : 4 * 1024 * 1024
            ]
    except TypeError:
        pass
    out["card_data_json"] = _dump_part("data")
    flags = {}
    for k in (
        "need_kiz",
        "needKiz",
        "user_flags",
        "userFlags",
        "has_rich",
        "hasRich",
        "enable_tags",
        "has_photo_tags",
        "has_seller_recommendations",
    ):
        if k in card and card[k] is not None:
            flags[k] = card[k]
    if flags:
        try:
            out["card_flags_json"] = json.dumps(flags, ensure_ascii=False)
        except TypeError:
            pass
    return out


def row_created_date_for_vendor_code(row: dict) -> datetime.date:
    """采集记录创建日（卖家编码中间段 YYYYMMDD）；无法解析时用当天日期。"""
    v = row.get("created_at")
    if v is None:
        return datetime.date.today()
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        s = v.strip()
        if len(s) >= 10:
            try:
                return datetime.datetime.strptime(s[:10], "%Y-%m-%d").date()
            except ValueError:
                pass
    return datetime.date.today()


def format_vendor_code_shop_date_nm(*, shop_row_id: int, d: datetime.date, nm_id: int) -> str:
    """卖家编码：wb_user_shops.id + YYYYMMDD + 采集上家 nm_id（纯数字拼接）。"""
    sid = int(shop_row_id)
    n = int(nm_id)
    if sid <= 0 or n <= 0:
        return ""
    return f"{sid}{d.strftime('%Y%m%d')}{n}"


def vendor_code_for_collect_product_row(shop_row_id: int, row: dict, nm_id: int | None = None) -> str:
    """由店铺表主键、行创建日、nm_id 生成卖家编码。"""
    try:
        nmid = int(nm_id if nm_id is not None else row.get("nm_id") or 0)
    except (TypeError, ValueError):
        return ""
    return format_vendor_code_shop_date_nm(
        shop_row_id=int(shop_row_id),
        d=row_created_date_for_vendor_code(row),
        nm_id=nmid,
    )[:256]


def is_platform_vendor_code(v: str, nm_id: int) -> bool:
    """
    平台卖家编码：纯数字，末尾为 nm_id，前段为店铺 id + 8 位日期 YYYYMMDD。
    """
    t = (v or "").strip()
    if not t or not t.isdigit():
        return False
    try:
        n = int(nm_id)
    except (TypeError, ValueError):
        return False
    if n <= 0:
        return False
    ns = str(n)
    if not t.endswith(ns):
        return False
    rest = t[: -len(ns)]
    if len(rest) < 9:
        return False
    date_part = rest[-8:]
    shop_part = rest[:-8]
    if len(date_part) != 8 or not date_part.isdigit():
        return False
    if not shop_part or not shop_part.isdigit():
        return False
    try:
        datetime.datetime.strptime(date_part, "%Y%m%d")
    except ValueError:
        return False
    return int(shop_part) > 0


def _migrate_package_dims_publish_nm(conn):
    """包装长宽高（cm）与卖家 nmID 挂图兜底。"""
    steps = [
        (
            "dim_length",
            "ADD COLUMN `dim_length` decimal(10,2) DEFAULT NULL COMMENT '包装长cm'",
        ),
        (
            "dim_width",
            "ADD COLUMN `dim_width` decimal(10,2) DEFAULT NULL COMMENT '包装宽cm'",
        ),
        (
            "dim_height",
            "ADD COLUMN `dim_height` decimal(10,2) DEFAULT NULL COMMENT '包装高cm'",
        ),
        (
            "publish_seller_nm_id",
            "ADD COLUMN `publish_seller_nm_id` bigint DEFAULT NULL COMMENT '卖家nmID挂图兜底'",
        ),
    ]
    for _col, alter_tail in steps:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {alter_tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_extended_collect_fields(conn):
    """card 全量、卖家快照、v4 补充字段等。"""
    steps = [
        (
            "card_json",
            "ADD COLUMN `card_json` longtext COMMENT 'card.json快照(截断)'",
        ),
        (
            "vendor_code",
            "ADD COLUMN `vendor_code` varchar(256) DEFAULT NULL COMMENT '卖家货号（vendor_code）'",
        ),
        ("imt_id", "ADD COLUMN `imt_id` bigint DEFAULT NULL"),
        (
            "product_slug",
            "ADD COLUMN `product_slug` varchar(512) DEFAULT NULL COMMENT '商品 slug 标识'",
        ),
        ("card_subj_name", "ADD COLUMN `card_subj_name` varchar(400) DEFAULT NULL COMMENT 'card 类目名称'"),
        ("card_subj_root_name", "ADD COLUMN `card_subj_root_name` varchar(400) DEFAULT NULL COMMENT 'card 顶级类目名称'"),
        (
            "card_sizes_table_json",
            "ADD COLUMN `card_sizes_table_json` longtext COMMENT 'card 尺码表 JSON（sizes_table）'",
        ),
        (
            "card_selling_json",
            "ADD COLUMN `card_selling_json` mediumtext COMMENT 'card 销售信息 JSON（selling/supplier 等）'",
        ),
        ("card_media_json", "ADD COLUMN `card_media_json` mediumtext COMMENT 'card 媒体信息 JSON'"),
        ("card_certificate_json", "ADD COLUMN `card_certificate_json` mediumtext COMMENT 'card 证书信息 JSON'"),
        ("card_colors_meta_json", "ADD COLUMN `card_colors_meta_json` mediumtext COMMENT 'card 颜色元信息 JSON'"),
        ("card_data_json", "ADD COLUMN `card_data_json` mediumtext COMMENT 'card 业务数据 JSON'"),
        ("card_flags_json", "ADD COLUMN `card_flags_json` mediumtext COMMENT 'card 标记位 JSON'"),
        (
            "v4_product_supplement_json",
            "ADD COLUMN `v4_product_supplement_json` longtext COMMENT 'v4 商品未拆列补充字段 JSON'",
        ),
        (
            "collect_shop_trade_mark",
            "ADD COLUMN `collect_shop_trade_mark` varchar(500) DEFAULT NULL COMMENT '店铺名/商标'",
        ),
        (
            "collect_seller_juridical_address",
            "ADD COLUMN `collect_seller_juridical_address` varchar(2000) DEFAULT NULL COMMENT '法人/注册地址'",
        ),
        (
            "collect_seller_fact_address",
            "ADD COLUMN `collect_seller_fact_address` varchar(2000) DEFAULT NULL COMMENT '实际地址'",
        ),
        (
            "collect_seller_country_hint",
            "ADD COLUMN `collect_seller_country_hint` varchar(64) DEFAULT NULL COMMENT '国家或本土线索'",
        ),
        (
            "product_video_json",
            "ADD COLUMN `product_video_json` mediumtext COMMENT '编辑页视频：card索引/自定义URL/本地上传名'",
        ),
    ]
    for _col, alter_tail in steps:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {alter_tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_collect_trace_fields(conn):
    """采集溯源字段：来源平台 + 采集入口类型/值。"""
    steps = [
        (
            "source_platform",
            "ADD COLUMN `source_platform` varchar(32) DEFAULT 'wb' COMMENT '采集来源平台（如 wb/taobao）'",
        ),
        (
            "collect_entry_type",
            "ADD COLUMN `collect_entry_type` varchar(64) DEFAULT NULL COMMENT '采集入口类型（keyword/category/url/manual）'",
        ),
        (
            "collect_entry_value",
            "ADD COLUMN `collect_entry_value` varchar(1000) DEFAULT NULL COMMENT '采集入口值（关键词/类目/链接等）'",
        ),
    ]
    for _col, alter_tail in steps:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {alter_tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_collected_column_comments_zh(conn):
    """将总表关键字段备注统一为中文（兼容已存在列）。"""
    alters = [
        "MODIFY COLUMN `compositions_json` mediumtext DEFAULT NULL COMMENT 'v4 成分信息 JSON'",
        "MODIFY COLUMN `charcs_schema_json` mediumtext DEFAULT NULL COMMENT '类目属性模板 JSON（content/object/charcs）'",
        "MODIFY COLUMN `catalog_attrs_json` mediumtext DEFAULT NULL COMMENT 'v4 采集属性摘录 JSON（options 等）'",
        "MODIFY COLUMN `product_specs_kv_json` mediumtext DEFAULT NULL COMMENT '商详页特征表键值 JSON（WB 侧属性）'",
        "MODIFY COLUMN `card_create_date_utc` datetime(6) DEFAULT NULL COMMENT 'card.json 创建时间（UTC）'",
        "MODIFY COLUMN `card_update_date_utc` datetime(6) DEFAULT NULL COMMENT 'card.json 更新时间（UTC）'",
        "MODIFY COLUMN `vendor_code` varchar(256) DEFAULT NULL COMMENT '卖家货号（vendor_code）'",
        "MODIFY COLUMN `product_slug` varchar(512) DEFAULT NULL COMMENT '商品 slug 标识'",
        "MODIFY COLUMN `card_subj_name` varchar(400) DEFAULT NULL COMMENT 'card 类目名称'",
        "MODIFY COLUMN `card_subj_root_name` varchar(400) DEFAULT NULL COMMENT 'card 顶级类目名称'",
        "MODIFY COLUMN `card_sizes_table_json` longtext COMMENT 'card 尺码表 JSON（sizes_table）'",
        "MODIFY COLUMN `card_selling_json` mediumtext COMMENT 'card 销售信息 JSON（selling/supplier 等）'",
        "MODIFY COLUMN `card_media_json` mediumtext COMMENT 'card 媒体信息 JSON'",
        "MODIFY COLUMN `card_certificate_json` mediumtext COMMENT 'card 证书信息 JSON'",
        "MODIFY COLUMN `card_colors_meta_json` mediumtext COMMENT 'card 颜色元信息 JSON'",
        "MODIFY COLUMN `card_data_json` mediumtext COMMENT 'card 业务数据 JSON'",
        "MODIFY COLUMN `card_flags_json` mediumtext COMMENT 'card 标记位 JSON'",
        "MODIFY COLUMN `v4_product_supplement_json` longtext COMMENT 'v4 商品未拆列补充字段 JSON'",
        "MODIFY COLUMN `source_platform` varchar(32) DEFAULT 'wb' COMMENT '采集来源平台（如 wb/taobao）'",
        "MODIFY COLUMN `collect_entry_type` varchar(64) DEFAULT NULL COMMENT '采集入口类型（keyword/category/url/manual）'",
        "MODIFY COLUMN `collect_entry_value` varchar(1000) DEFAULT NULL COMMENT '采集入口值（关键词/类目/链接等）'",
    ]
    for alter_tail in alters:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {alter_tail}")
            conn.commit()
        except Exception:
            pass


def _parse_card_iso_datetime_utc_naive(s):
    """
    解析 card.json 的 ISO8601 时间（末尾 Z 为 UTC），返回 naive UTC 的 datetime，供 MySQL datetime(6) 写入。
    """
    if s is None:
        return None
    if not isinstance(s, str):
        s = str(s).strip()
    else:
        s = s.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _fetch_charcs_schema_json(subject_id):
    """
    返回 (json_str, error_msg)。无 Token 或失败时 json 为 None。
    按 subject_id 带 TTL 内存缓存（默认 3600s，环境变量 WB_CHARCS_CACHE_TTL），
    同款多 nm 只打一次 Content charcs 接口。
    """
    if subject_id is None:
        return None, ""
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return None, ""

    try:
        try:
            try:
                from wb.config import get_api_token
            except Exception:
                try:
                    from .config import get_api_token
                except Exception:
                    from config import get_api_token
            from wb_api import get_content_api_locale, get_subject_charcs
        except ImportError:
            from .config import get_api_token
            from .wb_api import get_content_api_locale, get_subject_charcs

        loc = get_content_api_locale()
        loc_key = loc if loc else ""

        ttl = _charcs_cache_ttl_sec()
        now = time.monotonic()
        cache_key = (sid, loc_key)
        with _charcs_cache_lock:
            hit = _charcs_schema_cache.get(cache_key)
            if hit and (now - float(hit.get("t") or 0)) < ttl:
                js = hit.get("json")
                if isinstance(js, str) and js.strip():
                    return js, ""

        tok = get_api_token()
        if not tok:
            return None, "未配置 API Token，跳过 charcs"
        r = get_subject_charcs(tok, sid)
        if not r.get("success") or r.get("data") is None:
            return None, r.get("error") or "charcs 无数据"
        out = json.dumps(r["data"], ensure_ascii=False)
        with _charcs_cache_lock:
            _charcs_schema_cache[cache_key] = {"t": time.monotonic(), "json": out}
        return out, ""
    except Exception as e:
        return None, str(e)


def _get_conn():
    """获取 MySQL 连接（走进程级连接池）。未配置或取不到返回 None。"""
    return get_pooled_conn()


WB_SUBJECT_NODES_TABLE = "wb_subject_nodes"


def subject_display_text(
    subject_id: int | None,
    *,
    subject_name_zh: str | None = None,
    subject_name_raw: str | None = None,
) -> str:
    """
    与选品市场 / 采集列表 subject_display 一致：优先中文名（wb_subject_nodes.name_zh），
    否则 WB 原文类目名，再否则数字 subject_id。
    """
    zh = (subject_name_zh or "").strip()
    raw = (subject_name_raw or "").strip()
    best = zh if zh else raw
    if best:
        return best[:500]
    if subject_id is not None:
        return str(subject_id)
    return "—"


def map_subject_ids_to_name_zh(subject_ids: list[int]) -> dict[int, str]:
    """批量查询叶子类目 id → name_zh（仅非空中文名）。"""
    uniq: list[int] = []
    seen: set[int] = set()
    for x in subject_ids:
        try:
            xi = int(x)
        except (TypeError, ValueError):
            continue
        if xi > 0 and xi not in seen:
            seen.add(xi)
            uniq.append(xi)
    if not uniq:
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, str] = {}
    chunk = 800
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for i in range(0, len(uniq), chunk):
                part = uniq[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `id`, `name_zh`
                    FROM `{WB_SUBJECT_NODES_TABLE}`
                    WHERE `id` IN ({ph})
                    """,
                    tuple(part),
                )
                for row in cur.fetchall() or []:
                    if not row:
                        continue
                    oid, nz = row[0], row[1]
                    if nz is None:
                        continue
                    t = str(nz).strip()
                    if t:
                        out[int(oid)] = t
        return out
    except Exception as e:
        print(f"[WB DB] map_subject_ids_to_name_zh 失败: {e}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def load_wb_subject_nodes_dict():
    """
    从表 wb_subject_nodes 读出全部节点，形状与 wb_subject_catalog.json 的 nodes 单项一致：id, parent_id, name_*, parent_name_*。
    连接失败、表不存在、无行时返回 None（由 api 回退到 JSON 文件）。
    """
    conn = _get_conn()
    if not conn:
        return None
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id`, `parent_id`, `name_ru`, `name_zh`, `parent_name_ru`, `parent_name_zh`
                FROM `{WB_SUBJECT_NODES_TABLE}`
                """
            )
            rows = cur.fetchall()
    except Exception as e:
        print(f"[WB DB] 读取 {WB_SUBJECT_NODES_TABLE} 失败: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass

    if not rows:
        return None
    out = {}
    for row in rows:
        oid, pid, nr, nz, pnr, pnz = row
        oid = int(oid)
        out[oid] = {
            "id": oid,
            "parent_id": int(pid) if pid is not None else None,
            "name_ru": nr,
            "name_zh": nz,
            "parent_name_ru": pnr,
            "parent_name_zh": pnz,
        }
    return out


def wb_subject_children_index(nodes: dict[int, dict]) -> dict[int, list[int]]:
    """parent_id -> 直接子节点 id 列表（含父行不在 nodes 中的虚拟文件夹）。"""
    ch: dict[int, list[int]] = {}
    for oid, n in nodes.items():
        pid = n.get("parent_id")
        if pid is None:
            continue
        try:
            p = int(pid)
        except (TypeError, ValueError):
            continue
        ch.setdefault(p, []).append(int(oid))
    return ch


def wb_subject_leaf_ids_under(nodes: dict[int, dict], root_id: int) -> list[int]:
    """
    某节点下全部「叶子 subject」（无子级的 id），用于类目多选展开父级。
    root_id 可为虚拟文件夹（仅作为 parent_id 出现在子节点上）。
    """
    ch = wb_subject_children_index(nodes)
    out: list[int] = []

    def walk(nid: int) -> None:
        subs = ch.get(nid, [])
        if not subs:
            if nid in nodes:
                out.append(nid)
            return
        for c in sorted(subs):
            walk(c)

    walk(int(root_id))
    return out


def init_table(conn):
    """创建采集表（不存在时）。成功跑通一次后进程内跳过，避免每次列表请求重复 ALTER/MODIFY。"""
    global _wb_schema_ready
    if _wb_schema_ready:
        return
    with _wb_schema_init_lock:
        if _wb_schema_ready:
            return
        if _init_table_migrations(conn):
            _wb_schema_ready = True


def prewarm_schema() -> None:
    """
    在 HTTP 开始接受连接前调用一次：建立连接并跑完 init_table。
    避免多线程首个请求在 _wb_schema_init_lock 上串行排队（表现为 collected-counts 等 cumulative 数十秒）。
    顺便预热选品市场总表行数缓存，使第一次打开选品市场就能立即看到「共 N 条」。
    同时启动后台 pool keepalive，防止远端 wait_timeout 静默掐断池中长闲连接。
    """
    # 启动 keepalive（幂等，会自己跳过重复启动）
    try:
        _start_pool_keepalive_once()
    except Exception as e_ka:
        print(f"[WB DB] keepalive 启动失败（不影响主流程）: {e_ka}", flush=True)
    conn = _get_conn()
    if not conn:
        return
    try:
        t0 = time.perf_counter()
        init_table(conn)
        print(f"[WB DB] prewarm_schema {(time.perf_counter() - t0) * 1000.0:.0f}ms", flush=True)
        try:
            sm_sql = f"SELECT COUNT(*) AS c FROM `{TABLE_NAME}`"
            t1 = time.perf_counter()
            with conn.cursor() as cur:
                cur.execute(sm_sql)
                row = cur.fetchone() or {}
                n = int(row.get("c") if isinstance(row, dict) else (row[0] if row else 0) or 0)
            _sm_count_cache_put(sm_sql, (), n)
            print(
                f"[WB DB] prewarm_sm_total {(time.perf_counter() - t1) * 1000.0:.0f}ms total={n}",
                flush=True,
            )
        except Exception as e:
            print(f"[WB DB] prewarm_sm_total 跳过: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_internal_migrations_table_early(conn) -> None:
    """尽早创建内部迁移表；须在依赖门禁的迁移（如 _backfill_collect_stage）之前调用。"""
    sql_mig = f"""
    CREATE TABLE IF NOT EXISTS `{INTERNAL_MIGRATIONS_TABLE}` (
      `k` VARCHAR(64) NOT NULL,
      `done_at` DATETIME NOT NULL,
      PRIMARY KEY (`k`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性结构/数据迁移标记';
    """
    with conn.cursor() as cur:
        cur.execute(sql_mig)
    conn.commit()


def _mysql_index_exists(conn, table: str, index_name: str) -> bool:
    """当前库下表是否已有指定索引名（用于跳过重复的 ALTER ADD KEY）。"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = %s AND index_name = %s LIMIT 1",
            (table, index_name),
        )
        return cur.fetchone() is not None


def _init_table_migrations(conn) -> bool:
    """执行建表与迁移；成功返回 True，失败打印后返回 False（与旧版 init_table 一致不向外抛）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{TABLE_NAME}` (
      `id` int unsigned NOT NULL AUTO_INCREMENT,
      `nm_id` bigint NOT NULL COMMENT 'WB 商品 nmID',
      `root_id` bigint DEFAULT NULL COMMENT '同款商品 root，多个 SKU 共用一个 root',
      `title` varchar(500) DEFAULT NULL COMMENT '标题',
      `main_image` varchar(600) DEFAULT NULL COMMENT '主图 URL',
      `images_json` text COMMENT '多图 URL 列表 JSON',
      `price_basic` int DEFAULT NULL COMMENT '原价(戈比)',
      `price_product` int DEFAULT NULL COMMENT '售价(戈比)',
      `subject_id` int DEFAULT NULL COMMENT '类目 ID',
      `subject_parent_id` int DEFAULT NULL COMMENT '父类目 ID',
      `entity` varchar(200) DEFAULT NULL COMMENT '类目实体名',
      `brand` varchar(200) DEFAULT NULL COMMENT '品牌',
      `brand_id` bigint DEFAULT NULL COMMENT '品牌 ID',
      `volume` int DEFAULT NULL COMMENT '体积',
      `weight` decimal(10,2) DEFAULT NULL COMMENT '重量',
      `sizes_json` text COMMENT '规格 JSON',
      `raw_json` mediumtext COMMENT 'v4/detail 原始 JSON',
      `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
      `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_nm_id` (`nm_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB 采集商品';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
        _ensure_internal_migrations_table_early(conn)
        # 兼容旧表：若无 root_id 则添加
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` ADD COLUMN `root_id` bigint DEFAULT NULL COMMENT '同款 root' AFTER `nm_id`")
            conn.commit()
        except Exception:
            pass
        _migrate_publish_columns(conn)
        _migrate_collected_auth_user_id(conn)
        _migrate_collected_products_list_indexes(conn)
        _migrate_extended_collect_fields(conn)
        _migrate_collect_trace_fields(conn)
        _migrate_collected_column_comments_zh(conn)
        _migrate_package_dims_publish_nm(conn)
        _ensure_charc_label_zh_table(conn)
        _ensure_content_directory_cache_table(conn)
        _ensure_browser_search_collect_tables(conn)
        _ensure_shop_product_sync_tables(conn)
        _ensure_collected_user_items_table(conn)
        _migrate_collected_user_items_tab_count_indexes(conn)
        _ensure_subject_package_dims_table(conn)
        _ensure_office_catalog_table(conn)
        _ensure_warehouse_catalog_table(conn)
        _ensure_collected_product_wh_table(conn)
        _migrate_collected_product_wh_backfill(conn)
        _migrate_collected_first_wh_id_column(conn)
        _migrate_collected_first_wh_id_backfill(conn)
        return True
    except Exception as e:
        print(f"[WB DB] 建表失败: {e}", flush=True)
        return False


def _ensure_collected_product_wh_table(conn) -> None:
    """选品市场 wh 索引表 + 内部迁移标记表（不存在则创建）。"""
    sql_cpwh = f"""
    CREATE TABLE IF NOT EXISTS `{COLLECTED_PRODUCT_WH_TABLE}` (
      `nm_id` BIGINT NOT NULL,
      `wh_id` BIGINT NOT NULL,
      PRIMARY KEY (`nm_id`, `wh_id`),
      KEY `idx_cpwh_wh_id` (`wh_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='总表 wh 索引：选品市场按仓/地区筛选';
    """
    sql_mig = f"""
    CREATE TABLE IF NOT EXISTS `{INTERNAL_MIGRATIONS_TABLE}` (
      `k` VARCHAR(64) NOT NULL,
      `done_at` DATETIME NOT NULL,
      PRIMARY KEY (`k`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性结构/数据迁移标记';
    """
    with conn.cursor() as cur:
        cur.execute(sql_cpwh)
        cur.execute(sql_mig)
    conn.commit()


def _sync_collected_product_wh_for_nm_cursor(cur, nm_id: int, sizes_json_cell, raw_json_cell) -> None:
    """当前 cursor 所在事务内：重写该 nm 的 wh 索引行（与 merged_wh_ids 语义一致）。"""
    try:
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return
    if nmid <= 0:
        return
    try:
        import wb_office_region_map as _wom
    except ImportError:
        try:
            from wb import wb_office_region_map as _wom
        except ImportError:
            return
    whs = _wom.merged_wh_ids_for_collected_row(
        sizes_json_cell, raw_json_cell, nm_id=nmid
    )
    cur.execute(
        f"DELETE FROM `{COLLECTED_PRODUCT_WH_TABLE}` WHERE `nm_id`=%s",
        (nmid,),
    )
    if not whs:
        return
    rows_ins: list[tuple[int, int]] = []
    for w in whs:
        try:
            wi = int(w)
        except (TypeError, ValueError):
            continue
        if wi > 0:
            rows_ins.append((nmid, wi))
    if rows_ins:
        cur.executemany(
            f"INSERT INTO `{COLLECTED_PRODUCT_WH_TABLE}` (`nm_id`,`wh_id`) VALUES (%s,%s)",
            rows_ins,
        )
    try:
        fw = None
        if whs:
            try:
                t0 = int(whs[0])
            except (TypeError, ValueError):
                t0 = 0
            if t0 > 0:
                fw = t0
        cur.execute(
            f"UPDATE `{TABLE_NAME}` SET `first_wh_id`=%s WHERE `nm_id`=%s",
            (fw, nmid),
        )
    except Exception:
        pass


def _migrate_collected_first_wh_id_column(conn) -> None:
    """选品市场列表：发货仓列用标量，避免每行拉 sizes_json/raw_json。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE `{TABLE_NAME}` ADD COLUMN `first_wh_id` BIGINT DEFAULT NULL "
                f"COMMENT '列表发货仓：sizes/raw 合并后首个 wh，与 merged_wh_ids 首元一致' AFTER `raw_json`"
            )
        conn.commit()
    except Exception:
        pass


def _migrate_collected_first_wh_id_backfill(conn) -> None:
    """一次性：为已有总表行写入 first_wh_id（与 cpwh 语义一致的首个 wh）。"""
    try:
        from pymysql.cursors import DictCursor
    except ImportError:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM `{INTERNAL_MIGRATIONS_TABLE}` WHERE `k`=%s LIMIT 1",
                ("sm_first_wh_list_v1",),
            )
            if cur.fetchone():
                return
    except Exception as e:
        print(f"[WB DB] first_wh_id 迁移检查失败: {e}", flush=True)
        return
    batch = 400
    off = 0
    total_done = 0
    print("[WB DB] first_wh_id 回填开始（选品市场列表瘦身）…", flush=True)
    try:
        import wb_office_region_map as _wom_fw
    except ImportError:
        try:
            from wb import wb_office_region_map as _wom_fw
        except ImportError:
            _wom_fw = None
    if _wom_fw is None:
        print("[WB DB] first_wh_id 回填跳过：无法加载 wb_office_region_map", flush=True)
        return
    try:
        while True:
            with conn.cursor(DictCursor) as cur:
                cur.execute(
                    f"SELECT `nm_id`, `sizes_json`, `raw_json` FROM `{TABLE_NAME}` "
                    "ORDER BY `nm_id` ASC LIMIT %s OFFSET %s",
                    (batch, off),
                )
                rows = cur.fetchall() or []
            if not rows:
                break
            with conn.cursor() as cur:
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    try:
                        nmid = int(r.get("nm_id"))
                    except (TypeError, ValueError):
                        continue
                    if nmid <= 0:
                        continue
                    m = _wom_fw.merged_wh_ids_for_collected_row(
                        r.get("sizes_json"), r.get("raw_json"), nm_id=nmid
                    )
                    fw = None
                    if m:
                        try:
                            t0 = int(m[0])
                        except (TypeError, ValueError):
                            t0 = 0
                        if t0 > 0:
                            fw = t0
                    cur.execute(
                        f"UPDATE `{TABLE_NAME}` SET `first_wh_id`=%s WHERE `nm_id`=%s",
                        (fw, nmid),
                    )
                    total_done += 1
            conn.commit()
            off += batch
            if total_done > 0 and total_done % 4000 == 0:
                print(f"[WB DB] first_wh_id 已处理 {total_done} 行…", flush=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"INSERT IGNORE INTO `{INTERNAL_MIGRATIONS_TABLE}` (`k`,`done_at`) VALUES (%s, NOW())",
                    ("sm_first_wh_list_v1",),
                )
            conn.commit()
        except Exception as _e2:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"[WB DB] first_wh_id 迁移标记: {_e2}", flush=True)
        print(f"[WB DB] first_wh_id 回填完成，共 {total_done} 行", flush=True)
    except Exception as e:
        print(f"[WB DB] first_wh_id 回填失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass


def _migrate_collected_product_wh_backfill(conn) -> None:
    """首次部署：为已有 wb_collected_products 行填充 wb_collected_product_wh（可分批提交）。"""
    try:
        from pymysql.cursors import DictCursor
    except ImportError:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM `{INTERNAL_MIGRATIONS_TABLE}` WHERE `k`=%s LIMIT 1",
                ("cpwh_backfill_v1",),
            )
            if cur.fetchone():
                return
    except Exception as e:
        print(f"[WB DB] cpwh 迁移检查失败: {e}", flush=True)
        return

    batch = 400
    off = 0
    total_done = 0
    print("[WB DB] cpwh 回填开始（选品市场 wh 索引表）…", flush=True)
    try:
        while True:
            with conn.cursor(DictCursor) as cur:
                cur.execute(
                    f"SELECT `nm_id`, `sizes_json`, `raw_json` FROM `{TABLE_NAME}` "
                    "ORDER BY `nm_id` ASC LIMIT %s OFFSET %s",
                    (batch, off),
                )
                rows = cur.fetchall() or []
            if not rows:
                break
            with conn.cursor() as cur:
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    try:
                        nmid = int(r.get("nm_id"))
                    except (TypeError, ValueError):
                        continue
                    if nmid <= 0:
                        continue
                    _sync_collected_product_wh_for_nm_cursor(
                        cur, nmid, r.get("sizes_json"), r.get("raw_json")
                    )
                    total_done += 1
            conn.commit()
            off += batch
            if total_done > 0 and total_done % 4000 == 0:
                print(f"[WB DB] cpwh 已处理 {total_done} 行…", flush=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"INSERT IGNORE INTO `{INTERNAL_MIGRATIONS_TABLE}` (`k`,`done_at`) VALUES (%s, NOW())",
                    ("cpwh_backfill_v1",),
                )
            conn.commit()
        except Exception as _im_e:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"[WB DB] cpwh 迁移标记写入: {_im_e}", flush=True)
        print(f"[WB DB] cpwh 回填完成，共 {total_done} 行", flush=True)
    except Exception as e:
        print(f"[WB DB] cpwh 回填失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass


def _sql_fragment_cpwh_matches_wh_ids(table_alias: str, wh_ids: list[int]) -> tuple[str, list]:
    """
    生成 AND EXISTS(... wh_id IN (...))，参数为 wh_id 列表。
    空列表返回 ("", [])，调用方应视为无匹配。
    """
    if not wh_ids:
        return "", []
    clean: list[int] = []
    seen: set[int] = set()
    for w in wh_ids:
        try:
            i = int(w)
        except (TypeError, ValueError):
            continue
        if i > 0 and i not in seen:
            seen.add(i)
            clean.append(i)
    if not clean:
        return "", []
    ph = ",".join(["%s"] * len(clean))
    frag = (
        f"EXISTS (SELECT 1 FROM `{COLLECTED_PRODUCT_WH_TABLE}` cpwh "
        f"WHERE cpwh.`nm_id` = {table_alias}.`nm_id` AND cpwh.`wh_id` IN ({ph}))"
    )
    return frag, clean


def _ensure_office_catalog_table(conn) -> None:
    """WB 备选 office 目录缓存（与已绑定 warehouses 不同）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{OFFICE_CATALOG_TABLE}` (
      `office_id` BIGINT NOT NULL,
      `name` VARCHAR(640) DEFAULT NULL,
      `address` VARCHAR(1536) DEFAULT NULL,
      `city` VARCHAR(256) DEFAULT NULL,
      `federal_district` VARCHAR(384) DEFAULT NULL,
      `cargo_type` INT DEFAULT NULL,
      `delivery_type` INT DEFAULT NULL,
      `latitude` DOUBLE DEFAULT NULL,
      `longitude` DOUBLE DEFAULT NULL,
      `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`office_id`),
      KEY `idx_office_cat_updated` (`updated_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB Marketplace 备选 office 目录';
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def _ensure_warehouse_catalog_table(conn) -> None:
    """卖家已绑定仓库（Marketplace GET /api/v3/warehouses），与 offices 目录不同。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{WAREHOUSE_CATALOG_TABLE}` (
      `warehouse_id` BIGINT NOT NULL,
      `name` VARCHAR(640) NOT NULL,
      `office_id` BIGINT DEFAULT NULL COMMENT '关联的备选网点 office id，可为空',
      `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`warehouse_id`),
      KEY `idx_wh_cat_office` (`office_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB Marketplace 卖家仓库 wh 映射';
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def upsert_warehouse_catalog_from_norm_rows(rows: list[dict]) -> tuple[int, str | None]:
    """
    规范化行 [{ id, name, office_id }, ...] 写入 wb_warehouse_catalog。
    """
    if not rows:
        return 0, None
    conn = _get_conn()
    if not conn:
        return 0, "数据库未配置"
    try:
        init_table(conn)
        _ensure_warehouse_catalog_table(conn)
        sql = f"""
        INSERT INTO `{WAREHOUSE_CATALOG_TABLE}`
          (`warehouse_id`, `name`, `office_id`)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE
          `name` = VALUES(`name`),
          `office_id` = VALUES(`office_id`)
        """
        n = 0
        with conn.cursor() as cur:
            for r in rows:
                if not isinstance(r, dict):
                    continue
                wid_raw = r.get("id")
                if wid_raw is None:
                    continue
                try:
                    wid = int(wid_raw)
                except (TypeError, ValueError):
                    continue
                if wid <= 0:
                    continue
                nm = str(r.get("name") or "")[:640] or str(wid)
                off = r.get("office_id")
                try:
                    off_i = int(off) if off is not None and str(off).strip() != "" else None
                except (TypeError, ValueError):
                    off_i = None
                cur.execute(sql, (wid, nm, off_i))
                n += 1
        conn.commit()
        print(f"[WB DB] wb_warehouse_catalog upsert 完成，共 {n} 条", flush=True)
        return n, None
    except Exception as e:
        print(f"[WB DB] upsert_warehouse_catalog_from_norm_rows 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_warehouse_catalog_row(warehouse_id: int) -> dict | None:
    try:
        wid = int(warehouse_id)
    except (TypeError, ValueError):
        return None
    if wid <= 0:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_table(conn)
        _ensure_warehouse_catalog_table(conn)
        from pymysql.cursors import DictCursor

        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"""
                SELECT `warehouse_id`, `name`, `office_id`
                FROM `{WAREHOUSE_CATALOG_TABLE}`
                WHERE `warehouse_id` = %s
                LIMIT 1
                """,
                (wid,),
            )
            r = cur.fetchone()
        if not isinstance(r, dict):
            return None
        return {
            "warehouse_id": r.get("warehouse_id"),
            "name": r.get("name") or "",
            "office_id": r.get("office_id"),
        }
    except Exception as e:
        print(f"[WB DB] fetch_warehouse_catalog_row 失败: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_warehouse_catalog_rows_by_ids(warehouse_ids: list[int]) -> dict[int, dict]:
    """
    批量查询 wb_warehouse_catalog，避免选品市场列表逐行 fetch_warehouse_catalog_row（N+1）。
    返回 warehouse_id -> {warehouse_id, name, office_id}；表中不存在的 id 不出现在 dict 中。
    """
    ids: list[int] = []
    seen: set[int] = set()
    for x in warehouse_ids:
        try:
            w = int(x)
        except (TypeError, ValueError):
            continue
        if w <= 0 or w in seen:
            continue
        seen.add(w)
        ids.append(w)
    if not ids:
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, dict] = {}
    try:
        init_table(conn)
        _ensure_warehouse_catalog_table(conn)
        from pymysql.cursors import DictCursor

        chunk = 400
        with conn.cursor(DictCursor) as cur:
            for i in range(0, len(ids), chunk):
                part = ids[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `warehouse_id`, `name`, `office_id`
                    FROM `{WAREHOUSE_CATALOG_TABLE}`
                    WHERE `warehouse_id` IN ({ph})
                    """,
                    part,
                )
                for r in cur.fetchall() or []:
                    if not isinstance(r, dict):
                        continue
                    try:
                        wwid = int(r.get("warehouse_id"))
                    except (TypeError, ValueError):
                        continue
                    if wwid <= 0:
                        continue
                    out[wwid] = {
                        "warehouse_id": wwid,
                        "name": r.get("name") or "",
                        "office_id": r.get("office_id"),
                    }
        return out
    except Exception as e:
        print(f"[WB DB] fetch_warehouse_catalog_rows_by_ids 失败: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_all_warehouse_catalog_rows() -> list[dict]:
    """供地区筛选：warehouse_id → office_id 再对齐 office 地区。"""
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_table(conn)
        _ensure_warehouse_catalog_table(conn)
        from pymysql.cursors import DictCursor

        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT `warehouse_id`, `office_id` FROM `{WAREHOUSE_CATALOG_TABLE}`"
            )
            raw = cur.fetchall() or []
        out: list[dict] = []
        for r in raw:
            if not isinstance(r, dict):
                continue
            try:
                wwid = int(r["warehouse_id"])
            except (TypeError, ValueError, KeyError):
                continue
            if wwid <= 0:
                continue
            oi = r.get("office_id")
            try:
                off_i = int(oi) if oi is not None and str(oi).strip() != "" else None
            except (TypeError, ValueError):
                off_i = None
            out.append({"warehouse_id": wwid, "office_id": off_i})
        return out
    except Exception as e:
        print(f"[WB DB] fetch_all_warehouse_catalog_rows 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_office_catalog_distinct_names() -> list[str]:
    """选品市场「按发货仓查询」：wb_office_catalog（采集网点目录）去重 name，升序。"""
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT DISTINCT `name` FROM `{OFFICE_CATALOG_TABLE}`
                WHERE `name` IS NOT NULL AND TRIM(`name`) <> ''
                ORDER BY `name` ASC
                """
            )
            rows = cur.fetchall() or []
        out: list[str] = []
        for row in rows:
            n = row[0] if row else None
            s = str(n or "").strip()
            if s:
                out.append(s)
        return out
    except Exception as e:
        print(f"[WB DB] fetch_office_catalog_distinct_names 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def office_ids_for_office_catalog_name_exact(name: str) -> list[int]:
    """与 wb_office_catalog.name 精确匹配的全部 office_id（同名多行均参与筛选 wh）。"""
    nm = (name or "").strip()
    if not nm:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `office_id` FROM `{OFFICE_CATALOG_TABLE}`
                WHERE `name` = %s
                ORDER BY `office_id` ASC
                """,
                (nm,),
            )
            rows = cur.fetchall() or []
        out: list[int] = []
        for row in rows:
            try:
                oid = int(row[0])
            except (TypeError, ValueError, IndexError):
                continue
            if oid > 0:
                out.append(oid)
        return out
    except Exception as e:
        print(f"[WB DB] office_ids_for_office_catalog_name_exact 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _office_catalog_address_truncated(address: str | None) -> str:
    """选品市场发货仓列 / 弹层：仅用 address 列，截断 100 字；无地址返回空。"""
    a = str(address or "").strip()
    if not a:
        return ""
    a = " ".join(a.split())
    if len(a) > 100:
        return a[:99] + "…"
    return a


def _office_addr_clean_charc(addr: str | None) -> str:
    """与 wb_office_region_map 中 charc 键对齐：strip、去引号、压空白。"""
    s = str(addr or "").strip().strip('"').strip()
    return " ".join(s.split())


# 选品仓址：source_label 存此固定串可避免地址原文微调导致匹配失败
CHARC_OFFICE_SOURCE_PREFIX = "__wb_office_id__"


def charc_office_source_key(office_id: int) -> str:
    return f"{CHARC_OFFICE_SOURCE_PREFIX}{int(office_id)}"


def charc_label_text_key_variants(s: str) -> list[str]:
    """同一地址的常见入库差异：空白、Unicode「…」与英文「...」。"""
    if s is None:
        return []
    s = str(s).strip()
    if not s:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def add(x: str) -> None:
        x = str(x).strip()
        if not x or x in seen:
            return
        seen.add(x)
        out.append(x)

    add(s)
    add(" ".join(s.split()))
    t = out[-1]
    if "…" in t:
        add(t.replace("…", "..."))
    if "..." in t:
        add(t.replace("...", "…"))
    return out


def _charc_flatten_lookup_keys(*parts: str | None) -> list[str]:
    acc: list[str] = []
    seen: set[str] = set()
    for p in parts:
        if not p:
            continue
        ps = str(p).strip()
        if not ps:
            continue
        for v in charc_label_text_key_variants(ps):
            if v not in seen:
                seen.add(v)
                acc.append(v)
        if len(ps) > 384:
            for v in charc_label_text_key_variants(ps[:384]):
                if v not in seen:
                    seen.add(v)
                    acc.append(v)
    return acc


def _charc_zh_pick_for_office_row(
    zh_map: dict[str, str],
    *,
    office_id: int,
    addr_raw: str,
    name: str,
    label_trunc: str,
) -> str | None:
    """wb_charc_label_zh：优先 __wb_office_id__ 键，再按地址/name/截断等多变体。"""
    try:
        oid = int(office_id)
    except (TypeError, ValueError):
        oid = 0
    if oid > 0:
        z = zh_map.get(charc_office_source_key(oid))
        if z:
            return z
    full = _office_addr_clean_charc(addr_raw)
    nm = _office_addr_clean_charc(name)
    lt = str(label_trunc or "").strip()
    lab2 = _office_catalog_address_truncated(addr_raw)
    for k in _charc_flatten_lookup_keys(full, lt, lab2, nm):
        z = zh_map.get(k)
        if z:
            return z
    return None


def fetch_office_catalog_row_by_id(office_id: int) -> dict | None:
    """单行 office_id / name / address，供选品市场按 office_id 展开 wh 候选。"""
    try:
        oid = int(office_id)
    except (TypeError, ValueError):
        return None
    if oid <= 0:
        return None
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        from pymysql.cursors import DictCursor

        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"""
                SELECT `office_id`, `name`, `address`
                FROM `{OFFICE_CATALOG_TABLE}`
                WHERE `office_id` = %s
                LIMIT 1
                """,
                (oid,),
            )
            r = cur.fetchone()
        if not isinstance(r, dict):
            return None
        return {
            "office_id": r.get("office_id"),
            "name": str(r.get("name") or "").strip(),
            "address": str(r.get("address") or "").strip(),
        }
    except Exception as e:
        print(f"[WB DB] fetch_office_catalog_row_by_id 失败: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_office_catalog_address_map(office_ids: list[int]) -> dict[int, str]:
    """按 office_id 批量读 address（无或空则不出现在 dict）。选品市场渲染发货仓列用，避免整表拉进内存。"""
    ids_clean: list[int] = []
    seen: set[int] = set()
    for x in office_ids:
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if i <= 0 or i in seen:
            continue
        seen.add(i)
        ids_clean.append(i)
    if not ids_clean:
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, str] = {}
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        chunk = 400
        with conn.cursor() as cur:
            for i in range(0, len(ids_clean), chunk):
                part = ids_clean[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `office_id`, `address`
                    FROM `{OFFICE_CATALOG_TABLE}`
                    WHERE `office_id` IN ({ph})
                    """,
                    part,
                )
                for row in cur.fetchall() or []:
                    try:
                        oid = int(row[0])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if oid <= 0:
                        continue
                    addr = str(row[1] or "").strip()
                    if addr:
                        out[oid] = addr
        return out
    except Exception as e:
        print(f"[WB DB] fetch_office_catalog_address_map 失败: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def warehouse_ids_for_office_ids(office_ids: list[int]) -> list[int]:
    """wb_warehouse_catalog 中 office_id 属于给定列表的 seller 仓库 id。"""
    ids_clean: list[int] = []
    seen: set[int] = set()
    for x in office_ids:
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if i <= 0 or i in seen:
            continue
        seen.add(i)
        ids_clean.append(i)
    if not ids_clean:
        return []
    conn = _get_conn()
    if not conn:
        return []
    out: list[int] = []
    try:
        init_table(conn)
        _ensure_warehouse_catalog_table(conn)
        chunk = 300
        with conn.cursor() as cur:
            for i in range(0, len(ids_clean), chunk):
                part = ids_clean[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `warehouse_id` FROM `{WAREHOUSE_CATALOG_TABLE}`
                    WHERE `office_id` IN ({ph})
                    """,
                    part,
                )
                for row in cur.fetchall() or []:
                    try:
                        w = int(row[0])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if w > 0:
                        out.append(w)
        return out
    except Exception as e:
        print(f"[WB DB] warehouse_ids_for_office_ids 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_office_catalog_filter_items() -> list[dict]:
    """
    选品市场「按发货仓查询」弹层：仅包含有 address 的行；label 与列表发货仓列同为 address 截断。
    仅使用 wb_charc_label_zh 已有译文（与弹层首屏须快返回一致）；未命中保持原文。
    DeepSeek 补译在选品列表「发货仓」列（每页条数有限）中触发，见 wb_office_region_map.batch_office_id_display_strings。
    """
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        from pymysql.cursors import DictCursor

        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"""
                SELECT `office_id`, `name`, `address`
                FROM `{OFFICE_CATALOG_TABLE}`
                WHERE `address` IS NOT NULL AND TRIM(`address`) <> ''
                ORDER BY `address` ASC, `office_id` ASC
                """
            )
            raw = cur.fetchall() or []
        items: list[dict] = []
        for r in raw:
            if not isinstance(r, dict):
                continue
            try:
                oid = int(r.get("office_id"))
            except (TypeError, ValueError):
                continue
            if oid <= 0:
                continue
            nm = str(r.get("name") or "").strip()
            addr = str(r.get("address") or "").strip()
            lab = _office_catalog_address_truncated(addr)
            if not lab:
                continue
            items.append(
                {
                    "office_id": oid,
                    "name": nm,
                    "address": addr,
                    "label": lab,
                }
            )
        key_seen: set[str] = set()
        all_keys: list[str] = []
        for it in items:
            try:
                oid_it = int(it.get("office_id") or 0)
            except (TypeError, ValueError):
                oid_it = 0
            if oid_it > 0:
                ok = charc_office_source_key(oid_it)
                if ok not in key_seen:
                    key_seen.add(ok)
                    all_keys.append(ok)
            ar = str(it.get("address") or "")
            full = _office_addr_clean_charc(ar)
            nm0 = _office_addr_clean_charc(str(it.get("name") or ""))
            lt0 = str(it.get("label") or "").strip()
            lab_row = _office_catalog_address_truncated(ar)
            for k in _charc_flatten_lookup_keys(full, lt0, lab_row, nm0):
                if k not in key_seen:
                    key_seen.add(k)
                    all_keys.append(k)
        zh_map = charc_label_zh_batch_get(all_keys) if all_keys else {}
        if zh_map:
            for it in items:
                try:
                    oid_row = int(it.get("office_id") or 0)
                except (TypeError, ValueError):
                    oid_row = 0
                zh = _charc_zh_pick_for_office_row(
                    zh_map,
                    office_id=oid_row,
                    addr_raw=str(it.get("address") or ""),
                    name=str(it.get("name") or ""),
                    label_trunc=str(it.get("label") or ""),
                )
                if zh:
                    it["label"] = _office_catalog_address_truncated(zh)
        return items
    except Exception as e:
        print(f"[WB DB] fetch_office_catalog_filter_items 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_office_catalog_from_api_items(items: list) -> tuple[int, str | None]:
    """
    将 offices 列表项写入 wb_office_catalog（按 office_id UPSERT）。
    兼容 GET /api/v3/offices 扁平字段，以及 portal 风格：location.address/lat/lon、restriction.cargoTypes。
    返回 (成功写入/更新的条数, 错误信息或 None)。
    """
    if not items:
        return 0, None
    conn = _get_conn()
    if not conn:
        # _get_conn 失败原因已打印；勿与「未写 wb_config.json」混为一谈
        if not get_db_config():
            return 0, "数据库未配置（wb_config.json 中 db.host / database）"
        return 0, "数据库连接失败（见上方 [WB DB] 连接失败，例如缺 pymysql 或网络/账号）"
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)

        rows: list[tuple] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            oid_raw = it.get("id")
            if oid_raw is None:
                oid_raw = it.get("Id") or it.get("ID")
            try:
                oid = int(oid_raw)
            except (TypeError, ValueError):
                continue
            if oid <= 0:
                continue
            name = str(it.get("name") or "")[:640]
            addr = str(it.get("address") or "")[:1536]
            city = str(it.get("city") or "")[:256]
            loc_d = it.get("location")
            loc_d = loc_d if isinstance(loc_d, dict) else None
            if (not addr or not str(addr).strip()) and loc_d is not None:
                addr = str(loc_d.get("address") or "")[:1536]
            fd = it.get("federalDistrict")
            fd_s = (str(fd).strip() if fd is not None else "")[:384] or None
            ct = it.get("cargoType")
            if ct is None:
                rest = it.get("restriction")
                if isinstance(rest, dict):
                    cts = rest.get("cargoTypes")
                    if isinstance(cts, list) and len(cts) > 0:
                        ct = cts[0]
            dt = it.get("deliveryType")
            try:
                cti = int(ct) if ct is not None and str(ct).strip() != "" else None
            except (TypeError, ValueError):
                cti = None
            try:
                dti = int(dt) if dt is not None and str(dt).strip() != "" else None
            except (TypeError, ValueError):
                dti = None
            lat = it.get("latitude")
            lng = it.get("longitude")
            try:
                lat_f = float(lat) if lat is not None and str(lat).strip() != "" else None
            except (TypeError, ValueError):
                lat_f = None
            try:
                lng_f = float(lng) if lng is not None and str(lng).strip() != "" else None
            except (TypeError, ValueError):
                lng_f = None
            if lat_f is None and loc_d is not None:
                lat_v = loc_d.get("lat")
                try:
                    lat_f = (
                        float(lat_v)
                        if lat_v is not None and str(lat_v).strip() != ""
                        else None
                    )
                except (TypeError, ValueError):
                    lat_f = None
            if lng_f is None and loc_d is not None:
                lng_v = loc_d.get("lon")
                try:
                    lng_f = (
                        float(lng_v)
                        if lng_v is not None and str(lng_v).strip() != ""
                        else None
                    )
                except (TypeError, ValueError):
                    lng_f = None
            rows.append((oid, name, addr, city, fd_s, cti, dti, lat_f, lng_f))
        if not rows:
            return 0, None
        print(f"[WB DB] wb_office_catalog 开始写入 {len(rows)} 条…", flush=True)
        sql = f"""
        INSERT INTO `{OFFICE_CATALOG_TABLE}`
          (`office_id`, `name`, `address`, `city`, `federal_district`, `cargo_type`, `delivery_type`, `latitude`, `longitude`)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
          `name` = VALUES(`name`),
          `address` = VALUES(`address`),
          `city` = VALUES(`city`),
          `federal_district` = VALUES(`federal_district`),
          `cargo_type` = VALUES(`cargo_type`),
          `delivery_type` = VALUES(`delivery_type`),
          `latitude` = VALUES(`latitude`),
          `longitude` = VALUES(`longitude`)
        """
        total = len(rows)
        n = 0
        with conn.cursor() as cur:
            for tup in rows:
                cur.execute(sql, tup)
                n += 1
                if total >= 2000 and n % 2000 == 0:
                    print(f"[WB DB] wb_office_catalog 进度 {n}/{total} …", flush=True)
        conn.commit()
        print(f"[WB DB] wb_office_catalog upsert 完成，共 {n} 条", flush=True)
        return n, None
    except Exception as e:
        print(f"[WB DB] upsert_office_catalog_from_api_items 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def truncate_office_catalog() -> tuple[bool, str | None]:
    """
    清空 wb_office_catalog（例如去掉误导入的 portal map 自提点 pp 等）。
    不修改 wb_warehouse_catalog；卖家仓库请用设置里「拉取已绑定仓库」或 API 同步。
    """
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置"
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        with conn.cursor() as cur:
            cur.execute(f"TRUNCATE TABLE `{OFFICE_CATALOG_TABLE}`")
        conn.commit()
        print(f"[WB DB] {OFFICE_CATALOG_TABLE} 已 TRUNCATE", flush=True)
        try:
            from wb.wb_office_region_map import invalidate_office_maps
        except ImportError:
            from wb_office_region_map import invalidate_office_maps
        invalidate_office_maps()
        return True, None
    except Exception as e:
        print(f"[WB DB] truncate_office_catalog 失败: {e}", flush=True)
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


def fetch_all_office_catalog_items_for_region_map() -> list[dict]:
    """
    读出全部网点，形状兼容 wb_office_region_map._office_row_to_meta / 批量建目录：
    id, name, address, city, federalDistrict。
    """
    conn = _get_conn()
    if not conn:
        return []
    try:
        init_table(conn)
        _ensure_office_catalog_table(conn)
        from pymysql.cursors import DictCursor

        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"""
                SELECT `office_id` AS `id`, `name`, `address`, `city`,
                       `federal_district` AS `federalDistrict`
                FROM `{OFFICE_CATALOG_TABLE}`
                """
            )
            raw_rows = cur.fetchall() or []
        out: list[dict] = []

        def _pick(d: dict, *cands: str):
            for c in cands:
                if c in d:
                    return d[c]
            low = {str(k).lower(): k for k in d}
            for c in cands:
                lk = str(c).lower()
                if lk in low:
                    return d[low[lk]]
            return None

        for r in raw_rows:
            if not isinstance(r, dict):
                continue
            oid_raw = _pick(r, "id", "office_id")
            if oid_raw is None:
                continue
            try:
                oid_i = int(oid_raw)
            except (TypeError, ValueError):
                continue
            if oid_i <= 0:
                continue
            fd = _pick(r, "federalDistrict", "federal_district")
            out.append(
                {
                    "id": oid_i,
                    "name": (_pick(r, "name") or "") or "",
                    "address": (_pick(r, "address") or "") or "",
                    "city": (_pick(r, "city") or "") or "",
                    "federalDistrict": fd,
                }
            )
        if out:
            print(f"[WB DB] wb_office_catalog 读出 {len(out)} 条供地区映射", flush=True)
        return out
    except Exception as e:
        print(f"[WB DB] fetch_all_office_catalog_items_for_region_map 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_collected_user_items_table(conn) -> None:
    """用户工作表：一用户一商品一行（可编辑/绑定店铺/发布状态）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{USER_ITEM_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` int unsigned NOT NULL,
      `nm_id` bigint NOT NULL,
      `root_id` bigint DEFAULT NULL,
      `imt_id` bigint DEFAULT NULL,
      `claim_status` tinyint NOT NULL DEFAULT 0 COMMENT '0未发WB 1已绑定店铺 2已发布 3发布失败',
      `collect_stage` tinyint NOT NULL DEFAULT 0 COMMENT '0我的采集 1已编辑 2批量列队',
      `claimed_seller_sid` varchar(128) DEFAULT NULL COMMENT '绑定店铺的 seller sid',
      `claimed_at` datetime DEFAULT NULL COMMENT '绑定店铺时间',
      `claimed_warehouse_id` bigint DEFAULT NULL COMMENT '所选卖家仓库 ID',
      `claimed_warehouse_name` varchar(512) DEFAULT NULL COMMENT '所选卖家仓库名称',
      `pending_stock_amount` int DEFAULT NULL COMMENT '计划上架库存数量',
      `publish_seller_nm_id` bigint DEFAULT NULL COMMENT '发布成功后卖家侧 nmID',
      `title` varchar(500) DEFAULT NULL,
      `description` mediumtext DEFAULT NULL,
      `sizes_json` mediumtext DEFAULT NULL,
      `images_json` mediumtext DEFAULT NULL,
      `main_image` varchar(600) DEFAULT NULL,
      `price_basic` int DEFAULT NULL,
      `price_product` int DEFAULT NULL,
      `subject_id` int DEFAULT NULL,
      `subject_parent_id` int DEFAULT NULL,
      `entity` varchar(200) DEFAULT NULL,
      `brand` varchar(200) DEFAULT NULL,
      `brand_id` bigint DEFAULT NULL,
      `collect_shop_trade_mark` varchar(500) DEFAULT NULL,
      `volume` int DEFAULT NULL,
      `weight` decimal(10,2) DEFAULT NULL,
      `dim_length` decimal(10,2) DEFAULT NULL,
      `dim_width` decimal(10,2) DEFAULT NULL,
      `dim_height` decimal(10,2) DEFAULT NULL,
      `vendor_code` varchar(256) DEFAULT NULL,
      `catalog_attrs_json` mediumtext DEFAULT NULL,
      `product_specs_kv_json` mediumtext DEFAULT NULL,
      `charcs_schema_json` mediumtext DEFAULT NULL,
      `raw_json` mediumtext DEFAULT NULL,
      `product_video_json` mediumtext DEFAULT NULL,
      `edited_at` datetime DEFAULT NULL COMMENT '编辑时间（进入已编辑后每次保存更新）',
      `published_by_user_id` int unsigned DEFAULT NULL COMMENT '发布人 wb_users.id',
      `published_at` datetime DEFAULT NULL COMMENT '本地标记已发布时间',
      `published_shops_json` mediumtext COMMENT '各店铺发布记录 JSON 数组（seller_sid、published_at、seller_nm_id）',
      `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
      `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_nm` (`user_id`, `nm_id`),
      KEY `idx_nm` (`nm_id`),
      KEY `idx_user_status` (`user_id`, `claim_status`),
      KEY `idx_ui_user_stage_claim` (`user_id`, `collect_stage`, `claim_status`),
      KEY `idx_ui_user_subject` (`user_id`, `subject_id`),
      KEY `idx_ui_user_claim_sid` (`user_id`, `claim_status`, `claimed_seller_sid`(96))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB采集用户工作表';
    """
    with conn.cursor() as cur:
        cur.execute(sql)
        try:
            cur.execute(f"ALTER TABLE `{USER_ITEM_TABLE}` ADD COLUMN `imt_id` bigint DEFAULT NULL")
        except Exception:
            pass
        try:
            cur.execute(
                f"ALTER TABLE `{USER_ITEM_TABLE}` ADD COLUMN `collect_shop_trade_mark` varchar(500) DEFAULT NULL"
            )
        except Exception:
            pass
        for _col, alter_tail in (
            (
                "edited_at",
                "ADD COLUMN `edited_at` datetime DEFAULT NULL COMMENT '编辑时间（进入已编辑后每次保存更新）'",
            ),
            (
                "published_by_user_id",
                "ADD COLUMN `published_by_user_id` int unsigned DEFAULT NULL COMMENT '发布人 wb_users.id'",
            ),
            (
                "published_at",
                "ADD COLUMN `published_at` datetime DEFAULT NULL COMMENT '本地标记已发布时间'",
            ),
            (
                "published_shops_json",
                "ADD COLUMN `published_shops_json` mediumtext COMMENT '各店铺发布记录 JSON（seller_sid、published_at、seller_nm_id）'",
            ),
            (
                "publish_fail_reason",
                "ADD COLUMN `publish_fail_reason` varchar(1024) DEFAULT NULL COMMENT '最近一次发布失败原因'",
            ),
            (
                "publish_failed_at",
                "ADD COLUMN `publish_failed_at` datetime DEFAULT NULL COMMENT '最近一次发布失败时间'",
            ),
            (
                "collect_stage",
                "ADD COLUMN `collect_stage` tinyint NOT NULL DEFAULT 0 COMMENT '0我的采集 1已编辑 2批量列队'",
            ),
        ):
            try:
                cur.execute(f"ALTER TABLE `{USER_ITEM_TABLE}` {alter_tail}")
            except Exception:
                pass
    conn.commit()
    # 不再执行旧数据迁移/回灌（仅保留表结构创建与字段补齐）。
    _backfill_collect_stage(conn)
    _ensure_user_item_published_shop_table(conn)


def _migrate_collected_user_items_tab_count_indexes(conn) -> None:
    """
    /api/collected-counts → count_collected_by_status：按 user_id 聚合 collect_stage / claim_status。
    远程 MySQL 下无合适复合索引时易慢；与 subject_id、claimed_seller_sid 过滤对齐的索引减轻扫描。
    """
    specs = (
        ("idx_ui_user_stage_claim", "ADD KEY `idx_ui_user_stage_claim` (`user_id`, `collect_stage`, `claim_status`)"),
        ("idx_ui_user_subject", "ADD KEY `idx_ui_user_subject` (`user_id`, `subject_id`)"),
        ("idx_ui_user_claim_sid", "ADD KEY `idx_ui_user_claim_sid` (`user_id`, `claim_status`, `claimed_seller_sid`(96))"),
    )
    for idx_name, key_sql in specs:
        try:
            if _mysql_index_exists(conn, USER_ITEM_TABLE, idx_name):
                continue
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{USER_ITEM_TABLE}` {key_sql}")
            conn.commit()
        except Exception:
            pass


def _ensure_subject_package_dims_table(conn) -> None:
    """全站按 subject_id（WB 叶子类目）缓存外包装长宽厚与毛重，减少重复 DeepSeek。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{SUBJECT_PACKAGE_DIMS_TABLE}` (
      `subject_id` bigint NOT NULL COMMENT 'WB subjectId 末级类目',
      `dim_length` decimal(10,2) NOT NULL COMMENT 'cm',
      `dim_width` decimal(10,2) NOT NULL COMMENT 'cm',
      `dim_height` decimal(10,2) NOT NULL COMMENT 'cm',
      `weight` decimal(10,2) NOT NULL COMMENT 'kg',
      `source` varchar(32) NOT NULL DEFAULT 'deepseek',
      `sample_title` varchar(500) DEFAULT NULL COMMENT '估算时参考标题',
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`subject_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='类目维度包装尺寸/重量（全站共享）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {SUBJECT_PACKAGE_DIMS_TABLE} 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass


def _backfill_collect_stage(conn) -> None:
    """首次有 collect_stage 列后：按 edited_at 标已编辑，再按 Excel 任务 nm 标列队（2 覆盖 1）。
    仅用当前 conn，不调用 init_table / excel_tasks_list_for_user，避免迁移锁内死锁。"""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT 1 FROM `{INTERNAL_MIGRATIONS_TABLE}` WHERE `k`=%s LIMIT 1",
            ("collect_stage_bf_v1",),
        )
        if cur.fetchone():
            return
    try:
        by_uid: dict[int, set[int]] = {}
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{USER_ITEM_TABLE}` SET `collect_stage`=%s "
                f"WHERE `edited_at` IS NOT NULL AND `claim_status`<>%s AND `collect_stage`<>%s",
                (COLLECT_STAGE_EDITED, 3, COLLECT_STAGE_QUEUE),
            )
            try:
                cur.execute(
                    f"SELECT `created_by`, `task_json` FROM `{EXCEL_TASK_STORE_TABLE}` "
                    f"WHERE `created_by` IS NOT NULL AND `task_json` IS NOT NULL"
                )
                ej_rows = cur.fetchall() or []
            except Exception:
                ej_rows = []
            for row in ej_rows:
                if not row:
                    continue
                uid_raw = row[0] if not isinstance(row, dict) else row.get("created_by")
                tj = row[1] if not isinstance(row, dict) else row.get("task_json")
                try:
                    uid = int(uid_raw)
                except (TypeError, ValueError):
                    continue
                if uid <= 0:
                    continue
                try:
                    obj = json.loads(str(tj or "").strip() or "{}")
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                raw = obj.get("nm_ids")
                if not isinstance(raw, list):
                    continue
                for x in raw:
                    try:
                        n = int(x)
                    except (TypeError, ValueError):
                        continue
                    if n > 0:
                        by_uid.setdefault(uid, set()).add(n)
            for uid, nm_set in by_uid.items():
                if not nm_set:
                    continue
                ids = sorted(nm_set)[:800]
                for off in range(0, len(ids), 400):
                    chunk = ids[off : off + 400]
                    ph = ",".join(["%s"] * len(chunk))
                    cur.execute(
                        f"UPDATE `{USER_ITEM_TABLE}` SET `collect_stage`=%s "
                        f"WHERE `user_id`=%s AND `nm_id` IN ({ph})",
                        tuple([COLLECT_STAGE_QUEUE, uid] + chunk),
                    )
        conn.commit()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"INSERT IGNORE INTO `{INTERNAL_MIGRATIONS_TABLE}` (`k`,`done_at`) VALUES (%s, NOW())",
                    ("collect_stage_bf_v1",),
                )
            conn.commit()
        except Exception as _e2:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"[WB DB] collect_stage 迁移标记: {_e2}", flush=True)
    except Exception as e:
        print(f"[WB DB] _backfill_collect_stage 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass


def _ensure_user_item_published_shop_table(conn) -> None:
    """用户工作表行在某一 seller_sid 上已成功发布（与 JSON 双写；列表筛选只读此表，不扫 mediumtext）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{USER_ITEM_PUBLISHED_SHOP_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` int unsigned NOT NULL,
      `nm_id` bigint NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `seller_nm_id` bigint DEFAULT NULL,
      `published_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_nm_sid` (`user_id`, `nm_id`, `seller_sid`),
      KEY `idx_user_sid` (`user_id`, `seller_sid`),
      KEY `idx_user_nm` (`user_id`, `nm_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采集箱按店发布记录（查询用）';
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def _ensure_browser_search_collect_tables(conn) -> None:
    """浏览器搜索页 v18 catalog 采集批次与任务（含 nm 列表 JSON）。"""
    sql_run = f"""
    CREATE TABLE IF NOT EXISTS `{BROWSER_SEARCH_COLLECT_RUN_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `task_count` int unsigned NOT NULL DEFAULT 0,
      `total_nm_dedup` int unsigned NOT NULL DEFAULT 0 COMMENT '本批次全部任务 nm 去重个数',
      PRIMARY KEY (`id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='浏览器搜索 catalog 采集批次';
    """
    sql_task = f"""
    CREATE TABLE IF NOT EXISTS `{BROWSER_SEARCH_COLLECT_TASK_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `run_id` bigint unsigned NOT NULL,
      `seq_no` int unsigned NOT NULL,
      `keyword` varchar(768) DEFAULT NULL,
      `search_url` mediumtext,
      `pages` int unsigned NOT NULL DEFAULT 1,
      `status` varchar(32) NOT NULL DEFAULT '',
      `nm_count` int unsigned NOT NULL DEFAULT 0,
      `nm_ids_json` longtext COMMENT 'JSON 数组 int nmID',
      `note` mediumtext,
      PRIMARY KEY (`id`),
      KEY `idx_run` (`run_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批次内单条搜索任务';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql_run)
            cur.execute(sql_task)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {BROWSER_SEARCH_COLLECT_RUN_TABLE} 失败: {e}", flush=True)


def _ensure_collect_nm_queue_task_table(conn) -> None:
    """第三方选品等：按用户待拉取的 nm 批次任务（桌面刷新列队后标记已拉取）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{COLLECT_NM_QUEUE_TASK_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` int unsigned NOT NULL,
      `nm_ids_json` longtext NOT NULL COMMENT 'JSON 数组 int nmID',
      `source` varchar(64) NOT NULL DEFAULT 'seerfar_web',
      `status` varchar(32) NOT NULL DEFAULT 'pending' COMMENT 'pending=待桌面拉取 pulled=已入本地列队',
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      KEY `idx_user_status_created` (`user_id`, `status`, `created_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采集管理·待拉取 nm 批次（网页提交）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {COLLECT_NM_QUEUE_TASK_TABLE} 失败: {e}", flush=True)


def collect_nm_queue_task_insert(
    user_id: int, nm_ids: list, source: str = "seerfar_web"
) -> tuple[int | None, str]:
    """插入一条待拉取任务。返回 (task_id, 错误信息)。"""
    raw: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n <= 0 or n in seen:
            continue
        seen.add(n)
        raw.append(n)
    if not raw:
        return None, "无有效 nm_id"
    if len(raw) > 2000:
        return None, "单次最多 2000 个 nm_id"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL"
    try:
        _ensure_collect_nm_queue_task_table(conn)
        js = json.dumps(raw, ensure_ascii=False)
        src = (source or "seerfar_web").strip()[:64] or "seerfar_web"
        uid = int(user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{COLLECT_NM_QUEUE_TASK_TABLE}`
                  (`user_id`, `nm_ids_json`, `source`, `status`)
                VALUES (%s, %s, %s, 'pending')
                """,
                (uid, js, src),
            )
            tid = cur.lastrowid
        conn.commit()
        return int(tid), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def collect_nm_queue_list_pending(user_id: int, limit: int = 80) -> list[dict]:
    """当前用户 status=pending 的任务，按创建时间升序。"""
    conn = _get_conn()
    if not conn:
        return []
    lim = max(1, min(200, int(limit)))
    uid = int(user_id)
    out: list[dict] = []
    try:
        _ensure_collect_nm_queue_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id`, `nm_ids_json`, `source`, `created_at`
                FROM `{COLLECT_NM_QUEUE_TASK_TABLE}`
                WHERE `user_id`=%s AND `status`='pending'
                ORDER BY `id` ASC
                LIMIT %s
                """,
                (uid, lim),
            )
            rows = cur.fetchall() or []
        for row in rows:
            if not row:
                continue
            try:
                tid = int(row[0])
            except (TypeError, ValueError):
                continue
            raw_j = row[1]
            nm_list: list[int] = []
            try:
                arr = json.loads(str(raw_j or "[]"))
                if isinstance(arr, list):
                    for x in arr:
                        try:
                            nm_list.append(int(x))
                        except (TypeError, ValueError):
                            pass
            except Exception:
                nm_list = []
            src = str(row[2] or "").strip()
            ct = row[3]
            out.append(
                {
                    "id": tid,
                    "nm_ids": nm_list,
                    "source": src,
                    "created_at": ct.isoformat() if hasattr(ct, "isoformat") else str(ct),
                }
            )
        return out
    except Exception as e:
        print(f"[WB DB] collect_nm_queue_list_pending: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def collect_nm_queue_mark_pulled(user_id: int, task_ids: list[int]) -> str:
    """将任务标为 pulled（仅本人 id）。"""
    if not task_ids:
        return ""
    conn = _get_conn()
    if not conn:
        return "未配置 MySQL"
    ids: list[int] = []
    seen: set[int] = set()
    for x in task_ids:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n <= 0 or n in seen:
            continue
        seen.add(n)
        ids.append(n)
    if not ids:
        return "无有效 task_id"
    uid = int(user_id)
    try:
        _ensure_collect_nm_queue_task_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{COLLECT_NM_QUEUE_TASK_TABLE}`
                SET `status`='pulled'
                WHERE `user_id`=%s AND `id` IN ({ph}) AND `status`='pending'
                """,
                tuple([uid] + ids),
            )
        conn.commit()
        return ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_wb_collect_task_table(conn) -> None:
    """网页「采集wb」列队：每用户多任务，服务端按 FIFO 处理。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{WB_COLLECT_TASK_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` int unsigned NOT NULL,
      `kind` varchar(16) NOT NULL DEFAULT 'search' COMMENT 'search|seller|nm_list',
      `keyword` varchar(255) DEFAULT NULL COMMENT '搜索词或店铺标签（仅展示用）',
      `page_url` text COMMENT '搜索页/类目/卖家店铺 URL',
      `max_pages` int NOT NULL DEFAULT 2,
      `nm_ids_json` longtext COMMENT 'kind=nm_list 时的 nm 清单',
      `status` varchar(16) NOT NULL DEFAULT 'queued' COMMENT 'queued|running|done|error|cancelled',
      `nm_count` int NOT NULL DEFAULT 0 COMMENT '列表阶段拉到的 nm 总数',
      `processed_count` int NOT NULL DEFAULT 0 COMMENT '详情阶段已完成数',
      `saved_count` int NOT NULL DEFAULT 0 COMMENT '入库成功数',
      `error` text COMMENT '失败说明',
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `started_at` datetime(6) DEFAULT NULL,
      `finished_at` datetime(6) DEFAULT NULL,
      PRIMARY KEY (`id`),
      KEY `idx_user_status_created` (`user_id`, `status`, `created_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采集wb·列队任务（按用户）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {WB_COLLECT_TASK_TABLE} 失败: {e}", flush=True)


def wb_collect_task_insert(
    user_id: int,
    *,
    kind: str = "search",
    keyword: str = "",
    page_url: str = "",
    max_pages: int = 2,
    nm_ids: list[int] | None = None,
) -> tuple[int | None, str]:
    """加入一条列队任务，返回 (task_id, err)。"""
    k = (kind or "search").strip().lower()
    if k not in ("search", "seller", "nm_list"):
        return None, "kind 非法"
    kw = (keyword or "").strip()[:255]
    url = (page_url or "").strip()
    try:
        mp = max(1, min(500, int(max_pages or 2)))
    except (TypeError, ValueError):
        mp = 2
    nm_js = None
    if k == "nm_list":
        clean: list[int] = []
        seen: set[int] = set()
        for x in (nm_ids or []):
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0 and n not in seen:
                seen.add(n)
                clean.append(n)
        if not clean:
            return None, "kind=nm_list 时 nm_ids 不能为空"
        nm_js = json.dumps(clean, ensure_ascii=False)
    else:
        if not url:
            return None, "page_url 不能为空"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL"
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{WB_COLLECT_TASK_TABLE}`
                  (`user_id`,`kind`,`keyword`,`page_url`,`max_pages`,`nm_ids_json`,`status`)
                VALUES (%s, %s, %s, %s, %s, %s, 'queued')
                """,
                (int(user_id), k, kw or None, url or None, mp, nm_js),
            )
            tid = cur.lastrowid
        conn.commit()
        return int(tid), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _row_to_collect_task_dict(row) -> dict:
    nm_list: list[int] = []
    try:
        if row[6]:
            arr = json.loads(str(row[6]))
            if isinstance(arr, list):
                for x in arr:
                    try:
                        nm_list.append(int(x))
                    except (TypeError, ValueError):
                        pass
    except Exception:
        nm_list = []

    def _iso(v):
        return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v else "")

    return {
        "id": int(row[0]),
        "user_id": int(row[1]) if row[1] is not None else 0,
        "kind": str(row[2] or ""),
        "keyword": str(row[3] or ""),
        "page_url": str(row[4] or ""),
        "max_pages": int(row[5] or 0),
        "nm_ids": nm_list,
        "status": str(row[7] or ""),
        "nm_count": int(row[8] or 0),
        "processed_count": int(row[9] or 0),
        "saved_count": int(row[10] or 0),
        "error": str(row[11] or ""),
        "created_at": _iso(row[12]),
        "started_at": _iso(row[13]),
        "finished_at": _iso(row[14]),
    }


_WB_COLLECT_TASK_COLS = (
    "`id`,`user_id`,`kind`,`keyword`,`page_url`,`max_pages`,`nm_ids_json`,`status`,"
    "`nm_count`,`processed_count`,`saved_count`,`error`,`created_at`,`started_at`,`finished_at`"
)


def wb_collect_task_list(user_id: int, *, limit: int = 200) -> list[dict]:
    """列出当前用户列队 + 运行中 + 最近完成的任务（按 id 降序，限量）。"""
    conn = _get_conn()
    if not conn:
        return []
    lim = max(1, min(500, int(limit)))
    out: list[dict] = []
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_WB_COLLECT_TASK_COLS}
                FROM `{WB_COLLECT_TASK_TABLE}`
                WHERE `user_id`=%s
                ORDER BY `id` DESC
                LIMIT %s
                """,
                (int(user_id), lim),
            )
            rows = cur.fetchall() or []
        for r in rows:
            if r:
                out.append(_row_to_collect_task_dict(r))
        return out
    except Exception as e:
        print(f"[WB DB] wb_collect_task_list: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_pop_next(user_id: int) -> dict | None:
    """原子地取最早 queued → running，返回任务 dict；无则 None。"""
    conn = _get_conn()
    if not conn:
        return None
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id` FROM `{WB_COLLECT_TASK_TABLE}`
                WHERE `user_id`=%s AND `status`='queued'
                ORDER BY `id` ASC LIMIT 1 FOR UPDATE
                """,
                (int(user_id),),
            )
            row = cur.fetchone()
            if not row:
                conn.commit()
                return None
            tid = int(row[0])
            cur.execute(
                f"""
                UPDATE `{WB_COLLECT_TASK_TABLE}`
                SET `status`='running', `started_at`=NOW(6)
                WHERE `id`=%s AND `status`='queued'
                """,
                (tid,),
            )
            cur.execute(
                f"SELECT {_WB_COLLECT_TASK_COLS} FROM `{WB_COLLECT_TASK_TABLE}` WHERE `id`=%s",
                (tid,),
            )
            r = cur.fetchone()
        conn.commit()
        return _row_to_collect_task_dict(r) if r else None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[WB DB] wb_collect_task_pop_next: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_update_progress(
    task_id: int,
    *,
    nm_count: int | None = None,
    processed_count: int | None = None,
    saved_count: int | None = None,
) -> None:
    sets: list[str] = []
    args: list = []
    if nm_count is not None:
        sets.append("`nm_count`=%s")
        args.append(int(nm_count))
    if processed_count is not None:
        sets.append("`processed_count`=%s")
        args.append(int(processed_count))
    if saved_count is not None:
        sets.append("`saved_count`=%s")
        args.append(int(saved_count))
    if not sets:
        return
    args.append(int(task_id))
    conn = _get_conn()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{WB_COLLECT_TASK_TABLE}` SET {','.join(sets)} WHERE `id`=%s",
                tuple(args),
            )
        conn.commit()
    except Exception as e:
        print(f"[WB DB] wb_collect_task_update_progress: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_finish(
    task_id: int,
    status: str,
    *,
    error: str = "",
    saved_count: int | None = None,
    processed_count: int | None = None,
    nm_count: int | None = None,
) -> None:
    """status: done / error / cancelled"""
    sets: list[str] = ["`status`=%s", "`finished_at`=NOW(6)"]
    args: list = [str(status or "done")[:16]]
    if error:
        sets.append("`error`=%s")
        args.append(str(error)[:4000])
    if nm_count is not None:
        sets.append("`nm_count`=%s")
        args.append(int(nm_count))
    if processed_count is not None:
        sets.append("`processed_count`=%s")
        args.append(int(processed_count))
    if saved_count is not None:
        sets.append("`saved_count`=%s")
        args.append(int(saved_count))
    args.append(int(task_id))
    conn = _get_conn()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{WB_COLLECT_TASK_TABLE}` SET {','.join(sets)} WHERE `id`=%s",
                tuple(args),
            )
        conn.commit()
    except Exception as e:
        print(f"[WB DB] wb_collect_task_finish: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_clear_queued(user_id: int) -> int:
    """删除当前用户所有 queued 任务（不动 running/done）。返回删除条数。"""
    conn = _get_conn()
    if not conn:
        return 0
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{WB_COLLECT_TASK_TABLE}` WHERE `user_id`=%s AND `status`='queued'",
                (int(user_id),),
            )
            n = cur.rowcount
        conn.commit()
        return int(n or 0)
    except Exception as e:
        print(f"[WB DB] wb_collect_task_clear_queued: {e}", flush=True)
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_cancel(user_id: int, task_id: int) -> bool:
    """把单条 queued 任务标 cancelled；非 queued/非本人则不动。"""
    conn = _get_conn()
    if not conn:
        return False
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{WB_COLLECT_TASK_TABLE}`
                SET `status`='cancelled', `finished_at`=NOW(6)
                WHERE `id`=%s AND `user_id`=%s AND `status`='queued'
                """,
                (int(task_id), int(user_id)),
            )
            n = cur.rowcount
        conn.commit()
        return int(n or 0) > 0
    except Exception as e:
        print(f"[WB DB] wb_collect_task_cancel: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def wb_collect_task_recover_running(user_id: int) -> int:
    """启动时调用：把残留的 running 任务（如果服务挂掉重启过）回退为 queued。"""
    conn = _get_conn()
    if not conn:
        return 0
    try:
        _ensure_wb_collect_task_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{WB_COLLECT_TASK_TABLE}`
                SET `status`='queued', `started_at`=NULL
                WHERE `user_id`=%s AND `status`='running'
                """,
                (int(user_id),),
            )
            n = cur.rowcount
        conn.commit()
        return int(n or 0)
    except Exception as e:
        print(f"[WB DB] wb_collect_task_recover_running: {e}", flush=True)
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_shop_product_sync_tables(conn) -> None:
    """店铺商品同步：同步批次 + 商品快照（按 user_id + shop_id + nm_id 唯一）。"""
    sql_run = f"""
    CREATE TABLE IF NOT EXISTS `{SHOP_PRODUCT_SYNC_RUN_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `nm_id_filter` bigint DEFAULT NULL COMMENT '若仅同步单个 nmID，则记录',
      `started_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `finished_at` datetime(6) DEFAULT NULL,
      `status` varchar(32) NOT NULL DEFAULT 'running',
      `fetched_count` int unsigned NOT NULL DEFAULT 0,
      `upsert_count` int unsigned NOT NULL DEFAULT 0,
      `failed_count` int unsigned NOT NULL DEFAULT 0,
      `note` mediumtext,
      PRIMARY KEY (`id`),
      KEY `idx_user_shop_started` (`user_id`,`shop_id`,`started_at`),
      KEY `idx_seller_started` (`seller_sid`,`started_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='店铺商品同步批次';
    """
    sql_product = f"""
    CREATE TABLE IF NOT EXISTS `{SHOP_PRODUCT_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `nm_id` bigint NOT NULL,
      `imt_id` bigint DEFAULT NULL,
      `subject_id` bigint DEFAULT NULL,
      `subject_name` varchar(255) DEFAULT NULL,
      `vendor_code` varchar(256) DEFAULT NULL,
      `brand` varchar(255) DEFAULT NULL,
      `title` varchar(500) DEFAULT NULL,
      `main_image` varchar(600) DEFAULT NULL COMMENT '主图 URL',
      `images_json` longtext COMMENT '多图 URL 列表 JSON',
      `wb_created_at` varchar(64) DEFAULT NULL,
      `wb_updated_at` varchar(64) DEFAULT NULL,
      `raw_json` longtext COMMENT 'WB /content/v2/get/cards/list 原始卡片 JSON',
      `sync_run_id` bigint unsigned DEFAULT NULL,
      `synced_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_shop_nm` (`user_id`,`shop_id`,`nm_id`),
      KEY `idx_user_shop_synced` (`user_id`,`shop_id`,`synced_at`),
      KEY `idx_seller_nm` (`seller_sid`,`nm_id`),
      KEY `idx_imt` (`imt_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='店铺商品快照（多用户多店铺）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql_run)
            cur.execute(sql_product)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建店铺商品同步表失败: {e}", flush=True)
    _migrate_shop_products_indexes(conn)
    _migrate_shop_products_media_columns(conn)
    _migrate_shop_products_stock_columns(conn)
    _migrate_shop_products_price_columns(conn)
    _ensure_excel_task_remark_table(conn)
    _ensure_excel_task_store_table(conn)
    _ensure_excel_task_id_seq_table(conn)
    _ensure_fbs_tables(conn)
    _ensure_shop_merge_pending_table(conn)


def _ensure_shop_merge_pending_table(conn) -> None:
    """店铺商品 moveNm 合并后的待同步标记（按 nm 唯一，新合并覆盖旧记录）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{SHOP_MERGE_PENDING_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `nm_id` bigint NOT NULL,
      `target_imt` bigint NOT NULL COMMENT '提交 moveNm 时的 targetIMT',
      `batch_id` varchar(48) NOT NULL COMMENT '同次提交共用 uuid',
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_shop_nm` (`user_id`,`shop_id`,`nm_id`),
      KEY `idx_user_shop_batch` (`user_id`,`shop_id`,`batch_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='店铺合并SKU待同步标记';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {SHOP_MERGE_PENDING_TABLE} 失败: {e}", flush=True)


def _shop_merge_pending_reconcile_cursor(cur, user_id: int, shop_id: int) -> None:
    """若某 batch 内所有 nm 在店铺快照中 imt_id 均已等于该批 target_imt，则删除该批 pending。"""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return
    cur.execute(
        f"SELECT DISTINCT `batch_id` FROM `{SHOP_MERGE_PENDING_TABLE}` WHERE `user_id`=%s AND `shop_id`=%s",
        (uid, shp),
    )
    batch_ids = [r[0] for r in (cur.fetchall() or []) if r and r[0]]
    for bid in batch_ids:
        cur.execute(
            f"""
            SELECT `nm_id`, `target_imt` FROM `{SHOP_MERGE_PENDING_TABLE}`
            WHERE `user_id`=%s AND `shop_id`=%s AND `batch_id`=%s
            """,
            (uid, shp, str(bid)),
        )
        prs = cur.fetchall() or []
        if not prs:
            continue
        try:
            target = int(prs[0][1])
        except (TypeError, ValueError, IndexError):
            continue
        if target < 1:
            continue
        nms: list[int] = []
        for row in prs:
            if not row or row[0] is None:
                continue
            try:
                nmi = int(row[0])
            except (TypeError, ValueError):
                continue
            if nmi > 0:
                nms.append(nmi)
        if not nms:
            continue
        ph = ",".join(["%s"] * len(nms))
        cur.execute(
            f"""
            SELECT `nm_id`, `imt_id` FROM `{SHOP_PRODUCT_TABLE}`
            WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({ph})
            """,
            (uid, shp, *nms),
        )
        imap: dict[int, int | None] = {}
        for row in cur.fetchall() or []:
            if not row or row[0] is None:
                continue
            try:
                nid = int(row[0])
            except (TypeError, ValueError):
                continue
            iv = row[1]
            try:
                imap[nid] = int(iv) if iv is not None else None
            except (TypeError, ValueError):
                imap[nid] = None
        if len(imap) != len(nms):
            continue
        ok = True
        for nm in nms:
            imv = imap.get(nm)
            if imv is None or int(imv) != target:
                ok = False
                break
        if ok:
            cur.execute(
                f"DELETE FROM `{SHOP_MERGE_PENDING_TABLE}` WHERE `user_id`=%s AND `shop_id`=%s AND `batch_id`=%s",
                (uid, shp, str(bid)),
            )


def shop_merge_pending_upsert_batch(
    user_id: int, shop_id: int, nm_ids: list[int], target_imt: int, batch_id: str
) -> str:
    """
    moveNm 成功后写入/更新待同步标记（同一 nm 新合并覆盖旧行）。
    返回错误信息，空串表示成功。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
        tgt = int(target_imt)
    except (TypeError, ValueError):
        return "参数无效"
    if tgt < 1:
        return "target_imt 无效"
    bid = (str(batch_id).strip() if batch_id is not None else "")[:48]
    if not bid:
        return "batch_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return "nm_ids 为空"
    conn = _get_conn()
    if not conn:
        return "未配置 MySQL"
    try:
        init_table(conn)
        sql = f"""
        INSERT INTO `{SHOP_MERGE_PENDING_TABLE}`
          (`user_id`, `shop_id`, `nm_id`, `target_imt`, `batch_id`)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
          `target_imt` = VALUES(`target_imt`),
          `batch_id` = VALUES(`batch_id`),
          `created_at` = CURRENT_TIMESTAMP(6)
        """
        with conn.cursor() as cur:
            for nm in uniq:
                cur.execute(sql, (uid, shp, nm, tgt, bid))
        conn.commit()
        return ""
    except Exception as e:
        return str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_merge_pending_targets_for_nm_ids(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, int], str]:
    """
    读取 wb_shop_merge_pending：有记录的 nm → 当时提交的 target_imt。
    供合并时把「待同步目标 imt」纳入 merge_target_imt 合法取值（追加合并）。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL"
    out: dict[int, int] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT `nm_id`, `target_imt` FROM `{SHOP_MERGE_PENDING_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                try:
                    nid = int(row[0])
                except (TypeError, ValueError):
                    continue
                try:
                    tgt = int(row[1]) if row[1] is not None else 0
                except (TypeError, ValueError):
                    tgt = 0
                if nid > 0 and tgt > 0:
                    out[nid] = tgt
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_excel_task_remark_table(conn) -> None:
    """批量列队发布任务：手动备注（按 user_id + task_id）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{EXCEL_TASK_REMARK_TABLE}` (
      `user_id` bigint unsigned NOT NULL,
      `task_id` varchar(64) NOT NULL,
      `manual_remark` varchar(2000) NOT NULL DEFAULT '',
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`user_id`, `task_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批量列队发布任务手动备注';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {EXCEL_TASK_REMARK_TABLE} 失败: {e}", flush=True)


def _ensure_excel_task_store_table(conn) -> None:
    """
    批量列队发布任务主表（替代 wb_excel_tasks.json）。
    - task_id 为业务主键（全局唯一且可读：YYYYMMDD + seq）
    - task_json 存储完整任务对象（便于快速迭代字段，不强耦合列迁移）
    - 冗余列用于列表展示与检索
    """
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{EXCEL_TASK_STORE_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `task_id` varchar(64) NOT NULL,
      `created_by` bigint unsigned NOT NULL,
      `created_at` varchar(32) DEFAULT NULL,
      `status` varchar(32) NOT NULL DEFAULT 'created',
      `title` varchar(120) DEFAULT NULL,
      `nm_ids_json` mediumtext,
      `task_json` longtext,
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_task_id` (`task_id`),
      KEY `idx_user_updated` (`created_by`, `updated_at`),
      KEY `idx_user_status_updated` (`created_by`, `status`, `updated_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批量列队发布任务（替代本地 JSON 文件）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {EXCEL_TASK_STORE_TABLE} 失败: {e}", flush=True)


def _ensure_excel_task_id_seq_table(conn) -> None:
    """批量列队任务编号：按 YYYYMMDD 全局记录已分配到的最大序号后缀（task_id 全库唯一），删除任务不减小。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SHOW TABLES LIKE %s",
                (EXCEL_TASK_ID_SEQ_TABLE,),
            )
            if cur.fetchone():
                cur.execute(
                    f"SHOW COLUMNS FROM `{EXCEL_TASK_ID_SEQ_TABLE}` LIKE 'user_id'"
                )
                if cur.fetchone():
                    cur.execute(f"DROP TABLE `{EXCEL_TASK_ID_SEQ_TABLE}`")
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 检查/迁移 {EXCEL_TASK_ID_SEQ_TABLE} 失败: {e}", flush=True)
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{EXCEL_TASK_ID_SEQ_TABLE}` (
      `day` char(8) NOT NULL COMMENT 'YYYYMMDD',
      `last_seq` int unsigned NOT NULL DEFAULT 0,
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`day`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Excel列队任务号按日全局序号（单调，含已删任务占号）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {EXCEL_TASK_ID_SEQ_TABLE} 失败: {e}", flush=True)


def _excel_task_id_parse_day_suffix(task_id: str) -> tuple[str, int] | None:
    t = str(task_id or "").strip()
    if len(t) <= 8 or not t[:8].isdigit():
        return None
    day = t[:8]
    suf = t[8:]
    if not suf.isdigit():
        return None
    try:
        n = int(suf)
    except (TypeError, ValueError):
        return None
    if n < 0:
        return None
    return day, n


def _excel_task_max_suffix_for_day(cur, day: str) -> int:
    """当日已有任务（全用户）中最大的数字后缀，用于首次写入序号表时与现存 task_id 对齐。"""
    cur.execute(
        f"""
        SELECT `task_id` FROM `{EXCEL_TASK_STORE_TABLE}`
        WHERE `task_id` LIKE %s
        """,
        (day + "%",),
    )
    mx = 0
    for row in cur.fetchall() or []:
        if not row or row[0] is None:
            continue
        p = _excel_task_id_parse_day_suffix(str(row[0]))
        if p and p[0] == day:
            mx = max(mx, p[1])
    return mx


def _excel_task_id_seq_floor_after_delete(conn, task_id: str) -> None:
    """删除任务后把当日全局序号底抬到「至少曾用过该后缀」，避免后续再分配同一 task_id。"""
    parsed = _excel_task_id_parse_day_suffix(task_id)
    if not parsed:
        return
    day, suf = parsed
    _ensure_excel_task_id_seq_table(conn)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO `{EXCEL_TASK_ID_SEQ_TABLE}` (`day`, `last_seq`)
            VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE `last_seq` = GREATEST(`last_seq`, %s)
            """,
            (day, suf, suf),
        )


def _excel_task_id_today_prefix() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d")


def excel_task_allocate_id(user_id: int) -> tuple[str, str]:
    """
    分配新的 task_id（YYYYMMDD + 3 位序号起，超过 999 为自然数位）。
    使用表 `{EXCEL_TASK_ID_SEQ_TABLE}` 按自然日全局单调递增（与 task_id 全库唯一一致）；删除任务会抬升当日序号底，不复用已出现过的编号。
    返回 (task_id, error)。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return "", "user_id 无效"
    conn = _get_conn()
    if not conn:
        return "", "未配置 MySQL（wb_config.json 的 db）"
    day = _excel_task_id_today_prefix()
    import pymysql.err

    try:
        init_table(conn)
        _ensure_excel_task_id_seq_table(conn)
        tid_out = ""
        conn.autocommit(False)
        try:
            for _attempt in range(8):
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        SELECT `last_seq` FROM `{EXCEL_TASK_ID_SEQ_TABLE}`
                        WHERE `day`=%s
                        FOR UPDATE
                        """,
                        (day,),
                    )
                    row = cur.fetchone()
                    last: int
                    if row is None:
                        m_tasks = _excel_task_max_suffix_for_day(cur, day)
                        try:
                            cur.execute(
                                f"""
                                INSERT INTO `{EXCEL_TASK_ID_SEQ_TABLE}`
                                  (`day`, `last_seq`)
                                VALUES (%s, %s)
                                """,
                                (day, m_tasks),
                            )
                            last = m_tasks
                        except pymysql.err.IntegrityError:
                            conn.rollback()
                            continue
                    else:
                        last = int(row[0] or 0)
                    nxt = last + 1
                    cur.execute(
                        f"""
                        UPDATE `{EXCEL_TASK_ID_SEQ_TABLE}`
                        SET `last_seq`=%s
                        WHERE `day`=%s
                        """,
                        (nxt, day),
                    )
                tid_out = day + (str(nxt).zfill(3) if nxt < 1000 else str(nxt))
                break
            else:
                conn.rollback()
                return "", "分配任务号失败：并发重试超限"
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit(True)
        return tid_out, ""
    except Exception as e:
        return "", str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_task_upsert(task: dict) -> tuple[bool, str]:
    """
    写入/覆盖一条任务（以 task_id 为主键）。
    约束：created_by 必填且为 int；task_id 必填。
    """
    if not isinstance(task, dict):
        return False, "task 需为 dict"
    tid = str(task.get("task_id") or "").strip()
    if not tid or len(tid) > 64:
        return False, "task_id 无效"
    try:
        uid = int(task.get("created_by") or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        return False, "created_by 无效"
    status = str(task.get("status") or "created").strip()[:32] or "created"
    title = str(task.get("title") or "").strip()
    if len(title) > 120:
        title = title[:120]
    created_at = str(task.get("created_at") or "").strip()[:32] or None
    nm_ids = task.get("nm_ids") if isinstance(task.get("nm_ids"), list) else []
    try:
        nm_ids_json = json.dumps(nm_ids, ensure_ascii=False)
    except Exception:
        nm_ids_json = "[]"
    try:
        task_json = json.dumps(task, ensure_ascii=False, default=str)
    except Exception as e:
        return False, f"task JSON 序列化失败: {e}"
    conn = _get_conn()
    if not conn:
        return False, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{EXCEL_TASK_STORE_TABLE}`
                  (`task_id`,`created_by`,`created_at`,`status`,`title`,`nm_ids_json`,`task_json`)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                  `created_by`=VALUES(`created_by`),
                  `created_at`=VALUES(`created_at`),
                  `status`=VALUES(`status`),
                  `title`=VALUES(`title`),
                  `nm_ids_json`=VALUES(`nm_ids_json`),
                  `task_json`=VALUES(`task_json`),
                  `updated_at`=CURRENT_TIMESTAMP(6)
                """,
                (tid, uid, created_at, status, title or None, nm_ids_json, task_json),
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


def excel_task_get(task_id: str) -> tuple[dict | None, str]:
    """按 task_id 读取任务（返回完整 task_json 反序列化结果）。"""
    tid = str(task_id or "").strip()
    if not tid:
        return None, "task_id 无效"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `task_json` FROM `{EXCEL_TASK_STORE_TABLE}` WHERE `task_id`=%s LIMIT 1",
                (tid,),
            )
            row = cur.fetchone()
        if not row or row[0] is None:
            return None, ""
        raw = str(row[0]).strip()
        if not raw:
            return None, ""
        try:
            obj = json.loads(raw)
        except Exception:
            return None, "task_json 非 JSON"
        return (obj if isinstance(obj, dict) else None), ""
    except Exception as e:
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_task_get_for_user(task_id: str, user_id: int) -> tuple[dict | None, str]:
    """按 task_id + created_by 读取任务（展开列队等场景避免拉取用户全部任务）。"""
    tid = str(task_id or "").strip()
    if not tid:
        return None, "task_id 无效"
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, "user_id 无效"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `task_json` FROM `{EXCEL_TASK_STORE_TABLE}`
                WHERE `task_id`=%s AND `created_by`=%s LIMIT 1
                """,
                (tid, uid),
            )
            row = cur.fetchone()
        if not row or row[0] is None:
            return None, ""
        raw = str(row[0]).strip()
        if not raw:
            return None, ""
        try:
            obj = json.loads(raw)
        except Exception:
            return None, "task_json 非 JSON"
        return (obj if isinstance(obj, dict) else None), ""
    except Exception as e:
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_tasks_list_for_user(user_id: int, *, limit: int = 500) -> tuple[list[dict], str]:
    """按 updated_at 倒序返回任务列表（解析 task_json）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return [], "user_id 无效"
    lim = max(1, min(int(limit or 500), 2000))
    conn = _get_conn()
    if not conn:
        return [], "未配置 MySQL（wb_config.json 的 db）"
    out: list[dict] = []
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `task_json` FROM `{EXCEL_TASK_STORE_TABLE}`
                WHERE `created_by`=%s
                ORDER BY `updated_at` DESC
                LIMIT {lim}
                """,
                (uid,),
            )
            rows = cur.fetchall() or []
        for r in rows:
            if not r or r[0] is None:
                continue
            raw = str(r[0]).strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out, ""
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_task_delete(user_id: int, task_id: str) -> tuple[bool, str, int]:
    """删除任务（仅允许删除自己创建的）。返回 (ok, err, affected_rows)。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "user_id 无效", 0
    tid = str(task_id or "").strip()
    if not tid:
        return False, "task_id 无效", 0
    conn = _get_conn()
    if not conn:
        return False, "未配置 MySQL（wb_config.json 的 db）", 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{EXCEL_TASK_STORE_TABLE}` WHERE `task_id`=%s AND `created_by`=%s",
                (tid, uid),
            )
            aff = int(cur.rowcount or 0)
        if aff > 0:
            _excel_task_id_seq_floor_after_delete(conn, tid)
        conn.commit()
        return True, "", aff
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass

def _ensure_fbs_tables(conn) -> None:
    """FBS 组装订单 + 供货单本地缓存 + 同步批次。"""
    sql_orders = f"""
    CREATE TABLE IF NOT EXISTS `{FBS_ASSEMBLY_ORDER_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `wb_order_id` bigint NOT NULL COMMENT 'WB 组装订单 id',
      `nm_id` bigint DEFAULT NULL,
      `chrt_id` bigint DEFAULT NULL,
      `article` varchar(512) DEFAULT NULL,
      `warehouse_id` bigint DEFAULT NULL,
      `supply_id` varchar(64) DEFAULT NULL COMMENT 'WB-GI-...',
      `created_at_wb` varchar(64) DEFAULT NULL COMMENT 'WB createdAt 原文',
      `created_at_ts` bigint DEFAULT NULL COMMENT 'createdAt 转 Unix 秒，便于筛选',
      `supplier_status` varchar(32) DEFAULT NULL COMMENT 'new/confirm/complete/cancel',
      `wb_status` varchar(48) DEFAULT NULL,
      `required_meta_json` mediumtext COMMENT 'requiredMeta JSON 数组',
      `raw_json` longtext COMMENT '合并后的订单 JSON',
      `synced_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_shop_order` (`user_id`,`shop_id`,`wb_order_id`),
      KEY `idx_user_shop_status_ts` (`user_id`,`shop_id`,`supplier_status`,`created_at_ts`),
      KEY `idx_user_shop_supply` (`user_id`,`shop_id`,`supply_id`),
      KEY `idx_user_shop_nm` (`user_id`,`shop_id`,`nm_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='FBS 组装订单缓存';
    """
    sql_supplies = f"""
    CREATE TABLE IF NOT EXISTS `{FBS_SUPPLY_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `supply_id_str` varchar(64) NOT NULL COMMENT 'WB-GI-...',
      `name` varchar(512) DEFAULT NULL,
      `done` tinyint(1) NOT NULL DEFAULT 0,
      `cargo_type` int DEFAULT NULL,
      `cross_border_type` int DEFAULT NULL,
      `destination_office_id` bigint DEFAULT NULL,
      `created_at_wb` varchar(64) DEFAULT NULL,
      `raw_json` longtext,
      `synced_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_user_shop_supply` (`user_id`,`shop_id`,`supply_id_str`),
      KEY `idx_user_shop_done` (`user_id`,`shop_id`,`done`,`synced_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='FBS 供货单缓存';
    """
    sql_run = f"""
    CREATE TABLE IF NOT EXISTS `{FBS_SYNC_RUN_TABLE}` (
      `id` bigint unsigned NOT NULL AUTO_INCREMENT,
      `user_id` bigint unsigned NOT NULL,
      `shop_id` bigint unsigned NOT NULL,
      `seller_sid` varchar(128) NOT NULL,
      `kind` varchar(32) NOT NULL DEFAULT '' COMMENT 'sync_new|sync_range|sync_supplies',
      `started_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
      `finished_at` datetime(6) DEFAULT NULL,
      `status` varchar(32) NOT NULL DEFAULT 'running',
      `fetched_count` int unsigned NOT NULL DEFAULT 0,
      `upsert_count` int unsigned NOT NULL DEFAULT 0,
      `failed_count` int unsigned NOT NULL DEFAULT 0,
      `note` mediumtext,
      PRIMARY KEY (`id`),
      KEY `idx_user_shop_started` (`user_id`,`shop_id`,`started_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='FBS 同步批次';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql_orders)
            cur.execute(sql_supplies)
            cur.execute(sql_run)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 FBS 表失败: {e}", flush=True)


def _fbs_parse_created_unix(iso_s: str | None) -> int | None:
    if not iso_s or not isinstance(iso_s, str):
        return None
    s = iso_s.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s2 = s[:-1] + "+00:00"
        else:
            s2 = s
        dt = datetime.datetime.fromisoformat(s2.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except Exception:
        return None


def _fbs_merge_order_dict(prev: dict | None, incoming: dict | None) -> dict:
    base = dict(prev) if isinstance(prev, dict) else {}
    inc = incoming if isinstance(incoming, dict) else {}
    for k, v in inc.items():
        if v is not None:
            base[k] = v
    return base


def upsert_fbs_orders_from_api(
    user_id: int,
    shop_id: int,
    seller_sid: str,
    order_payloads: list[dict],
    status_rows: list[dict] | None = None,
) -> tuple[int, str]:
    """
    合并写入 FBS 订单。order_payloads 为 WB orders/new 或 orders 列表中的元素。
    status_rows 为 /orders/status 返回的 orders 数组（可增量更新 supplierStatus/wbStatus）。
    返回 (upsert 条数, 错误信息)。
    """
    if not order_payloads:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    sid = (seller_sid or "").strip()
    if not sid:
        return 0, "seller_sid 为空"

    status_by_id: dict[int, dict] = {}
    for sr in status_rows or []:
        if not isinstance(sr, dict):
            continue
        try:
            oid = int(sr.get("id"))
        except (TypeError, ValueError):
            continue
        status_by_id[oid] = sr

    oids: list[int] = []
    for o in order_payloads:
        if not isinstance(o, dict):
            continue
        try:
            oids.append(int(o.get("id")))
        except (TypeError, ValueError):
            continue
    oids = list(dict.fromkeys(oids))
    if not oids:
        return 0, "无有效订单 id"

    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL"
    try:
        init_table(conn)
        existing_raw: dict[int, str] = {}
        ph = ",".join(["%s"] * len(oids))
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `wb_order_id`, `raw_json` FROM `{FBS_ASSEMBLY_ORDER_TABLE}` "
                f"WHERE `user_id`=%s AND `shop_id`=%s AND `wb_order_id` IN ({ph})",
                tuple([uid, shp] + oids),
            )
            for row in cur.fetchall() or []:
                if row and row[0] is not None:
                    try:
                        existing_raw[int(row[0])] = str(row[1] or "")
                    except (TypeError, ValueError):
                        pass

        now = datetime.datetime.now()
        rows_to_write: list[tuple] = []
        for o in order_payloads:
            if not isinstance(o, dict):
                continue
            try:
                oid = int(o.get("id"))
            except (TypeError, ValueError):
                continue
            prev = {}
            raw_s = existing_raw.get(oid, "")
            if raw_s.strip():
                try:
                    prev = json.loads(raw_s)
                except json.JSONDecodeError:
                    prev = {}
            merged = _fbs_merge_order_dict(prev if isinstance(prev, dict) else {}, o)
            st = status_by_id.get(oid)
            if st:
                ss = st.get("supplierStatus")
                ws = st.get("wbStatus")
                if ss is not None:
                    merged["supplierStatus"] = ss
                if ws is not None:
                    merged["wbStatus"] = ws

            nm_id: int | None = None
            chrt_id: int | None = None
            wh_id: int | None = None
            try:
                if merged.get("nmId") is not None:
                    nm_id = int(merged["nmId"])
            except (TypeError, ValueError):
                nm_id = None
            try:
                if merged.get("chrtId") is not None:
                    chrt_id = int(merged["chrtId"])
            except (TypeError, ValueError):
                chrt_id = None
            try:
                if merged.get("warehouseId") is not None:
                    wh_id = int(merged["warehouseId"])
            except (TypeError, ValueError):
                wh_id = None
            article = merged.get("article")
            article_s = str(article).strip()[:512] if article is not None else None
            sup = merged.get("supplyId")
            supply_s = str(sup).strip()[:64] if sup is not None and str(sup).strip() else None
            caw = merged.get("createdAt")
            caw_s = str(caw).strip()[:64] if caw is not None else None
            ts = _fbs_parse_created_unix(caw_s)
            req_meta = merged.get("requiredMeta")
            try:
                req_json = json.dumps(req_meta, ensure_ascii=False) if req_meta is not None else None
            except TypeError:
                req_json = None
            sup_st = merged.get("supplierStatus")
            wb_st = merged.get("wbStatus")
            sup_st_s = str(sup_st).strip()[:32] if sup_st is not None else None
            wb_st_s = str(wb_st).strip()[:48] if wb_st is not None else None
            try:
                raw_out = json.dumps(merged, ensure_ascii=False)
                if len(raw_out) > _MAX_CARD_JSON_SNAPSHOT:
                    raw_out = raw_out[:_MAX_CARD_JSON_SNAPSHOT]
            except TypeError:
                raw_out = "{}"

            rows_to_write.append(
                (
                    uid,
                    shp,
                    sid,
                    oid,
                    nm_id,
                    chrt_id,
                    article_s,
                    wh_id,
                    supply_s,
                    caw_s,
                    ts,
                    sup_st_s,
                    wb_st_s,
                    req_json,
                    raw_out,
                    now,
                )
            )

        if not rows_to_write:
            return 0, ""

        sql = f"""
        INSERT INTO `{FBS_ASSEMBLY_ORDER_TABLE}` (
          `user_id`,`shop_id`,`seller_sid`,`wb_order_id`,`nm_id`,`chrt_id`,`article`,`warehouse_id`,
          `supply_id`,`created_at_wb`,`created_at_ts`,`supplier_status`,`wb_status`,
          `required_meta_json`,`raw_json`,`synced_at`
        ) VALUES (
          %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
        )
        ON DUPLICATE KEY UPDATE
          `nm_id`=VALUES(`nm_id`),
          `chrt_id`=VALUES(`chrt_id`),
          `article`=VALUES(`article`),
          `warehouse_id`=VALUES(`warehouse_id`),
          `supply_id`=VALUES(`supply_id`),
          `created_at_wb`=VALUES(`created_at_wb`),
          `created_at_ts`=VALUES(`created_at_ts`),
          `supplier_status`=VALUES(`supplier_status`),
          `wb_status`=VALUES(`wb_status`),
          `required_meta_json`=VALUES(`required_meta_json`),
          `raw_json`=VALUES(`raw_json`),
          `synced_at`=VALUES(`synced_at`)
        """
        with conn.cursor() as cur:
            cur.executemany(sql, rows_to_write)
        conn.commit()
        return len(rows_to_write), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_fbs_order_status_only(
    user_id: int,
    shop_id: int,
    seller_sid: str,
    status_rows: list[dict],
) -> tuple[int, str]:
    """仅根据 status API 更新已存在行的 supplier_status / wb_status 与 raw_json 内字段。"""
    if not status_rows:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    sid = (seller_sid or "").strip()
    if not sid:
        return 0, "seller_sid 为空"
    oids: list[int] = []
    status_by_id: dict[int, dict] = {}
    for sr in status_rows:
        if not isinstance(sr, dict):
            continue
        try:
            oid = int(sr.get("id"))
        except (TypeError, ValueError):
            continue
        oids.append(oid)
        status_by_id[oid] = sr
    oids = list(dict.fromkeys(oids))
    if not oids:
        return 0, ""

    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL"
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(oids))
        existing: dict[int, str] = {}
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `wb_order_id`, `raw_json` FROM `{FBS_ASSEMBLY_ORDER_TABLE}` "
                f"WHERE `user_id`=%s AND `shop_id`=%s AND `wb_order_id` IN ({ph})",
                tuple([uid, shp] + oids),
            )
            for row in cur.fetchall() or []:
                if row and row[0] is not None:
                    existing[int(row[0])] = str(row[1] or "")

        now = datetime.datetime.now()
        batch: list[tuple] = []
        for oid, st in status_by_id.items():
            if oid not in existing:
                continue
            prev = {}
            try:
                prev = json.loads(existing[oid] or "{}")
            except json.JSONDecodeError:
                prev = {}
            merged = dict(prev) if isinstance(prev, dict) else {}
            ss = st.get("supplierStatus")
            ws = st.get("wbStatus")
            if ss is not None:
                merged["supplierStatus"] = ss
            if ws is not None:
                merged["wbStatus"] = ws
            sup_st_s = str(ss).strip()[:32] if ss is not None else None
            wb_st_s = str(ws).strip()[:48] if ws is not None else None
            try:
                raw_out = json.dumps(merged, ensure_ascii=False)
                if len(raw_out) > _MAX_CARD_JSON_SNAPSHOT:
                    raw_out = raw_out[:_MAX_CARD_JSON_SNAPSHOT]
            except TypeError:
                raw_out = existing[oid]
            batch.append((sup_st_s, wb_st_s, raw_out, now, uid, shp, oid))

        if not batch:
            return 0, ""

        sql = f"""
        UPDATE `{FBS_ASSEMBLY_ORDER_TABLE}` SET
          `supplier_status`=%s, `wb_status`=%s, `raw_json`=%s, `synced_at`=%s
        WHERE `user_id`=%s AND `shop_id`=%s AND `wb_order_id`=%s
        """
        with conn.cursor() as cur:
            cur.executemany(sql, batch)
        conn.commit()
        return len(batch), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_fbs_supplies_from_api(
    user_id: int,
    shop_id: int,
    seller_sid: str,
    supplies: list[dict],
) -> tuple[int, str]:
    if not supplies:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    sid = (seller_sid or "").strip()
    if not sid:
        return 0, "seller_sid 为空"

    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL"
    batch: list[tuple] = []
    now = datetime.datetime.now()
    for sp in supplies:
        if not isinstance(sp, dict):
            continue
        supply_id = sp.get("id")
        if supply_id is None:
            continue
        supply_str = str(supply_id).strip()
        if not supply_str:
            continue
        name = sp.get("name")
        name_s = str(name).strip()[:512] if name is not None else None
        done = 1 if sp.get("done") else 0
        ct = sp.get("cargoType")
        cbt = sp.get("crossBorderType")
        try:
            ct_i = int(ct) if ct is not None else None
        except (TypeError, ValueError):
            ct_i = None
        try:
            cbt_i = int(cbt) if cbt is not None else None
        except (TypeError, ValueError):
            cbt_i = None
        dest = sp.get("destinationOfficeId")
        try:
            dest_i = int(dest) if dest is not None else None
        except (TypeError, ValueError):
            dest_i = None
        caw = sp.get("createdAt")
        caw_s = str(caw).strip()[:64] if caw is not None else None
        try:
            raw_out = json.dumps(sp, ensure_ascii=False)
            if len(raw_out) > _MAX_CARD_JSON_SNAPSHOT:
                raw_out = raw_out[:_MAX_CARD_JSON_SNAPSHOT]
        except TypeError:
            raw_out = "{}"
        batch.append((uid, shp, sid, supply_str, name_s, done, ct_i, cbt_i, dest_i, caw_s, raw_out, now))

    if not batch:
        return 0, ""
    try:
        init_table(conn)
        sql = f"""
        INSERT INTO `{FBS_SUPPLY_TABLE}` (
          `user_id`,`shop_id`,`seller_sid`,`supply_id_str`,`name`,`done`,`cargo_type`,
          `cross_border_type`,`destination_office_id`,`created_at_wb`,`raw_json`,`synced_at`
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          `name`=VALUES(`name`),
          `done`=VALUES(`done`),
          `cargo_type`=VALUES(`cargo_type`),
          `cross_border_type`=VALUES(`cross_border_type`),
          `destination_office_id`=VALUES(`destination_office_id`),
          `created_at_wb`=VALUES(`created_at_wb`),
          `raw_json`=VALUES(`raw_json`),
          `synced_at`=VALUES(`synced_at`)
        """
        with conn.cursor() as cur:
            cur.executemany(sql, batch)
        conn.commit()
        return len(batch), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def insert_fbs_sync_run(
    user_id: int,
    shop_id: int,
    seller_sid: str,
    kind: str,
) -> tuple[int | None, str]:
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return None, "user_id 或 shop_id 无效"
    sid = (seller_sid or "").strip()
    if not sid:
        return None, "seller_sid 为空"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{FBS_SYNC_RUN_TABLE}`
                (`user_id`,`shop_id`,`seller_sid`,`kind`,`status`)
                VALUES (%s,%s,%s,%s,'running')
                """,
                (uid, shp, sid, (kind or "")[:32]),
            )
            rid = cur.lastrowid
        conn.commit()
        return int(rid) if rid else None, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def finish_fbs_sync_run(
    run_id: int,
    *,
    status: str,
    fetched: int = 0,
    upserted: int = 0,
    failed: int = 0,
    note: str = "",
) -> str:
    conn = _get_conn()
    if not conn:
        return "未配置 MySQL"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{FBS_SYNC_RUN_TABLE}` SET
                  `finished_at`=%s, `status`=%s, `fetched_count`=%s, `upsert_count`=%s,
                  `failed_count`=%s, `note`=%s
                WHERE `id`=%s
                """,
                (
                    datetime.datetime.now(),
                    (status or "done")[:32],
                    int(fetched),
                    int(upserted),
                    int(failed),
                    note[:65000] if note else None,
                    int(run_id),
                ),
            )
        conn.commit()
        return ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_fbs_sync_run(run_id: int) -> dict | None:
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `id`,`user_id`,`shop_id`,`seller_sid`,`kind`,`started_at`,`finished_at`,
                       `status`,`fetched_count`,`upsert_count`,`failed_count`,`note`
                FROM `{FBS_SYNC_RUN_TABLE}` WHERE `id`=%s LIMIT 1
                """,
                (int(run_id),),
            )
            row = cur.fetchone()
        if not row:
            return None
        cols = (
            "id",
            "user_id",
            "shop_id",
            "seller_sid",
            "kind",
            "started_at",
            "finished_at",
            "status",
            "fetched_count",
            "upsert_count",
            "failed_count",
            "note",
        )
        return {cols[i]: row[i] for i in range(min(len(cols), len(row)))}
    except Exception:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_fbs_orders_page(
    user_id: int,
    shop_id: int,
    page: int = 1,
    page_size: int = 20,
    supplier_status: str | None = None,
    nm_id: int | None = None,
    supply_id: str | None = None,
    date_from_ts: int | None = None,
    date_to_ts: int | None = None,
    wb_order_id: int | None = None,
) -> tuple[list[dict], int, str]:
    allowed_sizes = (20, 50, 100, 300, 500)
    if page_size not in allowed_sizes:
        page_size = 20
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], 0, "user_id 或 shop_id 无效"
    pg = max(1, int(page))
    offset = (pg - 1) * page_size

    conn = _get_conn()
    if not conn:
        return [], 0, "未配置 MySQL"
    try:
        init_table(conn)
        where = "o.`user_id`=%s AND o.`shop_id`=%s"
        params: list = [uid, shp]
        if supplier_status and str(supplier_status).strip():
            where += " AND o.`supplier_status`=%s"
            params.append(str(supplier_status).strip()[:32])
        if nm_id is not None:
            where += " AND o.`nm_id`=%s"
            params.append(int(nm_id))
        if supply_id and str(supply_id).strip():
            where += " AND o.`supply_id`=%s"
            params.append(str(supply_id).strip()[:64])
        if wb_order_id is not None:
            where += " AND o.`wb_order_id`=%s"
            params.append(int(wb_order_id))
        if date_from_ts is not None:
            where += " AND o.`created_at_ts` IS NOT NULL AND o.`created_at_ts`>=%s"
            params.append(int(date_from_ts))
        if date_to_ts is not None:
            where += " AND o.`created_at_ts` IS NOT NULL AND o.`created_at_ts`<=%s"
            params.append(int(date_to_ts))

        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{FBS_ASSEMBLY_ORDER_TABLE}` o WHERE {where}", tuple(params))
            r0 = cur.fetchone()
            total = int(r0[0]) if r0 and r0[0] is not None else 0

            cur.execute(
                f"""
                SELECT o.`wb_order_id`, o.`nm_id`, o.`chrt_id`, o.`article`, o.`warehouse_id`,
                       o.`supply_id`, o.`created_at_wb`, o.`supplier_status`, o.`wb_status`,
                       o.`required_meta_json`, o.`synced_at`,
                       sp.`title` AS `product_title`, sp.`main_image` AS `product_main_image`
                FROM `{FBS_ASSEMBLY_ORDER_TABLE}` o
                LEFT JOIN `{SHOP_PRODUCT_TABLE}` sp
                  ON sp.`user_id`=o.`user_id` AND sp.`shop_id`=o.`shop_id` AND sp.`nm_id`=o.`nm_id`
                WHERE {where}
                ORDER BY o.`created_at_ts` DESC, o.`wb_order_id` DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [page_size, offset]),
            )
            rows = cur.fetchall()

        items: list[dict] = []
        for r in rows or []:
            req_m = None
            if r[9]:
                try:
                    req_m = json.loads(r[9]) if isinstance(r[9], str) else r[9]
                except json.JSONDecodeError:
                    req_m = None
            items.append(
                {
                    "wb_order_id": int(r[0]) if r[0] is not None else None,
                    "nm_id": int(r[1]) if r[1] is not None else None,
                    "chrt_id": int(r[2]) if r[2] is not None else None,
                    "article": r[3],
                    "warehouse_id": int(r[4]) if r[4] is not None else None,
                    "supply_id": r[5],
                    "created_at_wb": r[6],
                    "supplier_status": r[7],
                    "wb_status": r[8],
                    "required_meta": req_m,
                    "synced_at": _dt_to_display(r[10]) if len(r) > 10 else None,
                    "product_title": r[11] if len(r) > 11 else None,
                    "product_main_image": r[12] if len(r) > 12 else None,
                }
            )
        return items, total, ""
    except Exception as e:
        return [], 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_fbs_supplies_page(
    user_id: int,
    shop_id: int,
    page: int = 1,
    page_size: int = 20,
    open_only: bool = False,
) -> tuple[list[dict], int, str]:
    allowed_sizes = (20, 50, 100, 300, 500)
    if page_size not in allowed_sizes:
        page_size = 20
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], 0, "user_id 或 shop_id 无效"
    pg = max(1, int(page))
    offset = (pg - 1) * page_size

    conn = _get_conn()
    if not conn:
        return [], 0, "未配置 MySQL"
    try:
        init_table(conn)
        where = "`user_id`=%s AND `shop_id`=%s"
        params: list = [uid, shp]
        if open_only:
            where += " AND `done`=0"
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{FBS_SUPPLY_TABLE}` WHERE {where}", tuple(params))
            r0 = cur.fetchone()
            total = int(r0[0]) if r0 and r0[0] is not None else 0
            cur.execute(
                f"""
                SELECT `supply_id_str`,`name`,`done`,`cargo_type`,`cross_border_type`,
                       `destination_office_id`,`created_at_wb`,`synced_at`
                FROM `{FBS_SUPPLY_TABLE}`
                WHERE {where}
                ORDER BY `synced_at` DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [page_size, offset]),
            )
            rows = cur.fetchall()
        items: list[dict] = []
        for r in rows or []:
            items.append(
                {
                    "supply_id": r[0],
                    "name": r[1],
                    "done": bool(r[2]) if r[2] is not None else False,
                    "cargo_type": int(r[3]) if r[3] is not None else None,
                    "cross_border_type": int(r[4]) if r[4] is not None else None,
                    "destination_office_id": int(r[5]) if r[5] is not None else None,
                    "created_at_wb": r[6],
                    "synced_at": _dt_to_display(r[7]) if len(r) > 7 else None,
                }
            )
        return items, total, ""
    except Exception as e:
        return [], 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _migrate_shop_products_media_columns(conn) -> None:
    """旧库补 main_image、images_json，避免 SELECT 报 Unknown column。"""
    alters = [
        "ADD COLUMN `main_image` varchar(600) DEFAULT NULL COMMENT '主图 URL' AFTER `title`",
        "ADD COLUMN `images_json` longtext COMMENT '多图 URL 列表 JSON' AFTER `main_image`",
    ]
    for tail in alters:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{SHOP_PRODUCT_TABLE}` {tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_shop_products_indexes(conn) -> None:
    """旧库补索引：列表按 user_id + shop_id + synced_at 排序分页。"""
    alters = [
        "ADD KEY `idx_user_shop_synced` (`user_id`,`shop_id`,`synced_at`)",
    ]
    for tail in alters:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{SHOP_PRODUCT_TABLE}` {tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_shop_products_stock_columns(conn) -> None:
    """店铺商品表：Marketplace 仓库库存快照（同步仓库库存 写入）。"""
    alters = [
        "ADD COLUMN `stock_warehouses_json` longtext COMMENT '各仓库存快照 JSON：lines/text' AFTER `raw_json`",
        "ADD COLUMN `stock_synced_at` datetime(6) DEFAULT NULL COMMENT '库存同步时间' AFTER `stock_warehouses_json`",
    ]
    for tail in alters:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{SHOP_PRODUCT_TABLE}` {tail}")
            conn.commit()
        except Exception:
            pass


def _migrate_shop_products_price_columns(conn) -> None:
    """店铺商品表：Цены и скидки 价格快照（同步价格 写入）。"""
    alters = [
        "ADD COLUMN `price_api_kopecks` bigint DEFAULT NULL COMMENT 'Prices API 列表最低价（戈比）' AFTER `stock_synced_at`",
        "ADD COLUMN `price_synced_at` datetime(6) DEFAULT NULL COMMENT '价格同步时间' AFTER `price_api_kopecks`",
        "ADD COLUMN `price_api_final_kopecks` bigint DEFAULT NULL COMMENT 'Prices API 最终价（戈比，sizes[].discountedPrice）' AFTER `price_synced_at`",
        "ADD COLUMN `price_api_basic_kopecks` bigint DEFAULT NULL COMMENT 'Prices API 划线价（戈比，sizes[].price）' AFTER `price_api_final_kopecks`",
        "ADD COLUMN `price_api_discount_pct` int DEFAULT NULL COMMENT '折扣率百分比（0-99，按 basic/final 推导）' AFTER `price_api_basic_kopecks`",
    ]
    for tail in alters:
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{SHOP_PRODUCT_TABLE}` {tail}")
            conn.commit()
        except Exception:
            pass


def _mysql_json_search_like_escape(s: str) -> str:
    """JSON_SEARCH 第三参 search_str 的 LIKE 转义：\\ % _。"""
    out: list[str] = []
    for c in str(s or ""):
        if c in ("\\", "%", "_"):
            out.append("\\" + c)
        else:
            out.append(c)
    return "".join(out)


def _mysql_like_escape(s: str) -> str:
    """普通 LIKE 字面量转义（默认转义符 \\）。"""
    out: list[str] = []
    for c in str(s or ""):
        if c in ("\\", "%", "_"):
            out.append("\\" + c)
        else:
            out.append(c)
    return "".join(out)


def _shop_products_list_search_where(raw: str) -> tuple[str, list]:
    """
    本地库列表关键词：标题、卖家编码 vendor_code、nm_id / imt_id（OR）。
    raw 已在外层做长度上限；返回 (AND (... OR ...) 片段, 参数列表)。
    """
    s = str(raw or "").strip()
    if not s:
        return "", []
    like_pat = "%" + _mysql_like_escape(s) + "%"
    parts: list[str] = [
        "sp.`title` LIKE %s",
        "(sp.`vendor_code` IS NOT NULL AND TRIM(sp.`vendor_code`) != '' AND sp.`vendor_code` LIKE %s)",
    ]
    params: list = [like_pat, like_pat]
    if s.isdigit() and len(s) <= 20:
        try:
            iv = int(s)
            parts.append("(sp.`nm_id`=%s OR sp.`imt_id`=%s)")
            params.extend([iv, iv])
        except ValueError:
            parts.append("CAST(sp.`nm_id` AS CHAR) LIKE %s")
            params.append(like_pat)
            parts.append("(sp.`imt_id` IS NOT NULL AND CAST(sp.`imt_id` AS CHAR) LIKE %s)")
            params.append(like_pat)
    else:
        parts.append("CAST(sp.`nm_id` AS CHAR) LIKE %s")
        params.append(like_pat)
        parts.append("(sp.`imt_id` IS NOT NULL AND CAST(sp.`imt_id` AS CHAR) LIKE %s)")
        params.append(like_pat)
    return " AND (" + " OR ".join(parts) + ")", params


def _stock_display_from_json_cell(cell) -> str:
    """从 stock_warehouses_json 解析列表展示文案（与 enrich 的 warehouses_text 一致）。"""
    if cell is None:
        return ""
    s = str(cell).strip()
    if not s:
        return ""
    try:
        o = json.loads(s)
        if isinstance(o, dict):
            lines = o.get("lines")
            if isinstance(lines, list) and lines:
                return "; ".join(str(x) for x in lines if x is not None and str(x).strip())
            t = o.get("text")
            if t is not None and str(t).strip():
                return str(t).strip()
    except Exception:
        pass
    return ""


def list_shop_product_nm_raw_for_stock_sync(user_id: int, shop_id: int) -> tuple[list[tuple[int, str | None]], str]:
    """
    拉取某店铺下全部 nm_id + raw_json，供全店 Marketplace 库存同步。
    返回 ([(nm_id, raw_json), ...], 错误信息)。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return [], "未配置 MySQL（wb_config.json 的 db）"
    out: list[tuple[int, str | None]] = []
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                ORDER BY `nm_id` ASC
                """,
                (uid, shp),
            )
            for row in cur.fetchall() or []:
                if not row:
                    continue
                try:
                    nmid = int(row[0])
                except (TypeError, ValueError):
                    continue
                raw_j = row[1] if len(row) > 1 else None
                out.append((nmid, raw_j))
        return out, ""
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_shop_product_nm_ids_for_price_sync(user_id: int, shop_id: int) -> tuple[list[int], str]:
    """拉取某店铺下全部 nm_id（升序），供全店 Prices API 同步。"""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return [], "未配置 MySQL（wb_config.json 的 db）"
    out: list[int] = []
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                ORDER BY `nm_id` ASC
                """,
                (uid, shp),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                try:
                    out.append(int(row[0]))
                except (TypeError, ValueError):
                    continue
        return out, ""
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_shop_product_nm_ids_for_price_sync_latest_pages(
    user_id: int, shop_id: int, max_pages: int
) -> tuple[list[int], str]:
    """
    拉取某店铺下「最新 N 页」的 nm_id（按 wb_created_at 倒序），供价格同步按最新范围执行。
    约定：每页按 100 条估算，因此 limit = max_pages * 100。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
        mp = int(max_pages)
    except (TypeError, ValueError):
        return [], "user_id 或 shop_id 或 max_pages 无效"
    if mp < 1:
        return [], ""
    if mp > 2000:
        mp = 2000
    limit_n = mp * 100
    conn = _get_conn()
    if not conn:
        return [], "未配置 MySQL（wb_config.json 的 db）"
    out: list[int] = []
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                ORDER BY
                  (`wb_created_at` IS NULL) ASC,
                  `wb_created_at` DESC,
                  `synced_at` DESC,
                  `nm_id` DESC
                LIMIT %s
                """,
                (uid, shp, int(limit_n)),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                try:
                    out.append(int(row[0]))
                except (TypeError, ValueError):
                    continue
        return out, ""
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def apply_shop_product_price_snapshots(
    user_id: int,
    shop_id: int,
    snapshots: list[tuple],
) -> tuple[int, str]:
    """
    批量写入价格快照。
    - 兼容旧形态：snapshots 为 (nm_id, price_api_kopecks)
    - 新形态：snapshots 为 (nm_id, final_kopecks, basic_kopecks, discount_pct?)
    返回 (UPDATE 累计 rowcount, 错误信息)。
    """
    if not snapshots:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    total = 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for snap in snapshots:
                if not snap:
                    continue
                try:
                    nmid = int(snap[0])
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                # 旧：仅最低价
                if len(snap) == 2:
                    try:
                        kk = int(snap[1])
                    except (TypeError, ValueError):
                        continue
                    if kk < 1:
                        continue
                    cur.execute(
                        f"""
                        UPDATE `{SHOP_PRODUCT_TABLE}`
                        SET `price_api_kopecks`=%s, `price_synced_at`=CURRENT_TIMESTAMP(6)
                        WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                        """,
                        (kk, uid, shp, nmid),
                    )
                else:
                    # 新：final/basic/discount
                    try:
                        final_k = int(snap[1]) if snap[1] is not None else None
                    except (TypeError, ValueError):
                        final_k = None
                    try:
                        basic_k = int(snap[2]) if snap[2] is not None else None
                    except (TypeError, ValueError):
                        basic_k = None
                    try:
                        disc = int(snap[3]) if len(snap) > 3 and snap[3] is not None else None
                    except (TypeError, ValueError):
                        disc = None
                    if final_k is None or final_k < 1:
                        continue
                    if basic_k is None or basic_k < 1:
                        basic_k = final_k
                    if disc is not None and (disc < 0 or disc > 99):
                        disc = None
                    cur.execute(
                        f"""
                        UPDATE `{SHOP_PRODUCT_TABLE}`
                        SET
                          `price_api_kopecks`=%s,
                          `price_api_final_kopecks`=%s,
                          `price_api_basic_kopecks`=%s,
                          `price_api_discount_pct`=%s,
                          `price_synced_at`=CURRENT_TIMESTAMP(6)
                        WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                        """,
                        (final_k, final_k, basic_k, disc, uid, shp, nmid),
                    )
                try:
                    total += int(cur.rowcount or 0)
                except (TypeError, ValueError):
                    pass
        conn.commit()
        return total, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def apply_shop_product_brand_text_batch(
    user_id: int, shop_id: int, items: list[tuple[int, str]]
) -> tuple[int, str]:
    """
    批量更新 wb_shop_products.brand（与列表「品牌」列一致）。
    items: (nm_id, brand_text)，brand_text 可为空串表示清空展示。
    """
    if not items:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    total = 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for it in items:
                if not it:
                    continue
                try:
                    nmid = int(it[0])
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                b = str(it[1] if len(it) > 1 else "")[:255]
                cur.execute(
                    f"""
                    UPDATE `{SHOP_PRODUCT_TABLE}`
                    SET `brand`=%s
                    WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                    """,
                    (b, uid, shp, nmid),
                )
                try:
                    total += int(cur.rowcount or 0)
                except (TypeError, ValueError):
                    pass
        conn.commit()
        return total, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def apply_shop_product_stock_snapshots(
    user_id: int,
    shop_id: int,
    snapshots: list[tuple[int, str]],
) -> tuple[int, str]:
    """
    批量写入库存快照：snapshots 为 (nm_id, stock_warehouses_json 字符串)。
    返回 (更新行数合计, 错误信息)。
    """
    if not snapshots:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    total = 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for nm_id, js in snapshots:
                try:
                    nmid = int(nm_id)
                except (TypeError, ValueError):
                    continue
                s = js if isinstance(js, str) else str(js or "")
                cur.execute(
                    f"""
                    UPDATE `{SHOP_PRODUCT_TABLE}`
                    SET `stock_warehouses_json`=%s, `stock_synced_at`=CURRENT_TIMESTAMP(6)
                    WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                    """,
                    (s, uid, shp, nmid),
                )
                try:
                    total += int(cur.rowcount or 0)
                except (TypeError, ValueError):
                    pass
        conn.commit()
        return total, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_shop_product_stock_warehouses_json(
    user_id: int, shop_id: int, nm_id: int
) -> tuple[str | None, str]:
    """读取店铺商品行上的 stock_warehouses_json 原文，供 PUT 库存后合并单仓数量。"""
    try:
        uid = int(user_id)
        shp = int(shop_id)
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return None, "user_id、shop_id 或 nm_id 无效"
    if nmid < 1:
        return None, "nm_id 无效"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `stock_warehouses_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                LIMIT 1
                """,
                (uid, shp, nmid),
            )
            row = cur.fetchone()
            if not row:
                return None, ""
            cell = row[0]
            if cell is None:
                return None, ""
            s = str(cell).strip()
            return (s if s else None), ""
    except Exception as e:
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_task_remark_upsert(user_id: int, task_id: str, manual_remark: str) -> tuple[bool, str]:
    """写入/更新批量任务手动备注。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "user_id 无效"
    tid = str(task_id or "").strip()
    if not tid or len(tid) > 64:
        return False, "task_id 无效"
    text = str(manual_remark or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > 2000:
        text = text[:2000]
    conn = _get_conn()
    if not conn:
        return False, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{EXCEL_TASK_REMARK_TABLE}` (`user_id`, `task_id`, `manual_remark`)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE `manual_remark`=%s, `updated_at`=CURRENT_TIMESTAMP(6)
                """,
                (uid, tid, text, text),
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


def excel_task_remarks_map_for_user(user_id: int, task_ids: list[str]) -> tuple[dict[str, str], str]:
    """批量读取备注 task_id -> 文本。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {}, "user_id 无效"
    uniq: list[str] = []
    seen: set[str] = set()
    for x in task_ids or []:
        s = str(x or "").strip()
        if s and s not in seen and len(s) <= 64:
            seen.add(s)
            uniq.append(s)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL（wb_config.json 的 db）"
    out: dict[str, str] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT `task_id`, `manual_remark` FROM `{EXCEL_TASK_REMARK_TABLE}`
                WHERE `user_id`=%s AND `task_id` IN ({ph})
                """,
                (uid, *uniq),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                out[str(row[0])] = str(row[1]) if row[1] is not None else ""
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def excel_task_remark_delete_for_user(user_id: int, task_id: str) -> None:
    """删除任务时顺带删除备注行。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return
    tid = str(task_id or "").strip()
    if not tid:
        return
    conn = _get_conn()
    if not conn:
        return
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{EXCEL_TASK_REMARK_TABLE}` WHERE `user_id`=%s AND `task_id`=%s",
                (uid, tid),
            )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _shop_product_card_image_urls(card: dict, max_count: int = 30) -> list[str]:
    """从 Content cards/list 单卡解析图片 URL（与 api_server 展示逻辑同源）。"""
    if not isinstance(card, dict) or max_count < 1:
        return []
    try:
        from services.card_fetch import image_urls_from_card
    except ImportError:
        return []
    try:
        return image_urls_from_card(card, max_count=max_count)
    except Exception:
        return []


def _tags_from_cards_list_dict(card: dict) -> list[dict]:
    """解析 get/cards/list 单卡或 raw_json 中的 tags 数组 → [{id, name, color}, ...]。"""
    if not isinstance(card, dict):
        return []
    out: list[dict] = []
    for t in card.get("tags") or []:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if tid is None:
            tid = t.get("Id") or t.get("ID")
        try:
            tid_i = int(tid)
        except (TypeError, ValueError):
            continue
        if tid_i < 1:
            continue
        name = str(t.get("name") or "").strip()[:128]
        color = str(t.get("color") or "").strip()[:32]
        out.append({"id": tid_i, "name": name, "color": color})
    return out


def _tags_from_shop_raw_json_cell(raw_j) -> list[dict]:
    """从 wb_shop_products.raw_json 单元格解析标签列表。"""
    if raw_j is None:
        return []
    try:
        if isinstance(raw_j, dict):
            c = raw_j
        else:
            s = str(raw_j).strip()
            if not s:
                return []
            c = json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(c, list):
        return _tags_from_cards_list_dict({"tags": c})
    if not isinstance(c, dict):
        return []
    return _tags_from_cards_list_dict(c)


def _primary_sku_from_cards_list_raw(raw_json: str | None) -> str:
    """从 cards/list 存入的 raw_json 取首个条码（用于列表展示）。"""
    if not raw_json or not str(raw_json).strip():
        return ""
    try:
        c = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(c, dict):
        return ""
    for sz in c.get("sizes") or []:
        if not isinstance(sz, dict):
            continue
        skus = sz.get("skus")
        if isinstance(skus, list):
            for k in skus:
                if k is not None and str(k).strip():
                    return str(k).strip()[:64]
    return ""


def _shop_card_sku_chrt_for_seller_nm(card: dict, seller_nm_id: int) -> tuple[str, int | None]:
    """
    从店铺快照卡片中解析与卖家 nm_id 对应的条码与 chrtID（与商品管理库存行口径一致）。
    """
    try:
        target = int(seller_nm_id)
    except (TypeError, ValueError):
        return "", None
    if target < 1 or not isinstance(card, dict):
        return "", None
    try:
        from wb_api import _extract_variants_from_card, size_row_chrt_id
    except ImportError:
        return _primary_sku_from_cards_list_raw(json.dumps(card, ensure_ascii=False)), None

    variants = _extract_variants_from_card(card)
    picked: dict | None = None
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") if v.get("nmID") is not None else v.get("nmId")
        try:
            if int(nid) == target:
                picked = v
                break
        except (TypeError, ValueError):
            continue
    if picked is None and len(variants) == 1 and isinstance(variants[0], dict):
        picked = variants[0]
    if not isinstance(picked, dict):
        return _primary_sku_from_cards_list_raw(json.dumps(card, ensure_ascii=False)), None

    chrt_top = size_row_chrt_id(picked)
    sku_out = ""
    chrt_out: int | None = chrt_top
    for sz in picked.get("sizes") or []:
        if not isinstance(sz, dict):
            continue
        ci = size_row_chrt_id(sz)
        if chrt_out is None and ci is not None:
            chrt_out = ci
        skus = sz.get("skus")
        if isinstance(skus, list):
            for k in skus:
                if k is not None and str(k).strip():
                    sku_out = str(k).strip()[:64]
                    break
        if sku_out:
            break
        for key in ("sku", "barcode", "wbBarcode"):
            val = sz.get(key)
            if val is not None and str(val).strip():
                sku_out = str(val).strip()[:64]
                break
        if sku_out:
            break
    if not sku_out:
        sku_out = _primary_sku_from_cards_list_raw(json.dumps(card, ensure_ascii=False))
    return sku_out, chrt_out


def _shop_card_price_product_kopecks_from_raw(raw_j) -> int | None:
    """
    从店铺快照 raw_json（Wildberries Content get/cards/list 单卡）解析**展示用**售价戈比。
    数据出处：同步商品写入表 wb_shop_products 的 raw_json 列（即接口返回的卡片 JSON）。
    Content 卡片的 sizes[] 常不带嵌套 price.product（与 wb_api 注释「content 卡 sizes 常不带价」一致），
    故须与 card_map 同源：`price_dict_from_size_row`（含 salePriceU / priceU 等）+ selling 块。
    """
    if raw_j is None:
        return None
    try:
        if isinstance(raw_j, dict):
            c = raw_j
        else:
            s = str(raw_j).strip()
            if not s:
                return None
            c = json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(c, dict):
        return None

    def _pick_pd(pd: dict) -> int | None:
        if not isinstance(pd, dict):
            return None
        for key in ("product", "basic"):
            v = pd.get(key)
            if v is None:
                continue
            try:
                k = int(v)
            except (TypeError, ValueError):
                continue
            if k > 0:
                return k
        return None

    price_dict_from_size_row = None
    selling_price_kopecks = None
    try:
        from services.card_map import price_dict_from_size_row, selling_price_kopecks
    except ImportError:
        try:
            from wb.services.card_map import price_dict_from_size_row, selling_price_kopecks
        except ImportError:
            pass

    if price_dict_from_size_row:
        for sz in c.get("sizes") or []:
            if not isinstance(sz, dict):
                continue
            k = _pick_pd(price_dict_from_size_row(sz))
            if k is not None:
                return k

    if selling_price_kopecks:
        sell = c.get("selling")
        if isinstance(sell, dict):
            bas, pr = selling_price_kopecks(sell)
            for k in (pr, bas):
                if k is not None and k > 0:
                    return int(k)

    def _rubles_to_kopecks(v) -> int | None:
        """Цены API 等场景常见「卢布小数」→ 戈比。"""
        if v is None or isinstance(v, bool):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        if x <= 0:
            return None
        return int(round(x * 100))

    for sz in c.get("sizes") or []:
        if not isinstance(sz, dict):
            continue
        for key in ("discountedPrice", "discounted_price", "clubDiscountedPrice", "club_discounted_price"):
            k = _rubles_to_kopecks(sz.get(key))
            if k is not None:
                return k

    # 兜底：嵌套 price.product / basic（与旧逻辑兼容）
    for sz in c.get("sizes") or []:
        if not isinstance(sz, dict):
            continue
        pr = sz.get("price")
        if isinstance(pr, dict):
            k = _pick_pd(pr)
            if k is not None:
                return k
    pr0 = c.get("price")
    if isinstance(pr0, dict):
        k = _pick_pd(pr0)
        if k is not None:
            return k
    return None


def _main_image_from_shop_raw_json(raw_j) -> str:
    """
    `main_image` 列为空或未回填时，从入库的 WB /content/v2/get/cards/list 原始 JSON
    （含 photos[].big / tm / c246x328 等）解析首张图 URL，与拉取时写入的 raw_json 格式一致。
    """
    if raw_j is None:
        return ""
    try:
        if isinstance(raw_j, dict):
            c = raw_j
        else:
            s = str(raw_j).strip()
            if not s:
                return ""
            c = json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(c, dict):
        return ""
    urls = _shop_product_card_image_urls(c, 1)
    return (urls[0] if urls else "")[:600]


def _dt_to_display(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat(sep=" ")
        except Exception:
            return str(v)
    return str(v)


def get_shop_product_price_api_discount_pct(user_id: int, shop_id: int, nm_id: int) -> tuple[int | None, str]:
    """单行读取 price_api_discount_pct，用于内联改价未传折扣时的缺省。"""
    try:
        uid = int(user_id)
        shp = int(shop_id)
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return None, "参数无效"
    if nmid < 1:
        return None, "nm_id 无效"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `price_api_discount_pct` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                LIMIT 1
                """,
                (uid, shp, nmid),
            )
            row = cur.fetchone()
        if not row:
            return None, ""
        v = row[0]
        if v is None:
            return None, ""
        try:
            d = int(v)
        except (TypeError, ValueError):
            return None, ""
        if d < 0 or d > 99:
            return None, ""
        return d, ""
    except Exception as e:
        return None, str(e)


def query_shop_products_page(
    user_id: int,
    shop_id: int,
    page: int = 1,
    page_size: int = 20,
    nm_id: int | None = None,
    list_search: str | None = None,
    subject_leaf_ids: list[int] | None = None,
    attach_raw_json: bool = False,
    stock_warehouse_name_prefix: str | None = None,
    filter_zero_stock: bool = False,
    filter_tag_id: int | None = None,
    time_field: str | None = None,
    time_from: datetime.date | None = None,
    time_to: datetime.date | None = None,
    sort_price: str | None = None,
    sort_time: str | None = None,
    sort_time_field: str | None = None,
) -> tuple[list[dict], int, str]:
    """
    分页查询 wb_shop_products（按 synced_at 降序）。
    page 从 1 开始；page_size 仅允许 20/50/100/300/500。
    返回 (items, total, 错误信息)。
    attach_raw_json=True 时每项含服务端专用键 _raw_json（cards/list 原始 JSON 字符串），响应前须剔除。
    stock_warehouse_name_prefix：非空时仅保留 stock_warehouses_json 中 lines（或 text）含该仓名且带数量的行
    （与入库快照「仓名 件数」一致，依赖同步仓库缓存中的名称与 WB 一致）。
    filter_zero_stock：True 时仅保留「库存快照无有效正数量」：空/缺快照，或 $.text 中按分号分段后任一段末尾均无正整数件数（与「仓名 数量」入库格式一致；与 stock_warehouse_name_prefix 互斥，由调用方保证）。
    filter_tag_id：非空时仅保留 raw_json.tags 中含该 id 的卡片（JSON_CONTAINS；用 JSON_ARRAY() 作空数组回退以兼容 MariaDB，避免 CAST('[]' AS JSON) 触发语法错误）。
    time_field：publish 按 wb_created_at（与前端「发布时间」一致），update 按 wb_updated_at（「更新时间」）；须与 time_from / time_to 至少其一同时传入才生效。
    list_search 非空时按标题、卖家编码、nm_id、imt_id 等与关键词 OR 匹配；与 nm_id 精确过滤二选一（调用方勿同时传入）。
    sort_price：asc / desc 时按本地快照折后价（COALESCE(final_kopecks, api_kopecks)，与列表展示优先顺序一致）全表排序后分页；无快照价的行排在有价行之后；再按 synced_at 降序。
    sort_time + sort_time_field：与价格排序二选一（调用方勿同时传）；按 wb_created_at（publish）或 wb_updated_at（update）字符串升序/降序；空时间排后；再按 synced_at 降序。
    """
    allowed_sizes = (20, 50, 100, 300, 500)
    if page_size not in allowed_sizes:
        page_size = 20
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], 0, "user_id 或 shop_id 无效"
    try:
        pg = max(1, int(page))
    except (TypeError, ValueError):
        pg = 1
    offset = (pg - 1) * page_size

    conn = _get_conn()
    if not conn:
        return [], 0, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        where = "sp.`user_id`=%s AND sp.`shop_id`=%s"
        params_count: list = [uid, shp]
        ls = (str(list_search).strip() if list_search is not None else "")
        if ls:
            sw, sparams = _shop_products_list_search_where(ls[:200])
            if sw:
                where += sw
                params_count.extend(sparams)
        elif nm_id is not None:
            where += " AND sp.`nm_id`=%s"
            params_count.append(int(nm_id))
        subj_sp: list[int] = []
        if subject_leaf_ids:
            for x in subject_leaf_ids:
                try:
                    xi = int(x)
                except (TypeError, ValueError):
                    continue
                if xi > 0:
                    subj_sp.append(xi)
            subj_sp = subj_sp[:800]
        if subj_sp:
            phs = ",".join(["%s"] * len(subj_sp))
            where += f" AND sp.`subject_id` IN ({phs})"
            params_count.extend(subj_sp)

        wh_name = (str(stock_warehouse_name_prefix).strip() if stock_warehouse_name_prefix is not None else "")
        wh_json_pat: str | None = None
        wh_text_like: str | None = None
        if wh_name:
            wh_json_pat = _mysql_json_search_like_escape(wh_name) + " %"
            wh_text_like = "%" + _mysql_like_escape(wh_name) + " %"
            where += (
                " AND sp.`stock_warehouses_json` IS NOT NULL AND TRIM(sp.`stock_warehouses_json`) != ''"
                " AND ("
                " JSON_SEARCH(sp.`stock_warehouses_json`, 'one', %s, '\\\\', '$.lines[*]') IS NOT NULL"
                " OR JSON_UNQUOTE(JSON_EXTRACT(sp.`stock_warehouses_json`, '$.text')) LIKE %s"
                " )"
            )
            params_count.append(wh_json_pat)
            params_count.append(wh_text_like)

        if filter_zero_stock:
            # 无快照，或 text 中不存在「空格 + 正整数」的件数（多段用 ; 分隔，与入库 text 一致）
            where += (
                " AND ("
                " sp.`stock_warehouses_json` IS NULL"
                " OR TRIM(sp.`stock_warehouses_json`) = ''"
                " OR TRIM(sp.`stock_warehouses_json`) = '{}'"
                " OR NOT ("
                " COALESCE(JSON_UNQUOTE(JSON_EXTRACT(sp.`stock_warehouses_json`, '$.text')), '')"
                " REGEXP '([;；]|^)[^;；]*[[:space:]][1-9][0-9]*'"
                " )"
                " )"
            )

        if filter_tag_id is not None:
            try:
                ftid = int(filter_tag_id)
            except (TypeError, ValueError):
                ftid = 0
            if ftid > 0:
                where += (
                    " AND sp.`raw_json` IS NOT NULL AND TRIM(sp.`raw_json`) != ''"
                    " AND JSON_CONTAINS("
                    " COALESCE(JSON_EXTRACT(sp.`raw_json`, '$.tags'), JSON_ARRAY()),"
                    " JSON_OBJECT('id', %s)"
                    " )"
                )
                params_count.append(ftid)

        tf = (str(time_field).strip().lower() if time_field is not None else "") or ""
        has_from = time_from is not None
        has_to = time_to is not None
        if tf in ("publish", "update") and (has_from or has_to):
            col_sql = "sp.`wb_created_at`" if tf == "publish" else "sp.`wb_updated_at`"
            if has_from and has_to:
                where += f" AND DATE({col_sql}) >= %s AND DATE({col_sql}) <= %s"
                params_count.append(time_from)
                params_count.append(time_to)
            elif has_from:
                where += f" AND DATE({col_sql}) >= %s"
                params_count.append(time_from)
            else:
                where += f" AND DATE({col_sql}) <= %s"
                params_count.append(time_to)

        st_dir = (str(sort_time).strip().lower() if sort_time is not None else "") or ""
        st_tf = (str(sort_time_field).strip().lower() if sort_time_field is not None else "") or ""
        if st_dir in ("asc", "desc") and st_tf in ("publish", "update"):
            tcol = "sp.`wb_created_at`" if st_tf == "publish" else "sp.`wb_updated_at`"
            dir_sql = "ASC" if st_dir == "asc" else "DESC"
            order_sql = (
                " ORDER BY "
                f" (CASE WHEN {tcol} IS NULL OR TRIM({tcol}) = '' THEN 1 ELSE 0 END) ASC, "
                f" {tcol} {dir_sql}, sp.`synced_at` DESC"
            )
        else:
            sp_dir = (str(sort_price).strip().lower() if sort_price is not None else "") or ""
            if sp_dir in ("asc", "desc"):
                dir_sql = "ASC" if sp_dir == "asc" else "DESC"
                order_sql = (
                    " ORDER BY "
                    " (CASE WHEN COALESCE(NULLIF(sp.`price_api_final_kopecks`, 0), NULLIF(sp.`price_api_kopecks`, 0)) "
                    "IS NULL THEN 1 ELSE 0 END) ASC, "
                    " COALESCE(NULLIF(sp.`price_api_final_kopecks`, 0), NULLIF(sp.`price_api_kopecks`, 0)) "
                    f"{dir_sql}, sp.`synced_at` DESC"
                )
            else:
                order_sql = " ORDER BY sp.`synced_at` DESC"

        pending_map: dict[int, dict[str, object]] = {}
        with conn.cursor() as cur:
            _shop_merge_pending_reconcile_cursor(cur, uid, shp)
            conn.commit()
            cur.execute(
                f"SELECT COUNT(*) FROM `{SHOP_PRODUCT_TABLE}` sp WHERE {where}",
                tuple(params_count),
            )
            r0 = cur.fetchone()
            total = int(r0[0]) if r0 and r0[0] is not None else 0

            cur.execute(
                f"""
                SELECT sp.`nm_id`, sp.`imt_id`, sp.`subject_id`, sp.`subject_name`, sp.`vendor_code`,
                       sp.`brand`, sp.`title`, sp.`main_image`, sp.`wb_created_at`, sp.`wb_updated_at`, sp.`synced_at`,
                       sp.`raw_json`, sp.`stock_warehouses_json`, sp.`stock_synced_at`,
                       sp.`price_api_kopecks`, sp.`price_synced_at`,
                       sp.`price_api_final_kopecks`, sp.`price_api_basic_kopecks`, sp.`price_api_discount_pct`,
                       sn.`name_zh` AS `subject_name_zh`
                FROM `{SHOP_PRODUCT_TABLE}` sp
                LEFT JOIN `{WB_SUBJECT_NODES_TABLE}` sn ON sn.`id` = sp.`subject_id`
                WHERE {where}
                {order_sql}
                LIMIT %s OFFSET %s
                """,
                tuple(params_count + [page_size, offset]),
            )
            rows = cur.fetchall()
            nms_pg: list[int] = []
            for r in rows or []:
                if not r or r[0] is None:
                    continue
                try:
                    nms_pg.append(int(r[0]))
                except (TypeError, ValueError):
                    continue
            if nms_pg:
                phg = ",".join(["%s"] * len(nms_pg))
                cur.execute(
                    f"""
                    SELECT `nm_id`, `target_imt`, `batch_id` FROM `{SHOP_MERGE_PENDING_TABLE}`
                    WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({phg})
                    """,
                    (uid, shp, *nms_pg),
                )
                for pr in cur.fetchall() or []:
                    if not pr or pr[0] is None:
                        continue
                    try:
                        pn = int(pr[0])
                    except (TypeError, ValueError):
                        continue
                    try:
                        pt = int(pr[1]) if pr[1] is not None else 0
                    except (TypeError, ValueError):
                        pt = 0
                    pb = str(pr[2]).strip() if pr[2] is not None else ""
                    if pn > 0 and pt > 0 and pb:
                        pending_map[pn] = {"target_imt": pt, "batch_id": pb}

        collect_cny_rate_shop: float | None = None
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate
        try:
            collect_cny_rate_shop = float(get_cny_rub_rate())
        except (TypeError, ValueError):
            collect_cny_rate_shop = None
        if collect_cny_rate_shop is not None and collect_cny_rate_shop <= 0:
            collect_cny_rate_shop = None

        items: list[dict] = []
        for r in rows or []:
            if not r:
                continue
            main_raw = r[7] if len(r) > 7 else None
            wb_created_cell = r[8] if len(r) > 8 else None
            wb_upd = r[9] if len(r) > 9 else None
            synced = r[10] if len(r) > 10 else None
            raw_j = r[11] if len(r) > 11 else None
            stock_j = r[12] if len(r) > 12 else None
            stock_sync_cell = r[13] if len(r) > 13 else None
            price_api_cell = r[14] if len(r) > 14 else None
            price_sync_cell = r[15] if len(r) > 15 else None
            price_final_cell = r[16] if len(r) > 16 else None
            price_basic_cell = r[17] if len(r) > 17 else None
            price_disc_cell = r[18] if len(r) > 18 else None
            subj_zh_cell = r[19] if len(r) > 19 else None
            subj_zh = (str(subj_zh_cell).strip() if subj_zh_cell is not None else "") or ""
            sid_i = int(r[2]) if r[2] is not None else None
            subj_raw = (str(r[3]) if r[3] is not None else "")[:255]
            main_s = (str(main_raw).strip()[:600] if main_raw is not None else "") or ""
            if not main_s:
                main_s = _main_image_from_shop_raw_json(raw_j)
            # 价格快照：优先 final，其次旧最低价字段
            pp_kop_api: int | None = None
            for cell in (price_final_cell, price_api_cell):
                if cell is None:
                    continue
                try:
                    k_api = int(cell)
                    if k_api > 0:
                        pp_kop_api = k_api
                        break
                except (TypeError, ValueError):
                    continue
            pp_kop_raw = _shop_card_price_product_kopecks_from_raw(raw_j)
            pp_kop = pp_kop_api if pp_kop_api is not None else pp_kop_raw
            price_disp = _format_price_product_rub(pp_kop)
            rub_i = _kopecks_to_rub_int_round_display(pp_kop)
            cny_ref = (
                _rub_int_to_publish_cny_4dp(rub_i, collect_cny_rate_shop)
                if (rub_i is not None and collect_cny_rate_shop is not None)
                else None
            )
            list_cny_main, list_rub_der = all_products_list_price_cny_rub_display(
                rub_i, collect_cny_rate_shop
            )
            nmid_i = int(r[0]) if r[0] is not None else None
            pend_i = pending_map.get(nmid_i) if nmid_i is not None else None
            mt_pend: int | None = None
            bid_pend: str | None = None
            if isinstance(pend_i, dict):
                try:
                    if pend_i.get("target_imt") is not None:
                        mt_pend = int(pend_i["target_imt"])
                except (TypeError, ValueError):
                    mt_pend = None
                if mt_pend is not None and mt_pend < 1:
                    mt_pend = None
                _pb = str(pend_i.get("batch_id") or "").strip()
                bid_pend = _pb if _pb else None
            row_d: dict = {
                "nm_id": nmid_i,
                "imt_id": int(r[1]) if r[1] is not None else None,
                "merge_pending_target_imt": mt_pend,
                "merge_pending_batch_id": bid_pend,
                "subject_id": sid_i,
                "subject_name": subj_raw,
                "subject_name_zh": subj_zh or None,
                "subject_display": subject_display_text(
                    sid_i,
                    subject_name_zh=subj_zh or None,
                    subject_name_raw=subj_raw or None,
                ),
                "vendor_code": (str(r[4]) if r[4] is not None else "")[:256],
                "brand": (str(r[5]) if r[5] is not None else "")[:255],
                "title": (str(r[6]) if r[6] is not None else "")[:500],
                "main_image": main_s,
                "wb_created_at": str(wb_created_cell)[:64] if wb_created_cell is not None else "",
                "wb_updated_at": str(wb_upd)[:64] if wb_upd is not None else "",
                "synced_at": _dt_to_display(synced),
                "sku": _primary_sku_from_cards_list_raw(str(raw_j) if raw_j is not None else None),
                "updated_at": _dt_to_display(synced)
                or (str(wb_upd)[:64] if wb_upd is not None else ""),
                "stock_warehouses_text": _stock_display_from_json_cell(stock_j),
                "stock_synced_at": _dt_to_display(stock_sync_cell),
                "price_synced_at": _dt_to_display(price_sync_cell),
                "price_display": price_disp,
                "collect_price_cny": cny_ref,
                "list_price_cny_main": list_cny_main,
                "list_price_rub_derived": list_rub_der,
                # 新：同步价格三项（按 API 原始数值×100 存，展示时转 ¥）
                "price_api_final_cny": (float(int(price_final_cell)) / 100.0) if price_final_cell is not None and str(price_final_cell).strip() != "" else None,
                "price_api_basic_cny": (float(int(price_basic_cell)) / 100.0) if price_basic_cell is not None and str(price_basic_cell).strip() != "" else None,
                "price_api_discount_pct": int(price_disc_cell) if price_disc_cell is not None and str(price_disc_cell).strip() != "" else None,
                "tags": _tags_from_shop_raw_json_cell(raw_j),
            }
            if attach_raw_json:
                row_d["_raw_json"] = raw_j
            items.append(row_d)
        return items, total, ""
    except Exception as e:
        return [], 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_tags_snapshot_batch(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, list[dict]], str]:
    """
    批量读取当前页商品在本地 raw_json 中的 tags（用于 WB link 前合并已有标签）。
    返回 ({ nm_id: [ {id,name,color}, ... ] }, 错误信息)。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL（wb_config.json 的 db）"
    out: dict[int, list[dict]] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT `nm_id`, `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                try:
                    nid = int(row[0])
                except (TypeError, ValueError):
                    continue
                out[nid] = _tags_from_shop_raw_json_cell(row[1])
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_cards_snapshot_batch(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, dict], str]:
    """
    批量读取本地店铺商品列表（wb_shop_products）中的 raw_json 卡片快照。
    返回 ({ nm_id: card_dict }, 错误信息)。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL（wb_config.json 的 db）"
    out: dict[int, dict] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT `nm_id`, `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for row in cur.fetchall() or []:
                if not row or row[0] is None:
                    continue
                try:
                    nid = int(row[0])
                except (TypeError, ValueError):
                    continue
                raw = row[1] if len(row) > 1 else None
                if raw is None or not str(raw).strip():
                    continue
                try:
                    obj = json.loads(raw)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    out[nid] = obj
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_price_fields_for_nm_ids_batch(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, dict], str]:
    """
    批量读取 wb_shop_products 中与「商品管理」列表 query_shop_products_page 相同口径的价格展示字段。
    键为卖家侧 nm_id（与 shop_product_cards_snapshot_batch 一致）。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL（wb_config.json 的 db）"
    collect_cny_rate_shop: float | None = None
    try:
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate

        collect_cny_rate_shop = float(get_cny_rub_rate())
    except (TypeError, ValueError):
        collect_cny_rate_shop = None
    if collect_cny_rate_shop is not None and collect_cny_rate_shop <= 0:
        collect_cny_rate_shop = None
    out: dict[int, dict] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT sp.`nm_id`, sp.`synced_at`, sp.`raw_json`,
                       sp.`subject_id`, sp.`subject_name`,
                       sn.`name_zh` AS `subject_name_zh`,
                       sp.`stock_warehouses_json`, sp.`stock_synced_at`,
                       sp.`price_api_kopecks`, sp.`price_synced_at`,
                       sp.`price_api_final_kopecks`, sp.`price_api_basic_kopecks`, sp.`price_api_discount_pct`
                FROM `{SHOP_PRODUCT_TABLE}` sp
                LEFT JOIN `{WB_SUBJECT_NODES_TABLE}` sn ON sn.`id` = sp.`subject_id`
                WHERE sp.`user_id`=%s AND sp.`shop_id`=%s AND sp.`nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for r in cur.fetchall() or []:
                if not r:
                    continue
                try:
                    nid = int(r[0]) if r[0] is not None else 0
                except (TypeError, ValueError):
                    continue
                if nid < 1:
                    continue
                raw_j = r[2] if len(r) > 2 else None
                subject_id_cell = r[3] if len(r) > 3 else None
                subject_raw_cell = r[4] if len(r) > 4 else None
                subject_zh_cell = r[5] if len(r) > 5 else None
                stock_j = r[6] if len(r) > 6 else None
                stock_sync_cell = r[7] if len(r) > 7 else None
                price_api_cell = r[8] if len(r) > 8 else None
                price_sync_cell = r[9] if len(r) > 9 else None
                price_final_cell = r[10] if len(r) > 10 else None
                price_basic_cell = r[11] if len(r) > 11 else None
                price_disc_cell = r[12] if len(r) > 12 else None
                pp_kop_api: int | None = None
                for cell in (price_final_cell, price_api_cell):
                    if cell is None:
                        continue
                    try:
                        k_api = int(cell)
                        if k_api > 0:
                            pp_kop_api = k_api
                            break
                    except (TypeError, ValueError):
                        continue
                pp_kop_raw = _shop_card_price_product_kopecks_from_raw(raw_j)
                pp_kop = pp_kop_api if pp_kop_api is not None else pp_kop_raw
                price_disp = _format_price_product_rub(pp_kop)
                rub_i = _kopecks_to_rub_int_round_display(pp_kop)
                cny_ref = (
                    _rub_int_to_publish_cny_4dp(rub_i, collect_cny_rate_shop)
                    if (rub_i is not None and collect_cny_rate_shop is not None)
                    else None
                )
                list_cny_main, list_rub_der = all_products_list_price_cny_rub_display(
                    rub_i, collect_cny_rate_shop
                )
                subj_id = None
                try:
                    subj_id = int(subject_id_cell) if subject_id_cell is not None else None
                except (TypeError, ValueError):
                    subj_id = None
                subj_raw = (str(subject_raw_cell).strip() if subject_raw_cell is not None else "") or ""
                subj_zh = (str(subject_zh_cell).strip() if subject_zh_cell is not None else "") or ""
                subj_disp = subject_display_text(
                    subj_id,
                    subject_name_zh=subj_zh or None,
                    subject_name_raw=subj_raw or None,
                )
                c_dict: dict | None = None
                if raw_j is not None:
                    if isinstance(raw_j, dict):
                        c_dict = raw_j
                    else:
                        try:
                            rs = str(raw_j).strip()
                            c_dict = json.loads(rs) if rs else None
                        except (json.JSONDecodeError, TypeError):
                            c_dict = None
                sku_v, chrt_v = ("", None)
                if isinstance(c_dict, dict):
                    sku_v, chrt_v = _shop_card_sku_chrt_for_seller_nm(c_dict, int(nid))
                out[int(nid)] = {
                    "subject_id": subj_id,
                    "subject_name": subj_raw[:255] if subj_raw else "",
                    "subject_name_zh": subj_zh[:255] if subj_zh else None,
                    "subject_display": subj_disp,
                    "sku": sku_v,
                    "chrt_id": chrt_v,
                    "stock_warehouses_text": _stock_display_from_json_cell(stock_j),
                    "stock_synced_at": _dt_to_display(stock_sync_cell),
                    "price_display": price_disp,
                    "collect_price_cny": cny_ref,
                    "list_price_cny_main": list_cny_main,
                    "list_price_rub_derived": list_rub_der,
                    "price_api_final_cny": (
                        (float(int(price_final_cell)) / 100.0)
                        if price_final_cell is not None and str(price_final_cell).strip() != ""
                        else None
                    ),
                    "price_api_basic_cny": (
                        (float(int(price_basic_cell)) / 100.0)
                        if price_basic_cell is not None and str(price_basic_cell).strip() != ""
                        else None
                    ),
                    "price_api_discount_pct": (
                        int(price_disc_cell)
                        if price_disc_cell is not None and str(price_disc_cell).strip() != ""
                        else None
                    ),
                    "price_synced_at": _dt_to_display(price_sync_cell),
                }
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _shop_card_root_imt_id_from_dict(c_dict: dict | None) -> int | None:
    if not isinstance(c_dict, dict):
        return None
    for k in ("imtID", "imtId", "imt_id"):
        if k not in c_dict:
            continue
        raw = c_dict.get(k)
        if raw is None or (isinstance(raw, str) and not str(raw).strip()):
            continue
        try:
            v = int(raw)
            return v if v > 0 else None
        except (TypeError, ValueError):
            continue
    return None


def shop_product_move_nm_merge_context_batch(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, dict], str]:
    """
    供商品管理「合并 SKU」校验：每 nm 返回 imt_id、subject_id。
    imt_id 优先表列 `imt_id`，为空时尝试从 raw_json 卡片根节点解析。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, ""
    conn = _get_conn()
    if not conn:
        return {}, "未配置 MySQL（wb_config.json 的 db）"
    out: dict[int, dict] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT sp.`nm_id`, sp.`imt_id`, sp.`subject_id`, sp.`raw_json`
                FROM `{SHOP_PRODUCT_TABLE}` sp
                WHERE sp.`user_id`=%s AND sp.`shop_id`=%s AND sp.`nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for r in cur.fetchall() or []:
                if not r:
                    continue
                try:
                    nid = int(r[0]) if r[0] is not None else 0
                except (TypeError, ValueError):
                    continue
                if nid < 1:
                    continue
                imt_cell = r[1] if len(r) > 1 else None
                subj_cell = r[2] if len(r) > 2 else None
                raw_j = r[3] if len(r) > 3 else None
                imt_id: int | None = None
                if imt_cell is not None and str(imt_cell).strip() != "":
                    try:
                        imt_id = int(imt_cell)
                        if imt_id < 1:
                            imt_id = None
                    except (TypeError, ValueError):
                        imt_id = None
                c_dict: dict | None = None
                if raw_j is not None:
                    if isinstance(raw_j, dict):
                        c_dict = raw_j
                    else:
                        try:
                            rs = str(raw_j).strip()
                            c_dict = json.loads(rs) if rs else None
                        except (json.JSONDecodeError, TypeError):
                            c_dict = None
                if imt_id is None:
                    imt_id = _shop_card_root_imt_id_from_dict(c_dict)
                subj_id: int | None = None
                if subj_cell is not None and str(subj_cell).strip() != "":
                    try:
                        subj_id = int(subj_cell)
                        if subj_id < 1:
                            subj_id = None
                    except (TypeError, ValueError):
                        subj_id = None
                out[int(nid)] = {"imt_id": imt_id, "subject_id": subj_id}
        return out, ""
    except Exception as e:
        return {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_cards_and_price_fields_batch(
    user_id: int, shop_id: int, nm_ids: list[int]
) -> tuple[dict[int, dict], dict[int, dict], str]:
    """
    一次查询 wb_shop_products，每行只解析 raw_json 一次，同时产出：
    - 与 shop_product_cards_snapshot_batch 一致的卡片 dict（供 content 卡展开）
    - 与 shop_product_price_fields_for_nm_ids_batch 一致的价格/类目/库存展示字段
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return {}, {}, "user_id 或 shop_id 无效"
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}, {}, ""
    conn = _get_conn()
    if not conn:
        return {}, {}, "未配置 MySQL（wb_config.json 的 db）"
    collect_cny_rate_shop: float | None = None
    try:
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate

        collect_cny_rate_shop = float(get_cny_rub_rate())
    except (TypeError, ValueError):
        collect_cny_rate_shop = None
    if collect_cny_rate_shop is not None and collect_cny_rate_shop <= 0:
        collect_cny_rate_shop = None
    cards_out: dict[int, dict] = {}
    price_out: dict[int, dict] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(uniq))
            cur.execute(
                f"""
                SELECT sp.`nm_id`, sp.`synced_at`, sp.`raw_json`,
                       sp.`subject_id`, sp.`subject_name`,
                       sn.`name_zh` AS `subject_name_zh`,
                       sp.`stock_warehouses_json`, sp.`stock_synced_at`,
                       sp.`price_api_kopecks`, sp.`price_synced_at`,
                       sp.`price_api_final_kopecks`, sp.`price_api_basic_kopecks`, sp.`price_api_discount_pct`
                FROM `{SHOP_PRODUCT_TABLE}` sp
                LEFT JOIN `{WB_SUBJECT_NODES_TABLE}` sn ON sn.`id` = sp.`subject_id`
                WHERE sp.`user_id`=%s AND sp.`shop_id`=%s AND sp.`nm_id` IN ({ph})
                """,
                (uid, shp, *uniq),
            )
            for r in cur.fetchall() or []:
                if not r:
                    continue
                try:
                    nid = int(r[0]) if r[0] is not None else 0
                except (TypeError, ValueError):
                    continue
                if nid < 1:
                    continue
                raw_j = r[2] if len(r) > 2 else None
                subject_id_cell = r[3] if len(r) > 3 else None
                subject_raw_cell = r[4] if len(r) > 4 else None
                subject_zh_cell = r[5] if len(r) > 5 else None
                stock_j = r[6] if len(r) > 6 else None
                stock_sync_cell = r[7] if len(r) > 7 else None
                price_api_cell = r[8] if len(r) > 8 else None
                price_sync_cell = r[9] if len(r) > 9 else None
                price_final_cell = r[10] if len(r) > 10 else None
                price_basic_cell = r[11] if len(r) > 11 else None
                price_disc_cell = r[12] if len(r) > 12 else None
                c_dict: dict | None = None
                if raw_j is not None:
                    if isinstance(raw_j, dict):
                        c_dict = raw_j
                    else:
                        try:
                            rs = str(raw_j).strip()
                            c_dict = json.loads(rs) if rs else None
                        except (json.JSONDecodeError, TypeError):
                            c_dict = None
                if isinstance(c_dict, dict):
                    cards_out[int(nid)] = c_dict
                pp_kop_raw = _shop_card_price_product_kopecks_from_raw(
                    c_dict if c_dict is not None else raw_j
                )
                pp_kop_api: int | None = None
                for cell in (price_final_cell, price_api_cell):
                    if cell is None:
                        continue
                    try:
                        k_api = int(cell)
                        if k_api > 0:
                            pp_kop_api = k_api
                            break
                    except (TypeError, ValueError):
                        continue
                pp_kop = pp_kop_api if pp_kop_api is not None else pp_kop_raw
                price_disp = _format_price_product_rub(pp_kop)
                rub_i = _kopecks_to_rub_int_round_display(pp_kop)
                cny_ref = (
                    _rub_int_to_publish_cny_4dp(rub_i, collect_cny_rate_shop)
                    if (rub_i is not None and collect_cny_rate_shop is not None)
                    else None
                )
                list_cny_main, list_rub_der = all_products_list_price_cny_rub_display(
                    rub_i, collect_cny_rate_shop
                )
                subj_id = None
                try:
                    subj_id = int(subject_id_cell) if subject_id_cell is not None else None
                except (TypeError, ValueError):
                    subj_id = None
                subj_raw = (str(subject_raw_cell).strip() if subject_raw_cell is not None else "") or ""
                subj_zh = (str(subject_zh_cell).strip() if subject_zh_cell is not None else "") or ""
                subj_disp = subject_display_text(
                    subj_id,
                    subject_name_zh=subj_zh or None,
                    subject_name_raw=subj_raw or None,
                )
                sku_v, chrt_v = ("", None)
                if isinstance(c_dict, dict):
                    sku_v, chrt_v = _shop_card_sku_chrt_for_seller_nm(c_dict, int(nid))
                price_out[int(nid)] = {
                    "subject_id": subj_id,
                    "subject_name": subj_raw[:255] if subj_raw else "",
                    "subject_name_zh": subj_zh[:255] if subj_zh else None,
                    "subject_display": subj_disp,
                    "sku": sku_v,
                    "chrt_id": chrt_v,
                    "stock_warehouses_text": _stock_display_from_json_cell(stock_j),
                    "stock_synced_at": _dt_to_display(stock_sync_cell),
                    "price_display": price_disp,
                    "collect_price_cny": cny_ref,
                    "list_price_cny_main": list_cny_main,
                    "list_price_rub_derived": list_rub_der,
                    "price_api_final_cny": (
                        (float(int(price_final_cell)) / 100.0)
                        if price_final_cell is not None and str(price_final_cell).strip() != ""
                        else None
                    ),
                    "price_api_basic_cny": (
                        (float(int(price_basic_cell)) / 100.0)
                        if price_basic_cell is not None and str(price_basic_cell).strip() != ""
                        else None
                    ),
                    "price_api_discount_pct": (
                        int(price_disc_cell)
                        if price_disc_cell is not None and str(price_disc_cell).strip() != ""
                        else None
                    ),
                    "price_synced_at": _dt_to_display(price_sync_cell),
                }
        return cards_out, price_out, ""
    except Exception as e:
        return {}, {}, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


# 标签聚合是 wb_shop_products 全表扫 + JSON_EXTRACT，十几 k 行 + 公网 MySQL 单次跑十几秒。
# 标签集合变化频率极低（只在卖家添加/删除标签时变），用进程级 5 分钟缓存把这个查询从 N 次/秒
# 降到 N 次/5min；shop_products 增改时由 invalidate 接口主动失效。
_SHOP_TAGS_CACHE_LOCK = threading.Lock()
_SHOP_TAGS_CACHE: dict[tuple[int, int], tuple[float, list[dict]]] = {}


def _shop_tags_cache_ttl_sec() -> float:
    raw = (os.environ.get("WB_SHOP_TAGS_CACHE_TTL") or "").strip()
    if raw:
        try:
            v = float(raw)
            if v >= 0:
                return v
        except ValueError:
            pass
    return 300.0


def shop_products_distinct_tags_invalidate(user_id: int, shop_id: int) -> None:
    """同步商品 / 改标签后调用，让下一次 tags-local 重算。"""
    try:
        key = (int(user_id), int(shop_id))
    except (TypeError, ValueError):
        return
    with _SHOP_TAGS_CACHE_LOCK:
        _SHOP_TAGS_CACHE.pop(key, None)
    with _WB_OFFICIAL_TAGS_CACHE_LOCK:
        _WB_OFFICIAL_TAGS_CACHE.pop(key, None)


# WB 官方标签目录（/content/v2/tags）的进程级缓存；比本地聚合缓存更短，
# 因为创建/改名/删标签都在本进程内走官方接口，这里在那些接口处会被显式失效，
# 仅兜底别的进程通过官方后台直接改动的情况。
_WB_OFFICIAL_TAGS_CACHE_LOCK = threading.Lock()
_WB_OFFICIAL_TAGS_CACHE: dict[tuple[int, int], tuple[float, list[dict]]] = {}


def _wb_official_tags_cache_ttl_sec() -> float:
    raw = (os.environ.get("WB_OFFICIAL_TAGS_CACHE_TTL") or "").strip()
    if raw:
        try:
            v = float(raw)
            if v >= 0:
                return v
        except ValueError:
            pass
    return 60.0


def wb_official_tags_cache_get(user_id: int, shop_id: int) -> list[dict] | None:
    try:
        key = (int(user_id), int(shop_id))
    except (TypeError, ValueError):
        return None
    ttl = _wb_official_tags_cache_ttl_sec()
    if ttl <= 0:
        return None
    now = time.monotonic()
    with _WB_OFFICIAL_TAGS_CACHE_LOCK:
        hit = _WB_OFFICIAL_TAGS_CACHE.get(key)
    if hit and (now - hit[0]) < ttl:
        return [dict(t) for t in hit[1]]
    return None


def wb_official_tags_cache_put(user_id: int, shop_id: int, tags: list[dict]) -> None:
    try:
        key = (int(user_id), int(shop_id))
    except (TypeError, ValueError):
        return
    if _wb_official_tags_cache_ttl_sec() <= 0:
        return
    with _WB_OFFICIAL_TAGS_CACHE_LOCK:
        _WB_OFFICIAL_TAGS_CACHE[key] = (time.monotonic(), [dict(t) for t in tags])


def wb_official_tags_cache_invalidate(user_id: int, shop_id: int) -> None:
    try:
        key = (int(user_id), int(shop_id))
    except (TypeError, ValueError):
        return
    with _WB_OFFICIAL_TAGS_CACHE_LOCK:
        _WB_OFFICIAL_TAGS_CACHE.pop(key, None)


def shop_products_distinct_tags_from_snapshots(user_id: int, shop_id: int) -> tuple[list[dict], str]:
    """
    从本店已同步商品的 raw_json.tags 聚合去重（不调用 WB）。
    供「按标签筛选」等 UI；名称以本地快照为准，与 WB 后台改名可能略有滞后。
    返回 ([{id, name, color}, ...] 按名称排序), 错误信息。

    带 5 分钟进程级缓存，避免大店（万行级）每开一次商品管理就跑全表扫 + JSON_EXTRACT。
    新一次"同步商品"完成后会失效缓存（见 shop_products_distinct_tags_invalidate）。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return [], "user_id 或 shop_id 无效"
    cache_key = (uid, shp)
    ttl = _shop_tags_cache_ttl_sec()
    now = time.monotonic()
    if ttl > 0:
        with _SHOP_TAGS_CACHE_LOCK:
            hit = _SHOP_TAGS_CACHE.get(cache_key)
        if hit and (now - hit[0]) < ttl:
            # 返回拷贝避免被外层意外篡改
            return [dict(t) for t in hit[1]], ""

    conn = _get_conn()
    if not conn:
        return [], "未配置 MySQL（wb_config.json 的 db）"
    by_id: dict[int, dict] = {}
    try:
        init_table(conn)
        with conn.cursor() as cur:
            # 只读 $.tags 片段，避免把整卡 raw_json（可数百 KB/行）拉进 Python
            cur.execute(
                f"""
                SELECT JSON_EXTRACT(`raw_json`, '$.tags') AS `jtags`
                FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                  AND `raw_json` IS NOT NULL AND TRIM(`raw_json`) != ''
                  AND JSON_EXTRACT(`raw_json`, '$.tags') IS NOT NULL
                """,
                (uid, shp),
            )
            batch = 400
            while True:
                rows = cur.fetchmany(batch)
                if not rows:
                    break
                for row in rows:
                    if not row:
                        continue
                    for t in _tags_from_shop_raw_json_cell(row[0]):
                        tid = int(t["id"])
                        if tid not in by_id:
                            by_id[tid] = {
                                "id": tid,
                                "name": str(t.get("name") or "").strip()[:128],
                                "color": str(t.get("color") or "").strip()[:32],
                            }
                        else:
                            old = by_id[tid]
                            nn = str(t.get("name") or "").strip()[:128]
                            on = str(old.get("name") or "").strip()
                            if len(nn) > len(on):
                                old["name"] = nn
                            col = str(t.get("color") or "").strip()[:32]
                            if col and not str(old.get("color") or "").strip():
                                old["color"] = col
            tags = sorted(
                by_id.values(),
                key=lambda x: ((x.get("name") or "").lower() or ("id" + str(x["id"])), x["id"]),
            )
            if ttl > 0:
                with _SHOP_TAGS_CACHE_LOCK:
                    _SHOP_TAGS_CACHE[cache_key] = (time.monotonic(), [dict(t) for t in tags])
            return tags, ""
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_set_tags_in_raw_json(user_id: int, shop_id: int, nm_id: int, tags: list[dict]) -> tuple[bool, str]:
    """将 WB 卡片 tags 写回 wb_shop_products.raw_json（不改变其它字段）。"""
    try:
        uid = int(user_id)
        shp = int(shop_id)
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return False, "参数无效"
    if nmid < 1:
        return False, "nm_id 无效"
    norm: list[dict] = []
    seen: set[int] = set()
    for t in tags or []:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        try:
            tid_i = int(tid)
        except (TypeError, ValueError):
            continue
        if tid_i < 1 or tid_i in seen:
            continue
        seen.add(tid_i)
        norm.append(
            {
                "id": tid_i,
                "name": str(t.get("name") or "").strip()[:128],
                "color": str(t.get("color") or "").strip()[:32],
            }
        )
    conn = _get_conn()
    if not conn:
        return False, "未配置 MySQL"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                LIMIT 1
                """,
                (uid, shp, nmid),
            )
            row = cur.fetchone()
            if not row:
                return False, "本地无该 nm 商品记录"
            raw = row[0]
            try:
                if raw and str(raw).strip():
                    obj = json.loads(raw)
                else:
                    obj = {}
            except (json.JSONDecodeError, TypeError):
                obj = {}
            if not isinstance(obj, dict):
                obj = {}
            obj["tags"] = norm
            new_raw = json.dumps(obj, ensure_ascii=False)
            cur.execute(
                f"""
                UPDATE `{SHOP_PRODUCT_TABLE}`
                SET `raw_json`=%s
                WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                LIMIT 1
                """,
                (new_raw, uid, shp, nmid),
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


def shop_products_remove_tag_from_all_raw_json(user_id: int, shop_id: int, tag_id: int) -> tuple[int, str]:
    """
    从该店铺下所有已同步商品的 raw_json.tags 中移除指定标签 id。
    用于 WB 侧已删除标签后，本地快照与列表/筛选不再保留该分类（不等下次全量同步）。
    返回 (成功更新的行数, 错误信息)；错误非空表示未提交任何更新。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
        tid = int(tag_id)
    except (TypeError, ValueError):
        return 0, "user_id、shop_id 或 tag_id 无效"
    if uid < 1 or shp < 1 or tid < 1:
        return 0, "user_id、shop_id 或 tag_id 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                  AND `raw_json` IS NOT NULL AND TRIM(`raw_json`) != ''
                  AND JSON_CONTAINS(
                        COALESCE(JSON_EXTRACT(`raw_json`, '$.tags'), JSON_ARRAY()),
                        JSON_OBJECT('id', %s)
                      )
                """,
                (uid, shp, tid),
            )
            rows = cur.fetchall() or []

        def _tag_obj_is_removed_id(x) -> bool:
            if not isinstance(x, dict):
                return False
            try:
                return int(x.get("id")) == tid
            except (TypeError, ValueError):
                return False

        updated = 0
        with conn.cursor() as curu:
            for r in rows:
                if not r or len(r) < 2:
                    continue
                nmid_raw, raw = r[0], r[1]
                try:
                    nmid = int(nmid_raw)
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                try:
                    obj = json.loads(raw) if raw and str(raw).strip() else {}
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                tags = obj.get("tags")
                if not isinstance(tags, list) or not tags:
                    continue
                new_tags = [t for t in tags if not _tag_obj_is_removed_id(t)]
                if len(new_tags) == len(tags):
                    continue
                obj["tags"] = new_tags
                try:
                    new_raw = json.dumps(obj, ensure_ascii=False)
                except (TypeError, ValueError):
                    continue
                curu.execute(
                    f"""
                    UPDATE `{SHOP_PRODUCT_TABLE}`
                    SET `raw_json`=%s
                    WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                    LIMIT 1
                    """,
                    (new_raw, uid, shp, nmid),
                )
                rc = getattr(curu, "rowcount", None)
                if rc is not None and int(rc) > 0:
                    updated += int(rc)
        conn.commit()
        return updated, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_products_prune_tags_to_official_ids(user_id: int, shop_id: int, official_tag_ids) -> tuple[int, str]:
    """
    将本店 wb_shop_products.raw_json.tags 中「标签 id 不在 WB 当前卖家标签目录里」的项全部删掉。
    用于官方已删除/失效的标签仍残留在本地快照时与 GET /content/v2/tags 对齐（不必等全量同步商品）。
    official_tag_ids 为当前官方返回的全部合法 id；若为空则清空所有商品的 tags 数组。
    返回 (成功更新的行数, 错误信息)。
    """
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    if uid < 1 or shp < 1:
        return 0, "user_id 或 shop_id 无效"
    allowed: set[int] = set()
    for x in official_tag_ids or []:
        try:
            xi = int(x)
        except (TypeError, ValueError):
            continue
        if xi > 0:
            allowed.add(xi)
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            # 不在 SQL 里用 JSON_LENGTH 过滤：部分 MariaDB 版本对 EXTRACT/CAST 组合表现不一致，会导致选不到行、修剪永远不执行。
            cur.execute(
                f"""
                SELECT `nm_id`, `raw_json` FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `shop_id`=%s
                  AND `raw_json` IS NOT NULL AND TRIM(`raw_json`) != ''
                """,
                (uid, shp),
            )
            rows = cur.fetchall() or []

        def _tag_id(x):
            if not isinstance(x, dict):
                return None
            try:
                return int(x.get("id"))
            except (TypeError, ValueError):
                return None

        updated = 0
        with conn.cursor() as curu:
            for r in rows:
                if not r or len(r) < 2:
                    continue
                try:
                    nmid = int(r[0])
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                raw = r[1]
                try:
                    obj = json.loads(raw) if raw and str(raw).strip() else {}
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                tags = obj.get("tags")
                if not isinstance(tags, list) or not tags:
                    continue
                new_tags = []
                for t in tags:
                    tid = _tag_id(t)
                    if tid is None or tid < 1:
                        continue
                    if tid in allowed:
                        new_tags.append(t)
                if len(new_tags) == len(tags):
                    continue
                obj["tags"] = new_tags
                try:
                    new_raw = json.dumps(obj, ensure_ascii=False)
                except (TypeError, ValueError):
                    continue
                curu.execute(
                    f"""
                    UPDATE `{SHOP_PRODUCT_TABLE}`
                    SET `raw_json`=%s
                    WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id`=%s
                    LIMIT 1
                    """,
                    (new_raw, uid, shp, nmid),
                )
                rc = getattr(curu, "rowcount", None)
                if rc is not None and int(rc) > 0:
                    updated += int(rc)
        conn.commit()
        return updated, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_imt_id_map_by_seller(seller_sid: str, nm_ids: list) -> dict[int, int]:
    """
    从 wb_shop_products 按 seller_sid + nm_id 批量取 imt_id（数据分析等按 nm 对齐展示）。
    返回 { nm_id: imt_id }，仅包含库内有非空 imt_id 的行。
    """
    sid = (seller_sid or "").strip()[:128]
    if not sid or not nm_ids:
        return {}
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}

    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, int] = {}
    chunk_size = 400
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for i in range(0, len(uniq), chunk_size):
                part = uniq[i : i + chunk_size]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `nm_id`, MAX(`imt_id`) AS `imt`
                    FROM `{SHOP_PRODUCT_TABLE}`
                    WHERE `seller_sid`=%s AND `nm_id` IN ({ph}) AND `imt_id` IS NOT NULL
                    GROUP BY `nm_id`
                    """,
                    (sid, *part),
                )
                for row in cur.fetchall() or []:
                    if not row:
                        continue
                    try:
                        nid = int(row[0])
                        im = int(row[1]) if row[1] is not None else None
                    except (TypeError, ValueError):
                        continue
                    if im is not None:
                        out[nid] = im
        return out
    except Exception:
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_main_image_map_by_seller(seller_sid: str, nm_ids: list) -> dict[int, str]:
    """
    从 wb_shop_products 按 seller_sid + nm_id 批量取 main_image（与商品管理列表主图同源）。
    返回 { nm_id: url }，仅包含库内有非空 main_image 的行。
    """
    sid = (seller_sid or "").strip()[:128]
    if not sid or not nm_ids:
        return {}
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}

    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, str] = {}
    chunk_size = 400
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for i in range(0, len(uniq), chunk_size):
                part = uniq[i : i + chunk_size]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `nm_id`, `main_image`
                    FROM `{SHOP_PRODUCT_TABLE}`
                    WHERE `seller_sid`=%s AND `nm_id` IN ({ph})
                      AND `main_image` IS NOT NULL AND TRIM(`main_image`)<>''
                    """,
                    (sid, *part),
                )
                for row in cur.fetchall() or []:
                    if not row:
                        continue
                    try:
                        nid = int(row[0])
                    except (TypeError, ValueError):
                        continue
                    u = (str(row[1]) if row[1] is not None else "").strip()
                    if u:
                        out[nid] = u
        return out
    except Exception:
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def shop_product_wb_created_at_map_by_seller(seller_sid: str, nm_ids: list) -> dict[int, str]:
    """
    从 wb_shop_products 按 seller_sid + nm_id 批量取 wb_created_at（Content cards/list 的 createdAt）。
    用于数据分析「发布日期」展示；返回 { nm_id: 日期字符串 }，值已截成便于展示的 YYYY-MM-DD 或原串前段。
    """
    sid = (seller_sid or "").strip()[:128]
    if not sid or not nm_ids:
        return {}
    uniq: list[int] = []
    seen: set[int] = set()
    for x in nm_ids:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            uniq.append(n)
    if not uniq:
        return {}

    def _norm(s: object) -> str:
        t = (str(s) if s is not None else "").strip()
        if not t:
            return ""
        if len(t) >= 10 and t[4] == "-" and t[7] == "-":
            return t[:10]
        return t[:19] if len(t) > 19 else t

    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, str] = {}
    chunk_size = 400
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for i in range(0, len(uniq), chunk_size):
                part = uniq[i : i + chunk_size]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"""
                    SELECT `nm_id`, MAX(`wb_created_at`) AS `wb_c`
                    FROM `{SHOP_PRODUCT_TABLE}`
                    WHERE `seller_sid`=%s AND `nm_id` IN ({ph})
                      AND `wb_created_at` IS NOT NULL AND TRIM(`wb_created_at`) <> ''
                    GROUP BY `nm_id`
                    """,
                    (sid, *part),
                )
                for row in cur.fetchall() or []:
                    if not row:
                        continue
                    try:
                        nid = int(row[0])
                    except (TypeError, ValueError):
                        continue
                    nv = _norm(row[1])
                    if nv:
                        out[nid] = nv
        return out
    except Exception:
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def create_shop_product_sync_run(user_id: int, shop_id: int, seller_sid: str, nm_id_filter: int | None = None) -> tuple[int | None, str]:
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        sid = (seller_sid or "").strip()[:128]
        if not sid:
            return None, "seller_sid 不能为空"
        uid = int(user_id)
        shp = int(shop_id)
        nmf = None if nm_id_filter is None else int(nm_id_filter)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{SHOP_PRODUCT_SYNC_RUN_TABLE}`
                (`user_id`,`shop_id`,`seller_sid`,`nm_id_filter`,`status`)
                VALUES (%s,%s,%s,%s,'running')
                """,
                (uid, shp, sid, nmf),
            )
            rid = cur.lastrowid
        conn.commit()
        return (int(rid) if rid is not None else None), ""
    except Exception as e:
        return None, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_shop_products_from_cards(
    user_id: int,
    shop_id: int,
    seller_sid: str,
    cards: list[dict],
    sync_run_id: int | None = None,
) -> tuple[int, int, str]:
    """
    将 WB cards/list 返回卡片批量写入 wb_shop_products。
    返回 (成功写入条数, 失败条数, 错误信息)。
    """
    if not isinstance(cards, list):
        return 0, 0, ""
    conn = _get_conn()
    if not conn:
        return 0, 0, "未配置 MySQL（wb_config.json 的 db）"
    ok_n = 0
    fail_n = 0
    try:
        init_table(conn)
        uid = int(user_id)
        shp = int(shop_id)
        sid = (seller_sid or "").strip()[:128]
        if not sid:
            return 0, 0, "seller_sid 不能为空"
        with conn.cursor() as cur:
            for c in cards:
                if not isinstance(c, dict):
                    continue
                nm_raw = c.get("nmID") if "nmID" in c else c.get("nmId")
                try:
                    nm_id = int(nm_raw)
                except (TypeError, ValueError):
                    fail_n += 1
                    continue
                imt_raw = c.get("imtID") if "imtID" in c else c.get("imtId")
                try:
                    imt_id = int(imt_raw) if imt_raw is not None else None
                except (TypeError, ValueError):
                    imt_id = None
                subject_raw = c.get("subjectID") if "subjectID" in c else c.get("subjectId")
                try:
                    subject_id = int(subject_raw) if subject_raw is not None else None
                except (TypeError, ValueError):
                    subject_id = None
                subject_name = str(c.get("subjectName") or c.get("subject_name") or "")[:255]
                vendor_code = str(c.get("vendorCode") or c.get("vendor_code") or "")[:256]
                brand = str(c.get("brand") or "")[:255]
                title = str(c.get("title") or c.get("name") or "")[:500]
                img_urls = _shop_product_card_image_urls(c, 30)
                main_image = (img_urls[0] if img_urls else "")[:600]
                images_json = json.dumps(img_urls, ensure_ascii=False) if img_urls else None
                wb_created_at = str(c.get("createdAt") or c.get("created_at") or "")[:64]
                wb_updated_at = str(c.get("updatedAt") or c.get("updated_at") or "")[:64]
                try:
                    raw_json = json.dumps(c, ensure_ascii=False)
                except Exception:
                    raw_json = "{}"
                try:
                    cur.execute(
                        f"""
                        INSERT INTO `{SHOP_PRODUCT_TABLE}`
                        (`user_id`,`shop_id`,`seller_sid`,`nm_id`,`imt_id`,`subject_id`,`subject_name`,
                         `vendor_code`,`brand`,`title`,`main_image`,`images_json`,
                         `wb_created_at`,`wb_updated_at`,`raw_json`,
                         `sync_run_id`,`synced_at`)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP(6))
                        ON DUPLICATE KEY UPDATE
                          `seller_sid`=VALUES(`seller_sid`),
                          `imt_id`=VALUES(`imt_id`),
                          `subject_id`=VALUES(`subject_id`),
                          `subject_name`=VALUES(`subject_name`),
                          `vendor_code`=VALUES(`vendor_code`),
                          `brand`=VALUES(`brand`),
                          `title`=VALUES(`title`),
                          `main_image`=VALUES(`main_image`),
                          `images_json`=VALUES(`images_json`),
                          `wb_created_at`=VALUES(`wb_created_at`),
                          `wb_updated_at`=VALUES(`wb_updated_at`),
                          `raw_json`=VALUES(`raw_json`),
                          `sync_run_id`=VALUES(`sync_run_id`),
                          `synced_at`=CURRENT_TIMESTAMP(6)
                        """,
                        (
                            uid,
                            shp,
                            sid,
                            nm_id,
                            imt_id,
                            subject_id,
                            subject_name,
                            vendor_code,
                            brand,
                            title,
                            main_image,
                            images_json,
                            wb_created_at,
                            wb_updated_at,
                            raw_json,
                            (int(sync_run_id) if sync_run_id is not None else None),
                        ),
                    )
                    ok_n += 1
                except Exception:
                    fail_n += 1
                    continue
        conn.commit()
        return ok_n, fail_n, ""
    except Exception as e:
        return ok_n, fail_n, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def delete_shop_products_not_in_nm_ids(user_id: int, shop_id: int, keep_nm_ids: set[int]) -> tuple[int, str]:
    """
    全量对账：删除 wb_shop_products 中该 user_id+shop_id 下、nm_id 不在 keep_nm_ids 内的快照。
    keep_nm_ids 为空时表示 WB 侧本店铺无在售列表项，删除该店铺下全部本地快照行。
    返回 (删除行数, 错误信息)。

    审计：
      - 删除前先 SELECT COUNT(*) 得到「本店铺当前快照数」，与 keep_nm_ids 规模对比
      - 大规模删除（>= DELETE_AUDIT_WARN_THRESHOLD）会打印高亮警告行到 stdout（被 wbweb_subprocess.log 捕获）
      - keep_nm_ids 为空时额外打印 WARN-EMPTY-KEEP，便于事后追溯
    """
    DELETE_AUDIT_WARN_THRESHOLD = 100
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    if not isinstance(keep_nm_ids, set):
        try:
            keep_nm_ids = set(int(x) for x in keep_nm_ids if x is not None)
        except (TypeError, ValueError):
            return 0, "keep_nm_ids 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    deleted = 0
    try:
        init_table(conn)
        # 删除前快照：当前本店铺本地快照行数、最新/最旧 synced_at
        current_count = 0
        with conn.cursor() as cur_pre:
            cur_pre.execute(
                f"SELECT COUNT(*) FROM `{SHOP_PRODUCT_TABLE}` WHERE `user_id`=%s AND `shop_id`=%s",
                (uid, shp),
            )
            row = cur_pre.fetchone()
            current_count = int((row[0] if row else 0) or 0)
        audit_prefix = "[wb_sync_audit][delete_not_in_nm_ids]"
        print(
            f"{audit_prefix} uid={uid} shop_id={shp} "
            f"local_snapshot_before={current_count} keep_nm_ids_size={len(keep_nm_ids)}",
            flush=True,
        )
        if not keep_nm_ids and current_count > 0:
            print(
                f"{audit_prefix} WARN-EMPTY-KEEP uid={uid} shop_id={shp} "
                f"about_to_delete_ALL={current_count} rows (keep_nm_ids is empty)",
                flush=True,
            )
        with conn.cursor() as cur:
            if not keep_nm_ids:
                cur.execute(
                    f"DELETE FROM `{SHOP_PRODUCT_TABLE}` WHERE `user_id`=%s AND `shop_id`=%s",
                    (uid, shp),
                )
                deleted = cur.rowcount if cur.rowcount is not None else 0
            else:
                cur.execute("DROP TEMPORARY TABLE IF EXISTS `_wb_sync_keep_nm`")
                cur.execute(
                    "CREATE TEMPORARY TABLE `_wb_sync_keep_nm` (`nm_id` BIGINT NOT NULL PRIMARY KEY)"
                )
                ids = list(keep_nm_ids)
                chunk = 800
                for i in range(0, len(ids), chunk):
                    part = ids[i : i + chunk]
                    ph = ",".join(["(%s)"] * len(part))
                    cur.execute(
                        f"INSERT IGNORE INTO `_wb_sync_keep_nm` (`nm_id`) VALUES {ph}",
                        tuple(part),
                    )
                cur.execute(
                    f"""
                    DELETE FROM `{SHOP_PRODUCT_TABLE}`
                    WHERE `user_id`=%s AND `shop_id`=%s
                      AND `nm_id` NOT IN (SELECT `nm_id` FROM `_wb_sync_keep_nm`)
                    """,
                    (uid, shp),
                )
                deleted = cur.rowcount if cur.rowcount is not None else 0
        conn.commit()
        if deleted >= DELETE_AUDIT_WARN_THRESHOLD:
            print(
                f"{audit_prefix} WARN-LARGE-DELETE uid={uid} shop_id={shp} "
                f"deleted={deleted} (threshold={DELETE_AUDIT_WARN_THRESHOLD}) keep={len(keep_nm_ids)}",
                flush=True,
            )
        else:
            print(
                f"{audit_prefix} ok uid={uid} shop_id={shp} deleted={deleted} keep={len(keep_nm_ids)}",
                flush=True,
            )
        return int(deleted), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(
            f"[wb_sync_audit][delete_not_in_nm_ids] FAIL uid={uid} shop_id={shp} err={e}",
            flush=True,
        )
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def delete_shop_products_by_nm_ids(user_id: int, shop_id: int, nm_ids: list) -> tuple[int, str]:
    """
    按 nm_id 列表删除 wb_shop_products 中该 user_id+shop_id 下的快照行。
    返回 (删除行数, 错误信息)。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = list(dict.fromkeys(ids))
    if not ids:
        return 0, ""
    try:
        uid = int(user_id)
        shp = int(shop_id)
    except (TypeError, ValueError):
        return 0, "user_id 或 shop_id 无效"
    conn = _get_conn()
    if not conn:
        return 0, "未配置 MySQL（wb_config.json 的 db）"
    total_del = 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            chunk = 500
            for i in range(0, len(ids), chunk):
                part = ids[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"DELETE FROM `{SHOP_PRODUCT_TABLE}` WHERE `user_id`=%s AND `shop_id`=%s AND `nm_id` IN ({ph})",
                    (uid, shp) + tuple(part),
                )
                rc = cur.rowcount
                total_del += int(rc) if rc is not None else 0
        conn.commit()
        return total_del, ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def finish_shop_product_sync_run(
    run_id: int,
    fetched_count: int,
    upsert_count: int,
    failed_count: int,
    status: str = "done",
    note: str = "",
) -> str:
    conn = _get_conn()
    if not conn:
        return "未配置 MySQL（wb_config.json 的 db）"
    try:
        init_table(conn)
        rid = int(run_id)
        st = (status or "done")[:32]
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{SHOP_PRODUCT_SYNC_RUN_TABLE}`
                SET `finished_at`=CURRENT_TIMESTAMP(6),
                    `status`=%s,
                    `fetched_count`=%s,
                    `upsert_count`=%s,
                    `failed_count`=%s,
                    `note`=%s
                WHERE `id`=%s
                """,
                (
                    st,
                    max(0, int(fetched_count)),
                    max(0, int(upsert_count)),
                    max(0, int(failed_count)),
                    (note or "")[:2000],
                    rid,
                ),
            )
        conn.commit()
        return ""
    except Exception as e:
        return str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def save_browser_search_catalog_batch(rows: list[dict]) -> tuple[int | None, str]:
    """
    写入一批「搜索页 catalog」采集结果。
    每项: keyword(str), url(str), pages(int), ids(list[int]), note(str)。
    返回 (run_id, 错误信息)；错误为空表示成功。
    """
    if not rows:
        return None, "无数据"
    conn = _get_conn()
    if not conn:
        return None, "未配置 MySQL（wb_config.json 的 db）"
    try:
        _ensure_browser_search_collect_tables(conn)
        seen_nm: set[int] = set()
        for r in rows:
            if not isinstance(r, dict):
                continue
            raw_ids = r.get("ids")
            if not isinstance(raw_ids, list):
                continue
            for x in raw_ids:
                try:
                    seen_nm.add(int(x))
                except (TypeError, ValueError):
                    pass
        total_dedup = len(seen_nm)
        task_count = len(rows)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{BROWSER_SEARCH_COLLECT_RUN_TABLE}`
                (`task_count`, `total_nm_dedup`) VALUES (%s, %s)
                """,
                (task_count, total_dedup),
            )
            run_id = cur.lastrowid
            for i, r in enumerate(rows):
                if not isinstance(r, dict):
                    continue
                kw = (r.get("keyword") or "")[:768]
                url = r.get("url") or ""
                try:
                    pages = max(1, int(r.get("pages") or 1))
                except (TypeError, ValueError):
                    pages = 1
                raw_ids = r.get("ids")
                ids_list: list[int] = []
                if isinstance(raw_ids, list):
                    for x in raw_ids:
                        try:
                            ids_list.append(int(x))
                        except (TypeError, ValueError):
                            pass
                nm_count = len(ids_list)
                note = r.get("note")
                note_s = str(note) if note is not None else ""
                if len(note_s) > 65000:
                    note_s = note_s[:65000] + "…"
                status = "完成" if nm_count > 0 else "失败"
                try:
                    nm_json = json.dumps(ids_list, ensure_ascii=False)
                except TypeError:
                    nm_json = "[]"
                cur.execute(
                    f"""
                    INSERT INTO `{BROWSER_SEARCH_COLLECT_TASK_TABLE}`
                    (`run_id`, `seq_no`, `keyword`, `search_url`, `pages`, `status`,
                     `nm_count`, `nm_ids_json`, `note`)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        int(run_id),
                        i + 1,
                        kw or None,
                        url,
                        pages,
                        status,
                        nm_count,
                        nm_json,
                        note_s or None,
                    ),
                )
        conn.commit()
        return int(run_id), ""
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        err = str(e)
        print(f"[WB DB] save_browser_search_catalog_batch 失败: {e}", flush=True)
        return None, err
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _directory_cache_ttl_sec() -> float | None:
    """
    directory 字典缓存是否按时间失效。
    - 返回 None：永不过期，数据持久在表里，除非请求带 ?refresh=1 或手工改库。
    - 返回正数：超过该秒数后下次访问会重新请求 WB 并覆盖表内数据。
    环境变量 WB_DIRECTORY_CACHE_TTL：
      未设置、空、0、never、off → 永不过期（默认，适合「参考字典表」长期复用）；
      例如 86400 表示最多缓存一天，便于跟上 WB 侧字典微调。
    """
    raw = (os.environ.get("WB_DIRECTORY_CACHE_TTL") or "0").strip().lower()
    if raw in ("", "0", "never", "off", "none", "inf", "infinity"):
        return None
    try:
        v = float(raw)
        if v <= 0:
            return None
        return max(60.0, v)
    except ValueError:
        return None


def _ensure_content_directory_cache_table(conn) -> None:
    """WB GET /content/v2/directory/{kind} 规范化结果缓存，减轻重复请求延迟。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{CONTENT_DIRECTORY_CACHE_TABLE}` (
      `kind` varchar(32) NOT NULL COMMENT 'colors/countries/...',
      `locale_key` varchar(32) NOT NULL DEFAULT '' COMMENT '与请求 locale 一致，空为不传 locale',
      `items_json` mediumtext NOT NULL COMMENT '[{{value,label}},...]',
      `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
      PRIMARY KEY (`kind`, `locale_key`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB Content directory 缓存';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {CONTENT_DIRECTORY_CACHE_TABLE} 失败: {e}", flush=True)


def _parse_directory_cache_items_list(data: list) -> list:
    out: list[dict] = []
    for x in data:
        if isinstance(x, dict) and x.get("value") is not None:
            entry = {
                "value": str(x.get("value", "")).strip(),
                "label": str(x.get("label") or x.get("value") or "").strip()
                or str(x.get("value", "")).strip(),
            }
            alts = x.get("altNames")
            if isinstance(alts, list) and alts:
                entry["altNames"] = [
                    str(a).strip() for a in alts if str(a).strip()
                ][:24]
            out.append(entry)
    return out


def get_content_directory_cache(kind: str, locale_key: str | None) -> list | None:
    """
    表内有数据且（未启用 TTL 或 未过期）时返回 items，否则 None。
    locale_key 与 api 侧一致：不传 locale 时用 ''。
    """
    conn = _get_conn()
    if not conn:
        return None
    k = (kind or "").strip().lower()[:32]
    lk = (locale_key or "").strip()[:32]
    if not k:
        return None
    ttl = _directory_cache_ttl_sec()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `items_json`, `updated_at` FROM `{CONTENT_DIRECTORY_CACHE_TABLE}` "
                "WHERE `kind`=%s AND `locale_key`=%s",
                (k, lk),
            )
            row = cur.fetchone()
        if not row:
            return None
        js, updated_at = row[0], row[1]
        if updated_at is None:
            return None
        if isinstance(updated_at, str):
            try:
                updated_at = datetime.datetime.fromisoformat(
                    updated_at.replace("Z", "+00:00")
                ).replace(tzinfo=None)
            except ValueError:
                return None
        elif getattr(updated_at, "tzinfo", None) is not None:
            updated_at = updated_at.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        if ttl is not None:
            now = datetime.datetime.now()
            age = (now - updated_at).total_seconds()
            if age > ttl:
                return None
        data = json.loads(js) if isinstance(js, str) else []
        if not isinstance(data, list):
            return None
        return _parse_directory_cache_items_list(data)
    except Exception as e:
        print(f"[WB DB] directory cache 读取失败: {e}", flush=True)
        return None


def get_content_directory_cache_ignore_ttl(kind: str, locale_key: str | None) -> list | None:
    """不校验 TTL，有则返回（WB 不可用时兜底）。"""
    conn = _get_conn()
    if not conn:
        return None
    k = (kind or "").strip().lower()[:32]
    lk = (locale_key or "").strip()[:32]
    if not k:
        return None
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `items_json` FROM `{CONTENT_DIRECTORY_CACHE_TABLE}` "
                "WHERE `kind`=%s AND `locale_key`=%s",
                (k, lk),
            )
            row = cur.fetchone()
        if not row:
            return None
        js = row[0]
        data = json.loads(js) if isinstance(js, str) else []
        if not isinstance(data, list):
            return None
        out = _parse_directory_cache_items_list(data)
        return out if out else None
    except Exception as e:
        print(f"[WB DB] directory cache 过期兜底读取失败: {e}", flush=True)
        return None


def ensure_content_directory_cache_ready() -> None:
    """确保缓存表存在（编辑页首次拉 directory 时可能尚未跑过 init_table）。"""
    conn = _get_conn()
    if conn:
        _ensure_content_directory_cache_table(conn)


def save_content_directory_cache(kind: str, locale_key: str | None, items: list) -> None:
    """写入或覆盖缓存。"""
    conn = _get_conn()
    if not conn:
        return
    k = (kind or "").strip().lower()[:32]
    lk = (locale_key or "").strip()[:32]
    if not k:
        return
    norm: list[dict] = []
    for x in items or []:
        if not isinstance(x, dict):
            continue
        v = x.get("value")
        if v is None:
            continue
        vs = str(v).strip()
        if not vs:
            continue
        lab = x.get("label")
        ls = str(lab).strip() if lab is not None else vs
        if not ls:
            ls = vs
        entry: dict = {"value": vs, "label": ls}
        alts = x.get("altNames")
        if isinstance(alts, list) and alts:
            entry["altNames"] = [
                str(a).strip() for a in alts if str(a).strip()
            ][:24]
        norm.append(entry)
    try:
        js = json.dumps(norm, ensure_ascii=False)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{CONTENT_DIRECTORY_CACHE_TABLE}`
                  (`kind`, `locale_key`, `items_json`)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE
                  `items_json` = VALUES(`items_json`),
                  `updated_at` = CURRENT_TIMESTAMP(6)
                """,
                (k, lk, js),
            )
        conn.commit()
    except Exception as e:
        print(f"[WB DB] directory cache 写入失败: {e}", flush=True)


def _ensure_charc_label_zh_table(conn) -> None:
    """charcs 属性名 俄→简中 持久化表（独立表，与采集主表同库）。"""
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{CHARC_LABEL_ZH_TABLE}` (
      `id` int unsigned NOT NULL AUTO_INCREMENT,
      `source_label` varchar(384) NOT NULL COMMENT '原始属性名(俄文等)',
      `label_zh` varchar(384) NOT NULL COMMENT '简体中文展示',
      `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
      `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      UNIQUE KEY `uk_source_label` (`source_label`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='WB 俄英等→简中翻译缓存（charcs 属性名、商品标题等，DeepSeek 回填）';
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception as e:
        print(f"[WB DB] 创建 {CHARC_LABEL_ZH_TABLE} 失败: {e}", flush=True)
    _ensure_charc_label_zh_label_ru_column(conn)


def _ensure_charc_label_zh_label_ru_column(conn) -> None:
    """品牌等场景：可选俄文展示列（老库 ALTER 追加）。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SHOW COLUMNS FROM `{CHARC_LABEL_ZH_TABLE}` LIKE %s",
                ("label_ru",),
            )
            if cur.fetchone():
                return
            cur.execute(
                f"ALTER TABLE `{CHARC_LABEL_ZH_TABLE}` "
                f"ADD COLUMN `label_ru` varchar(384) DEFAULT NULL "
                f"COMMENT '俄文等展示（品牌下拉等）' AFTER `label_zh`"
            )
        conn.commit()
    except Exception as e:
        print(f"[WB DB] ALTER {CHARC_LABEL_ZH_TABLE} label_ru: {e}", flush=True)


def charc_label_zh_batch_get(labels: list) -> dict[str, str]:
    """按原文批量查询已有中文名。"""
    conn = _get_conn()
    if not conn or not labels:
        return {}
    uniq: list[str] = []
    seen: set[str] = set()
    for x in labels:
        s = str(x).strip() if x is not None else ""
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    if not uniq:
        return {}
    out: dict[str, str] = {}
    try:
        _ensure_charc_label_zh_table(conn)
        step = 200
        with conn.cursor() as cur:
            for i in range(0, len(uniq), step):
                part = uniq[i : i + step]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"SELECT `source_label`, `label_zh` FROM `{CHARC_LABEL_ZH_TABLE}` "
                    f"WHERE `source_label` IN ({ph})",
                    part,
                )
                for row in cur.fetchall():
                    k, v = row[0], row[1]
                    if k and v:
                        out[str(k)] = str(v)
        return out
    except Exception as e:
        print(f"[WB DB] charc_label_zh_batch_get: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def charc_label_zh_batch_get_zh_ru(labels: list) -> dict[str, dict[str, str]]:
    """按原文查已有简中与俄文展示；返回 {source: {\"zh\": str, \"ru\": str}}，缺省字段为空串。"""
    conn = _get_conn()
    if not conn or not labels:
        return {}
    uniq: list[str] = []
    seen: set[str] = set()
    for x in labels:
        s = str(x).strip() if x is not None else ""
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    if not uniq:
        return {}
    out: dict[str, dict[str, str]] = {}
    try:
        _ensure_charc_label_zh_table(conn)
        step = 200
        with conn.cursor() as cur:
            for i in range(0, len(uniq), step):
                part = uniq[i : i + step]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"SELECT `source_label`, `label_zh`, `label_ru` FROM `{CHARC_LABEL_ZH_TABLE}` "
                    f"WHERE `source_label` IN ({ph})",
                    part,
                )
                for row in cur.fetchall():
                    k, z, r = row[0], row[1], row[2] if len(row) > 2 else None
                    if not k:
                        continue
                    ks = str(k)
                    out[ks] = {
                        "zh": str(z).strip() if z else "",
                        "ru": str(r).strip() if r else "",
                    }
        return out
    except Exception as e:
        print(f"[WB DB] charc_label_zh_batch_get_zh_ru: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def charc_label_zh_upsert_zh_ru_rows(rows: list[tuple[str, str, str | None]]) -> int:
    """
    写入或更新 source 的简中与可选俄文。
    ru 为 None 或空串时不覆盖库内已有 label_ru。
    """
    if not rows:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    cleaned: list[tuple[str, str, str | None]] = []
    for a, b, c in rows:
        ks = str(a).strip()[:384]
        zs = str(b).strip()[:384]
        if not ks or not zs:
            continue
        rs = str(c).strip()[:384] if c is not None and str(c).strip() else None
        cleaned.append((ks, zs, rs))
    if not cleaned:
        return 0
    try:
        _ensure_charc_label_zh_table(conn)
        sql = (
            f"INSERT INTO `{CHARC_LABEL_ZH_TABLE}` (`source_label`, `label_zh`, `label_ru`) "
            f"VALUES (%s, %s, %s) "
            f"ON DUPLICATE KEY UPDATE "
            f"`label_zh` = VALUES(`label_zh`), "
            f"`label_ru` = IF(VALUES(`label_ru`) IS NOT NULL AND VALUES(`label_ru`) <> '', "
            f"VALUES(`label_ru`), `label_ru`)"
        )
        with conn.cursor() as cur:
            cur.executemany(sql, cleaned)
        conn.commit()
        return len(cleaned)
    except Exception as e:
        print(f"[WB DB] charc_label_zh_upsert_zh_ru_rows: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def charc_label_zh_upsert_many(mapping: dict[str, str]) -> int:
    """写入或更新翻译；返回尝试写入条数（非严格 rowcount）。"""
    if not mapping:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    rows: list[tuple[str, str]] = []
    for k, v in mapping.items():
        ks = str(k).strip()[:384]
        vs = str(v).strip()[:384]
        if ks and vs:
            rows.append((ks, vs))
    if not rows:
        return 0
    try:
        _ensure_charc_label_zh_table(conn)
        sql = (
            f"INSERT INTO `{CHARC_LABEL_ZH_TABLE}` (`source_label`, `label_zh`) VALUES (%s, %s) "
            f"ON DUPLICATE KEY UPDATE `label_zh` = VALUES(`label_zh`)"
        )
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        conn.commit()
        return len(rows)
    except Exception as e:
        print(f"[WB DB] charc_label_zh_upsert_many: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _migrate_claim_columns(conn):
    """店铺绑定状态：0 未绑定 1 已绑定店铺 2 已发布。"""
    for col_sql in (
        "ADD COLUMN `claim_status` tinyint NOT NULL DEFAULT 0 COMMENT '0未绑定 1已绑定店铺 2已发布'",
        "ADD COLUMN `claimed_seller_sid` varchar(128) DEFAULT NULL COMMENT '绑定店铺的 seller sid'",
        "ADD COLUMN `claimed_at` datetime DEFAULT NULL COMMENT '绑定店铺时间'",
    ):
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {col_sql}")
            conn.commit()
        except Exception:
            pass


def _migrate_claim_warehouse_columns(conn):
    """可选：卖家仓库 ID / 名称（WB Marketplace 仓库）。"""
    for col_sql in (
        "ADD COLUMN `claimed_warehouse_id` bigint DEFAULT NULL COMMENT '所选卖家仓库 ID'",
        "ADD COLUMN `claimed_warehouse_name` varchar(512) DEFAULT NULL COMMENT '所选卖家仓库名称'",
    ):
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {col_sql}")
            conn.commit()
        except Exception:
            pass


def _migrate_pending_stock_amount_column(conn):
    """计划上架数量：本地保存，WB 发布成功后再写入 Marketplace 库存。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE `{TABLE_NAME}` "
                f"ADD COLUMN `pending_stock_amount` int DEFAULT NULL "
                f"COMMENT '计划上架库存数量，发布成功后写 WB；NULL 表示未设置'"
            )
        conn.commit()
    except Exception:
        pass


def _migrate_collected_auth_user_id(conn) -> None:
    """采集行归属登录用户：我的采集仅按 auth_user_id 可见。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE `{TABLE_NAME}` "
                f"ADD COLUMN `auth_user_id` int unsigned DEFAULT NULL "
                f"COMMENT 'WB采集台登录用户 id（wb_users.id）'"
            )
        conn.commit()
    except Exception:
        pass
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE `{TABLE_NAME}` ADD KEY `idx_collected_auth_user` (`auth_user_id`)"
            )
        conn.commit()
    except Exception:
        pass
    # 旧版本曾按 claimed_seller_sid 回填；当前总表已去除流程字段，不再依赖该回填。


def _migrate_collected_products_list_indexes(conn) -> None:
    """
    选品市场 query_collected_products_page(view=all)：默认 ORDER BY id DESC；可选 sm_created_sort 按时间
    + 可选 subject_id IN（如家具等多叶子类目筛选用）。
    无索引时大表易全表扫描 + filesort；COUNT 与列表并行各跑一次，索引可明显缩短耗时。
    """
    for key_sql in (
        "ADD KEY `idx_collected_created_at` (`created_at`)",
        "ADD KEY `idx_collected_subject_created` (`subject_id`, `created_at`)",
        # 与 ORDER BY created_at DESC, updated_at DESC 对齐，减轻类目筛选后的二次排序
        "ADD KEY `idx_collected_subject_created_updated` (`subject_id`, `created_at`, `updated_at`)",
    ):
        try:
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` {key_sql}")
            conn.commit()
        except Exception:
            pass


def update_product_specs_kv(
    nm_id: int,
    kv: dict | None = None,
    *,
    card_create_date_raw: str | None = None,
    card_update_date_raw: str | None = None,
) -> bool:
    """
    更新商详页解析出的 WB 侧属性键值（Характеристики 等），用于对照发布 characteristics。
    可选写入 card.json 的 create_date / update_date（UTC，见 card_create_date_utc / card_update_date_utc）。
    不采集卖家自定义货号、自建分类等内部字段。
    """
    kv = kv if isinstance(kv, dict) else {}
    create_dt = _parse_card_iso_datetime_utc_naive(card_create_date_raw)
    update_dt = _parse_card_iso_datetime_utc_naive(card_update_date_raw)
    if not kv and create_dt is None and update_dt is None:
        return True
    conn = _get_conn()
    if not conn:
        return False
    try:
        init_table(conn)
        sets: list[str] = []
        args: list = []
        if kv:
            j = json.dumps(kv, ensure_ascii=False)
            if len(j) > 15 * 1024 * 1024:
                j = j[: 15 * 1024 * 1024]
            sets.append("`product_specs_kv_json` = %s")
            args.append(j)
        if create_dt is not None:
            sets.append("`card_create_date_utc` = %s")
            args.append(create_dt)
        if update_dt is not None:
            sets.append("`card_update_date_utc` = %s")
            args.append(update_dt)
        if not sets:
            return True
        sets.append("`updated_at` = CURRENT_TIMESTAMP")
        sql = f"UPDATE `{TABLE_NAME}` SET {', '.join(sets)} WHERE `nm_id` = %s"
        args.append(int(nm_id))
        with conn.cursor() as cur:
            cur.execute(sql, tuple(args))
            n = cur.rowcount
        conn.commit()
        return n > 0
    except Exception as e:
        print(f"[WB DB] 更新 product_specs_kv 失败 nm_id={nm_id}: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _all_images_has_usable_main(all_images) -> bool:
    """至少有一张非空主图 URL（与入库 main_image 判定一致）。"""
    return bool(all_images and str(all_images[0] or "").strip())


def _product_dict_has_collect_price(p: dict) -> bool:
    """任一条尺码或顶层 price 含 basic/product（戈比，非 None 即视为有价）。"""
    if not isinstance(p, dict):
        return False
    top = p.get("price")
    if isinstance(top, dict) and (
        top.get("basic") is not None or top.get("product") is not None
    ):
        return True
    for sz in p.get("sizes") or []:
        if not isinstance(sz, dict):
            continue
        pr = sz.get("price")
        if isinstance(pr, dict) and (
            pr.get("basic") is not None or pr.get("product") is not None
        ):
            return True
    return False


def _kopecks_to_rub_int_trunc(k) -> int | None:
    """WB 戈比 → 卢布整数（截断），与编辑页 kopecksToRubString / trunc 一致。"""
    if k is None:
        return None
    try:
        n = int(float(k))
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    rub = n // 100
    return rub if rub >= 1 else 1


def _rub_int_to_publish_cny_4dp(rub_int: int, rate: float) -> float | None:
    """卢布整数 ÷ 汇率 → 人民币参考价，保留 4 位小数（与编辑页 collectSizes 写入精度一致）。"""
    if rub_int < 1 or not rate or rate <= 0:
        return None
    cny = float(rub_int) / float(rate)
    if cny <= 0 or cny >= 1_000_000_000:
        return None
    return round(cny, 4)


def all_products_list_price_cny_rub_display(
    rub_int_from_api: int | None, rate_rub_per_cny: float | None
) -> tuple[float | None, float | None]:
    """
    商品管理列表专用展示（不落库）：业务上将「API 折算后的卢布整数」主行展示为人民币金额，
    副行展示为 该数 × 汇率(卢布/元) 的卢布参考价。rate 为 get_cny_rub_rate()（1 元人民币折合多少卢布）。
    """
    if rub_int_from_api is None:
        return None, None
    try:
        ri = int(rub_int_from_api)
    except (TypeError, ValueError):
        return None, None
    if ri < 1:
        return None, None
    cny_main = float(ri)
    if rate_rub_per_cny is None or float(rate_rub_per_cny) <= 0:
        return cny_main, None
    rub_der = round(float(ri) * float(rate_rub_per_cny), 2)
    return cny_main, rub_der


def collected_products_existing_nm_ids(nm_ids: list) -> set[int]:
    """
    查询 wb_collected_products 中已存在的 nm_id（用于列表采集后跳过已入库商品）。
    未配置数据库时返回空集合，表示不做跳过（仍走详情请求）。
    """
    raw: list[int] = []
    for x in nm_ids or []:
        try:
            raw.append(int(x))
        except (TypeError, ValueError):
            continue
    if not raw:
        return set()
    conn = _get_conn()
    if not conn:
        return set()
    seen_q: set[int] = set()
    try:
        init_table(conn)
        chunk = 400
        with conn.cursor() as cur:
            for i in range(0, len(raw), chunk):
                part = raw[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"SELECT `nm_id` FROM `{TABLE_NAME}` WHERE `nm_id` IN ({ph})",
                    part,
                )
                rows = cur.fetchall() or []
                for row in rows:
                    try:
                        v = row.get("nm_id") if isinstance(row, dict) else row[0]
                        seen_q.add(int(v))
                    except (TypeError, ValueError, KeyError, IndexError):
                        continue
        return seen_q
    except Exception as e:
        print(f"[WB DB] collected_products_existing_nm_ids: {e}", flush=True)
        return set()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def user_items_existing_nm_ids(user_id: int, nm_ids: list) -> set[int]:
    """查询当前用户的「我的采集箱」(wb_collected_user_items) 中已存在哪些 nm_id。
    与 collected_products_existing_nm_ids 配合，用于「市场已有就跳过」改为
    「市场已有 + 采集箱已有」才完全跳过；只有市场有、采集箱没有时走轻量认领路径。
    user_id 无效或未配置 DB 时返回空集合（保守不跳过，留给上层照常采集）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return set()
    if uid <= 0:
        return set()
    raw: list[int] = []
    for x in nm_ids or []:
        try:
            raw.append(int(x))
        except (TypeError, ValueError):
            continue
    if not raw:
        return set()
    conn = _get_conn()
    if not conn:
        return set()
    seen_q: set[int] = set()
    try:
        init_table(conn)
        chunk = 400
        with conn.cursor() as cur:
            for i in range(0, len(raw), chunk):
                part = raw[i : i + chunk]
                ph = ",".join(["%s"] * len(part))
                cur.execute(
                    f"SELECT `nm_id` FROM `{USER_ITEM_TABLE}` "
                    f"WHERE `user_id`=%s AND `nm_id` IN ({ph})",
                    [uid] + part,
                )
                rows = cur.fetchall() or []
                for row in rows:
                    try:
                        v = row.get("nm_id") if isinstance(row, dict) else row[0]
                        seen_q.add(int(v))
                    except (TypeError, ValueError, KeyError, IndexError):
                        continue
        return seen_q
    except Exception as e:
        print(f"[WB DB] user_items_existing_nm_ids: {e}", flush=True)
        return set()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _user_item_tuple_dims_all_set(row) -> bool:
    """用户工作表一行上包装长宽厚重是否均已 >0。"""
    if not row:
        return False
    try:
        a, b, c, d = row[0], row[1], row[2], row[3]
    except (TypeError, ValueError, IndexError):
        return False
    return _subject_package_dims_row_ok(a, b, c, d)


def _apply_collect_subject_package_dims_if_needed(
    conn,
    cur,
    user_id: int,
    nm_id: int,
    subject_id_raw,
    title: str,
) -> None:
    """
    采集入库：用户工作表已 upsert 后调用（同一连接、commit 前）。
    已填齐包装四字段则不覆盖；否则按 subject_id 读全站类目表，有则写入；
    无则 DeepSeek 单条估算、写类目表并写入本条（失败仅打日志，不阻断入库）。
    """
    try:
        uid = int(user_id)
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return
    if uid < 1 or nmid < 1:
        return
    try:
        sid = int(subject_id_raw)
    except (TypeError, ValueError):
        return
    if sid < 1:
        return
    raw_off = (os.environ.get("WB_COLLECT_PACKAGE_DIMS") or "").strip().lower()
    if raw_off in ("0", "false", "no", "off"):
        return
    try:
        cur.execute(
            f"SELECT `dim_length`, `dim_width`, `dim_height`, `weight` FROM `{USER_ITEM_TABLE}` "
            f"WHERE `user_id`=%s AND `nm_id`=%s LIMIT 1",
            (uid, nmid),
        )
        existing = cur.fetchone()
        if _user_item_tuple_dims_all_set(existing):
            return
        cur.execute(
            f"SELECT `dim_length`, `dim_width`, `dim_height`, `weight` FROM `{SUBJECT_PACKAGE_DIMS_TABLE}` "
            f"WHERE `subject_id`=%s LIMIT 1",
            (sid,),
        )
        hit = cur.fetchone()
        dims_to_apply = None
        if hit and _subject_package_dims_row_ok(hit[0], hit[1], hit[2], hit[3]):
            dims_to_apply = {
                "dim_length": float(hit[0]),
                "dim_width": float(hit[1]),
                "dim_height": float(hit[2]),
                "weight": float(hit[3]),
            }
        else:
            import wb_deepseek_package_dims as _epd

            try:
                tmo = float(os.environ.get("WB_COLLECT_PACKAGE_DIMS_TIMEOUT", "55"))
            except ValueError:
                tmo = 55.0
            tmo = min(max(tmo, 10.0), 120.0)
            d, err = _epd.estimate_package_dims_from_title(title or "", timeout=tmo)
            if not d:
                if err:
                    print(
                        f"[WB DB] 采集估包装跳过 nm_id={nmid} subject_id={sid}: {err}",
                        flush=True,
                    )
                return
            ok_u, uerr = upsert_subject_package_dims(
                sid,
                d,
                sample_title=(title or "").strip()[:500] or None,
                source="deepseek",
            )
            if not ok_u:
                print(
                    f"[WB DB] 采集估包装类目缓存写入失败 subject_id={sid}: {uerr}",
                    flush=True,
                )
            dims_to_apply = {
                "dim_length": float(d["dim_length"]),
                "dim_width": float(d["dim_width"]),
                "dim_height": float(d["dim_height"]),
                "weight": float(d["weight"]),
            }
        if not dims_to_apply:
            return
        cur.execute(
            f"UPDATE `{USER_ITEM_TABLE}` SET `dim_length`=%s, `dim_width`=%s, `dim_height`=%s, `weight`=%s, "
            f"`updated_at`=CURRENT_TIMESTAMP WHERE `user_id`=%s AND `nm_id`=%s",
            (
                dims_to_apply["dim_length"],
                dims_to_apply["dim_width"],
                dims_to_apply["dim_height"],
                dims_to_apply["weight"],
                uid,
                nmid,
            ),
        )
    except Exception as e:
        print(f"[WB DB] 采集估包装异常 nm_id={nm_id}: {e}", flush=True)


def save_product(
    nm_id,
    product_dict,
    all_images,
    sizes_list,
    raw_json_str,
    root_id=None,
    card_dict=None,
    *,
    skip_collect_seller_snapshot: bool = False,
    auth_user_id: int | None = None,
    source_platform: str = "wb",
    collect_entry_type: str | None = None,
    collect_entry_value: str | None = None,
):
    """
    保存或更新一条采集商品。product_dict 为与 v4 products[0] 同形的数据（可由 basket card.json 映射得到）。
    card_dict 可选：card.json 全量（与主图解析同源），用于 description、尺码表、selling 等落库。
    skip_collect_seller_snapshot=True 时不请求 seller-info（批量脚本可关）。
    root_id 可选，同款多 SKU 时传相同 root_id 便于归为一个商品。

    返回值：True 已写入；False 失败；若返回字符串 skip_no_price 表示无有效价格，已忽略入库。
    """
    conn = _get_conn()
    if not conn:
        return False
    try:
        init_table(conn)
        p = product_dict
        nm_id = int(nm_id)
        root_id = root_id if root_id is not None else p.get("root")
        title = (p.get("name") or "")[:500]
        main_image = (all_images[0] if all_images else "")[:600]
        images_json = json.dumps(all_images, ensure_ascii=False) if all_images else None
        price_info = (p.get("sizes") or [{}])[0].get("price") or p.get("price") or {}
        price_basic = price_info.get("basic")
        price_product = price_info.get("product")
        subject_id = p.get("subjectId")
        subject_parent_id = p.get("subjectParentId")
        entity = (p.get("entity") or "")[:200]
        brand = (p.get("brand") or "")[:200]
        brand_id = _normalize_mysql_bigint_brand_id(p.get("brandId"))
        volume = p.get("volume")
        weight = p.get("weight")
        sizes_json = json.dumps(sizes_list, ensure_ascii=False) if sizes_list else None
        raw_json_str = raw_json_str[: 16 * 1024 * 1024] if raw_json_str else None  # 16MB 上限

        if not _product_dict_has_collect_price(p):
            print(
                f"[WB DB] 跳过入库 nm_id={nm_id}：无有效价格（sizes 或顶层 price 须含 basic/product 戈比）",
                flush=True,
            )
            try:
                conn.close()
            except Exception:
                pass
            return "skip_no_price"

        card = card_dict if isinstance(card_dict, dict) else None
        if isinstance(card, dict):
            _ex = extract_weight_volume_from_wildberries_card_json(card)
            if weight is None and _ex.get("weight_kg") is not None:
                weight = float(_ex["weight_kg"])
            if volume is None and _ex.get("volume_cm3") is not None:
                volume = int(_ex["volume_cm3"])
        description = _description_merged_v4_card(p, card)
        compositions_json = _compositions_merged_json_str(p, card)
        catalog_attrs_json = _catalog_attrs_json_str(p)
        v4_supplement = _v4_product_supplement_json_str(p)
        charcs_schema_json, charcs_err = _fetch_charcs_schema_json(subject_id)
        if charcs_err:
            print(f"[WB DB] charcs(subjectId={subject_id}): {charcs_err}", flush=True)

        card_f = _card_snapshot_db_fields(card)
        imt_id_val = card_f["imt_id"]
        if imt_id_val is None and root_id is not None:
            try:
                imt_id_val = int(root_id)
            except (TypeError, ValueError):
                imt_id_val = None
        cs_trade = None
        cs_jur = None
        cs_fact = None
        cs_country = None
        if not skip_collect_seller_snapshot:
            _snap_json, sdata = _get_collect_seller_snapshot()
            ex = _extract_collect_seller_row_fields(sdata)
            cs_trade = ex.get("collect_shop_trade_mark")
            cs_jur = ex.get("collect_seller_juridical_address")
            cs_fact = ex.get("collect_seller_fact_address")
            cs_country = ex.get("collect_seller_country_hint")

        _uid_arg = int(auth_user_id) if auth_user_id is not None else None
        source_platform = (str(source_platform or "wb").strip() or "wb")[:32]
        collect_entry_type = (str(collect_entry_type).strip()[:64] if collect_entry_type is not None else None)
        collect_entry_value = (str(collect_entry_value).strip()[:1000] if collect_entry_value is not None else None)
        sql = f"""
        INSERT INTO `{TABLE_NAME}` (
          nm_id, root_id, title, main_image, images_json, price_basic, price_product,
          subject_id, subject_parent_id, entity, brand, brand_id, volume, weight,
          sizes_json, raw_json, description, compositions_json, charcs_schema_json, catalog_attrs_json,
          auth_user_id,
          card_json, vendor_code, imt_id, product_slug, card_subj_name, card_subj_root_name,
          card_sizes_table_json, card_selling_json, card_media_json, card_certificate_json,
          card_colors_meta_json, card_data_json, card_flags_json, v4_product_supplement_json,
          collect_shop_trade_mark, collect_seller_juridical_address,
          collect_seller_fact_address, collect_seller_country_hint,
          source_platform, collect_entry_type, collect_entry_value
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        ON DUPLICATE KEY UPDATE
          root_id = VALUES(root_id),
          title = VALUES(title),
          main_image = VALUES(main_image),
          images_json = VALUES(images_json),
          price_basic = VALUES(price_basic),
          price_product = VALUES(price_product),
          subject_id = VALUES(subject_id),
          subject_parent_id = VALUES(subject_parent_id),
          entity = VALUES(entity),
          brand = VALUES(brand),
          brand_id = VALUES(brand_id),
          volume = COALESCE(VALUES(volume), volume),
          weight = COALESCE(VALUES(weight), weight),
          sizes_json = VALUES(sizes_json),
          raw_json = VALUES(raw_json),
          description = VALUES(description),
          compositions_json = VALUES(compositions_json),
          charcs_schema_json = VALUES(charcs_schema_json),
          catalog_attrs_json = VALUES(catalog_attrs_json),
          auth_user_id = COALESCE(VALUES(auth_user_id), auth_user_id),
          card_json = IFNULL(VALUES(card_json), card_json),
          vendor_code = IFNULL(VALUES(vendor_code), vendor_code),
          imt_id = IFNULL(VALUES(imt_id), imt_id),
          product_slug = IFNULL(VALUES(product_slug), product_slug),
          card_subj_name = IFNULL(VALUES(card_subj_name), card_subj_name),
          card_subj_root_name = IFNULL(VALUES(card_subj_root_name), card_subj_root_name),
          card_sizes_table_json = IFNULL(VALUES(card_sizes_table_json), card_sizes_table_json),
          card_selling_json = IFNULL(VALUES(card_selling_json), card_selling_json),
          card_media_json = IFNULL(VALUES(card_media_json), card_media_json),
          card_certificate_json = IFNULL(VALUES(card_certificate_json), card_certificate_json),
          card_colors_meta_json = IFNULL(VALUES(card_colors_meta_json), card_colors_meta_json),
          card_data_json = IFNULL(VALUES(card_data_json), card_data_json),
          card_flags_json = IFNULL(VALUES(card_flags_json), card_flags_json),
          v4_product_supplement_json = IFNULL(VALUES(v4_product_supplement_json), v4_product_supplement_json),
          collect_shop_trade_mark = IFNULL(VALUES(collect_shop_trade_mark), collect_shop_trade_mark),
          collect_seller_juridical_address = IFNULL(VALUES(collect_seller_juridical_address), collect_seller_juridical_address),
          collect_seller_fact_address = IFNULL(VALUES(collect_seller_fact_address), collect_seller_fact_address),
          collect_seller_country_hint = IFNULL(VALUES(collect_seller_country_hint), collect_seller_country_hint),
          source_platform = IFNULL(VALUES(source_platform), source_platform),
          collect_entry_type = IFNULL(VALUES(collect_entry_type), collect_entry_type),
          collect_entry_value = IFNULL(VALUES(collect_entry_value), collect_entry_value),
          updated_at = CURRENT_TIMESTAMP
        """
        vals = (
            nm_id,
            root_id,
            title,
            main_image,
            images_json,
            price_basic,
            price_product,
            subject_id,
            subject_parent_id,
            entity,
            brand,
            brand_id,
            volume,
            weight,
            sizes_json,
            raw_json_str,
            description,
            compositions_json,
            charcs_schema_json,
            catalog_attrs_json,
            _uid_arg,
            card_f["card_json"],
            card_f["vendor_code"],
            imt_id_val,
            card_f["product_slug"],
            card_f["card_subj_name"],
            card_f["card_subj_root_name"],
            card_f["card_sizes_table_json"],
            card_f["card_selling_json"],
            card_f["card_media_json"],
            card_f["card_certificate_json"],
            card_f["card_colors_meta_json"],
            card_f["card_data_json"],
            card_f["card_flags_json"],
            v4_supplement,
            cs_trade,
            cs_jur,
            cs_fact,
            cs_country,
            source_platform,
            collect_entry_type,
            collect_entry_value,
        )
        with conn.cursor() as cur:
            cur.execute(sql, vals)
            try:
                _sync_collected_product_wh_for_nm_cursor(
                    cur, nm_id, sizes_list, raw_json_str
                )
            except Exception as _e_cpwh:
                print(
                    f"[WB DB] cpwh 同步失败 nm_id={nm_id}（已忽略，可回填修复）: {_e_cpwh}",
                    flush=True,
                )
            if _uid_arg is not None:
                cur.execute(
                    f"""
                    INSERT INTO `{USER_ITEM_TABLE}` (
                      `user_id`,`nm_id`,`root_id`,`imt_id`,`title`,`description`,`sizes_json`,`images_json`,`main_image`,
                      `price_basic`,`price_product`,`subject_id`,`subject_parent_id`,`entity`,`brand`,`brand_id`,
                      `collect_shop_trade_mark`,`volume`,`weight`,`catalog_attrs_json`,`charcs_schema_json`,`raw_json`
                    ) VALUES (
                      %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                    )
                    ON DUPLICATE KEY UPDATE
                      `root_id` = VALUES(`root_id`),
                      `imt_id` = COALESCE(VALUES(`imt_id`), `imt_id`),
                      `title` = VALUES(`title`),
                      `description` = COALESCE(VALUES(`description`), `description`),
                      `sizes_json` = VALUES(`sizes_json`),
                      `images_json` = VALUES(`images_json`),
                      `main_image` = VALUES(`main_image`),
                      `price_basic` = VALUES(`price_basic`),
                      `price_product` = VALUES(`price_product`),
                      `subject_id` = VALUES(`subject_id`),
                      `subject_parent_id` = VALUES(`subject_parent_id`),
                      `entity` = VALUES(`entity`),
                      `brand` = VALUES(`brand`),
                      `brand_id` = VALUES(`brand_id`),
                      `collect_shop_trade_mark` = VALUES(`collect_shop_trade_mark`),
                      `volume` = COALESCE(VALUES(`volume`), `volume`),
                      `weight` = COALESCE(VALUES(`weight`), `weight`),
                      `catalog_attrs_json` = COALESCE(VALUES(`catalog_attrs_json`), `catalog_attrs_json`),
                      `charcs_schema_json` = COALESCE(VALUES(`charcs_schema_json`), `charcs_schema_json`),
                      `raw_json` = COALESCE(VALUES(`raw_json`), `raw_json`),
                      `updated_at` = CURRENT_TIMESTAMP
                    """,
                    (
                        _uid_arg,
                        nm_id,
                        root_id,
                        imt_id_val,
                        title,
                        description,
                        sizes_json,
                        images_json,
                        main_image,
                        price_basic,
                        price_product,
                        subject_id,
                        subject_parent_id,
                        entity,
                        brand,
                        brand_id,
                        None,
                        volume,
                        weight,
                        catalog_attrs_json,
                        charcs_schema_json,
                        raw_json_str,
                    ),
                )
                _apply_collect_subject_package_dims_if_needed(
                    conn, cur, int(_uid_arg), nm_id, subject_id, title
                )
        conn.commit()
        _has_desc = bool(description and str(description).strip())
        _has_charcs = bool(charcs_schema_json)
        _has_card = bool(card_f.get("card_json"))
        print(
            f"[WB DB] 已写入 nm_id={nm_id} | 发布辅助: 描述={'有' if _has_desc else '无'} "
            f"charcs模板={'有' if _has_charcs else '无'} card快照={'有' if _has_card else '无'}",
            flush=True,
        )
        return True
    except Exception as e:
        print(f"[WB DB] 写入失败 nm_id={nm_id}: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_collected_product(nm_id: int, auth_user_id: int | None = None) -> dict | None:
    """
    按 nm_id 读取一条采集记录，返回列名->值的 dict（JSON 字符串列尽量解析为对象）。
    无记录或库未配置时返回 None。
    """
    try:
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return None
    cfg = get_db_config()
    if not cfg:
        print("[WB DB] get_collected_product: 未配置 db", flush=True)
        return None
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        print("[WB DB] get_collected_product: 需要 pymysql", flush=True)
        return None
    conn = None
    try:
        conn = pymysql.connect(**_db_connect_kwargs(cfg, cursorclass=DictCursor))
        init_table(conn)
        with conn.cursor() as cur:
            if auth_user_id is None:
                cur.execute(f"SELECT * FROM `{TABLE_NAME}` WHERE `nm_id` = %s LIMIT 1", (nmid,))
            else:
                cur.execute(
                    f"""
                    SELECT ui.`nm_id` AS `_wb_effective_nm_id`, c.*, ui.`claim_status`, ui.`claimed_seller_sid`, ui.`claimed_at`,
                           ui.`claimed_warehouse_id`, ui.`claimed_warehouse_name`, ui.`pending_stock_amount`,
                           ui.`publish_seller_nm_id`, ui.`title`, ui.`description`, ui.`sizes_json`,
                           ui.`images_json`, ui.`main_image`, ui.`price_basic`, ui.`price_product`,
                           ui.`subject_id`, ui.`subject_parent_id`, ui.`entity`, ui.`brand`, ui.`brand_id`,
                           ui.`volume`, ui.`weight`, ui.`dim_length`, ui.`dim_width`, ui.`dim_height`,
                           ui.`vendor_code`, ui.`catalog_attrs_json`, ui.`product_specs_kv_json`,
                           ui.`charcs_schema_json`, ui.`raw_json`, ui.`product_video_json`, ui.`root_id`,
                           ui.`edited_at`, ui.`published_at`, ui.`published_by_user_id`,
                           ui.`published_shops_json`
                    FROM `{USER_ITEM_TABLE}` ui
                    LEFT JOIN `{TABLE_NAME}` c ON c.`nm_id` = ui.`nm_id`
                    WHERE ui.`user_id`=%s AND ui.`nm_id` = %s
                    LIMIT 1
                    """,
                    (int(auth_user_id), nmid),
                )
            row = cur.fetchone()
        if not row:
            return None
        out = dict(row)
        if auth_user_id is not None:
            eff = out.pop("_wb_effective_nm_id", None)
            if eff is not None:
                try:
                    out["nm_id"] = int(eff)
                except (TypeError, ValueError):
                    pass
            _collapse_user_item_prefixed_columns(out)
        for k in (
            "images_json",
            "sizes_json",
            "compositions_json",
            "charcs_schema_json",
            "catalog_attrs_json",
            "product_specs_kv_json",
            "card_json",
            "card_sizes_table_json",
            "card_selling_json",
            "card_media_json",
            "card_certificate_json",
            "card_colors_meta_json",
            "card_data_json",
            "card_flags_json",
            "v4_product_supplement_json",
            "product_video_json",
        ):
            v = out.get(k)
            if isinstance(v, str) and v.strip():
                try:
                    out[k] = json.loads(v)
                except json.JSONDecodeError:
                    pass
        _apply_card_json_weight_volume_to_row(out)
        return out
    except Exception as e:
        print(f"[WB DB] get_collected_product 失败: {e}", flush=True)
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def list_collected_products(limit: int = 200) -> list[dict]:
    """
    读取采集商品列表（按 updated_at 倒序）。
    返回列名->值的 dict 列表；JSON 字符串列尽量解析为对象。
    """
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        lim = 200
    lim = max(1, min(2000, lim))

    cfg = get_db_config()
    if not cfg:
        print("[WB DB] list_collected_products: 未配置 db", flush=True)
        return []
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        print("[WB DB] list_collected_products: 需要 pymysql", flush=True)
        return []

    conn = None
    try:
        conn = pymysql.connect(**_db_connect_kwargs(cfg, cursorclass=DictCursor))
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM `{TABLE_NAME}` ORDER BY `updated_at` DESC LIMIT %s",
                (lim,),
            )
            rows = cur.fetchall() or []

        out_list: list[dict] = []
        for row in rows:
            out = dict(row)
            for k in (
                "images_json",
                "sizes_json",
                "compositions_json",
                "charcs_schema_json",
                "catalog_attrs_json",
                "product_specs_kv_json",
                "card_json",
                "card_sizes_table_json",
                "card_selling_json",
                "card_media_json",
                "card_certificate_json",
                "card_colors_meta_json",
                "card_data_json",
                "card_flags_json",
                "v4_product_supplement_json",
            ):
                v = out.get(k)
                if isinstance(v, str) and v.strip():
                    try:
                        out[k] = json.loads(v)
                    except json.JSONDecodeError:
                        pass
            _apply_card_json_weight_volume_to_row(out)
            out_list.append(out)
        return out_list
    except Exception as e:
        print(f"[WB DB] list_collected_products 失败: {e}", flush=True)
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _format_price_product_rub(price_product) -> str:
    """售价戈比转卢布展示（与常见 WB 页一致，如 1 612₽）。无则 -。"""
    if price_product is None:
        return "-"
    try:
        rub = int(round(int(price_product) / 100.0))
        s = f"{rub:,}".replace(",", " ")
        return f"{s}₽"
    except (TypeError, ValueError):
        return "-"


def _kopecks_to_rub_int_round_display(price_product) -> int | None:
    """与 _format_price_product_rub 相同取整规则：戈比 → 卢布整数（四舍五入），供列表输入框初值。"""
    if price_product is None:
        return None
    try:
        rub = int(round(int(price_product) / 100.0))
    except (TypeError, ValueError):
        return None
    return rub if rub >= 1 else None


def _extract_first_publish_price_cny(sizes_json_raw) -> float | None:
    """从 sizes_json 里取首条最终价；缺失时按采集价 price.product（戈比）按汇率换算。"""
    if sizes_json_raw is None:
        return None
    data = sizes_json_raw
    if isinstance(data, str):
        s = data.strip()
        if not s:
            return None
        m_fast = _PUBLISH_PRICE_CNY_RE.search(s)
        if m_fast:
            try:
                fv_fast = float(m_fast.group(1))
            except (TypeError, ValueError):
                fv_fast = None
            if fv_fast is not None and fv_fast > 0 and fv_fast < 1_000_000_000:
                return round(fv_fast, 2)
        try:
            data = json.loads(s)
        except json.JSONDecodeError:
            data = None
    if isinstance(data, list):
        for row in data:
            if not isinstance(row, dict):
                continue
            v = row.get("publish_price_cny")
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv > 0 and fv < 1_000_000_000:
                return round(fv, 2)
    try:
        from .config import get_cny_rub_rate
    except ImportError:
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate
    rate = float(get_cny_rub_rate())
    if rate <= 0:
        rate = 11.5
    if isinstance(sizes_json_raw, str):
        s2 = sizes_json_raw.strip()
        if s2:
            m_price = _SIZE_PRICE_PRODUCT_RE.search(s2)
            if m_price:
                try:
                    k_fast = int(m_price.group(1))
                except (TypeError, ValueError):
                    k_fast = 0
                if k_fast > 0:
                    rub_fast = max(1, int(k_fast // 100))
                    cny_fast = float(rub_fast) / float(rate)
                    if cny_fast > 0 and cny_fast < 1_000_000_000:
                        return round(cny_fast, 2)
    if isinstance(data, list):
        for row in data:
            if not isinstance(row, dict):
                continue
            pr = row.get("price")
            if not isinstance(pr, dict):
                continue
            raw_k = pr.get("product")
            if raw_k is None:
                continue
            try:
                k = int(float(raw_k))
            except (TypeError, ValueError):
                continue
            if k <= 0:
                continue
            rub = max(1, int(k // 100))
            cny = float(rub) / float(rate)
            if cny > 0 and cny < 1_000_000_000:
                return round(cny, 2)
    return None


def _format_sql_datetime(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)


def _format_collect_time_mdy_hm(v) -> str:
    """采集时间展示：MM/DD/HH:mm（如 03/27/12:05）。user 工作表行取 created_at。"""
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%m/%d/%H:%M")
    s = str(v).strip()
    if not s:
        return ""
    if len(s) >= 19 and s[4:5] == "-" and s[7:8] == "-":
        try:
            dt = datetime.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
            return dt.strftime("%m/%d/%H:%M")
        except ValueError:
            pass
    return ""


def _collected_owner_visibility_sql(
    auth_user_id: int | None, *, table_alias: str = ""
) -> tuple[str, list]:
    """当前账号可见采集行：仅 user_id（scope=all_accounts 时传 None）。"""
    if auth_user_id is None:
        return "", []
    col = f"`{table_alias}`.`user_id`" if table_alias else "`user_id`"
    return f"{col} = %s", [int(auth_user_id)]


_count_collected_stats_lock = threading.Lock()
_count_collected_stats_cache: dict[tuple, tuple[float, dict[str, int]]] = {}
_COUNT_COLLECTED_STATS_TTL_SEC = 12.0
_COUNT_COLLECTED_STATS_STALE_SEC = 60.0
_PUBLISH_PRICE_CNY_RE = re.compile(r'"publish_price_cny"\s*:\s*([-+]?\d+(?:\.\d+)?)')
_SIZE_PRICE_PRODUCT_RE = re.compile(r'"product"\s*:\s*(\d+)')


def count_collected_by_status(
    auth_user_id: int | None = None,
    *,
    exclude_published_seller_sid: str | None = None,
    subject_leaf_ids: list[int] | None = None,
    published_filter_seller_sid: str | None = None,
) -> dict[str, int]:
    """
    统计各列表视图状态数量（failed = claim_status=3 发布失败）。
    我的采集/已编辑：按 collect_stage（0/1）；已发布/失败等仍按 claim_status；类目 subject_id 可选。
    已发布 / 发布失败在传入 published_filter_seller_sid 时按 claimed_seller_sid 统计。
    exclude_published_seller_sid：接口保留，当前统计逻辑未使用。
    """
    _ = exclude_published_seller_sid
    _zero: dict[str, int] = {
        "draft": 0,
        "edited": 0,
        "unclaimed": 0,
        "collecting": 0,
        "claimed": 0,
        "published": 0,
        "failed": 0,
    }
    del exclude_published_seller_sid  # API 兼容；避免未使用告警
    cfg = get_db_config()
    if not cfg:
        return dict(_zero)
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        return dict(_zero)
    pub_sid = (published_filter_seller_sid or "").strip()[:128] or None
    subj_ui: list[int] = []
    if subject_leaf_ids:
        for x in subject_leaf_ids:
            try:
                xi = int(x)
            except (TypeError, ValueError):
                continue
            if xi > 0:
                subj_ui.append(xi)
        subj_ui = subj_ui[:800]

    cache_key = (
        int(auth_user_id) if auth_user_id is not None else -1,
        tuple(subj_ui),
        pub_sid or "",
    )
    _t_mono = time.monotonic()
    _stale_hit: tuple[float, dict[str, int]] | None = None
    with _count_collected_stats_lock:
        _hit = _count_collected_stats_cache.get(cache_key)
        if _hit is not None and (_t_mono - _hit[0]) < _COUNT_COLLECTED_STATS_TTL_SEC:
            return dict(_hit[1])
        if _hit is not None and (_t_mono - _hit[0]) < _COUNT_COLLECTED_STATS_STALE_SEC:
            _stale_hit = _hit

    conn = None
    try:
        conn = pymysql.connect(**_db_connect_kwargs(cfg, cursorclass=DictCursor))
        init_table(conn)
        vis_sql, vis_args = _collected_owner_visibility_sql(auth_user_id)
        where_parts: list[str] = []
        qargs: list = []
        if vis_sql:
            where_parts.append(vis_sql)
            qargs.extend(vis_args)
        else:
            where_parts.append("1=1")
        if subj_ui:
            ph = ",".join(["%s"] * len(subj_ui))
            where_parts.append(f"`subject_id` IN ({ph})")
            qargs.extend(subj_ui)
        where_sql = " WHERE " + " AND ".join(where_parts)

        if pub_sid:
            p_case = "`claim_status` = 2 AND `claimed_seller_sid` <=> %s"
            f_case = "`claim_status` = 3 AND `claimed_seller_sid` <=> %s"
            tail_args = [pub_sid, pub_sid]
        else:
            p_case = "`claim_status` = 2"
            f_case = "`claim_status` = 3"
            tail_args = []

        sql = (
            f"SELECT "
            f"SUM(CASE WHEN `collect_stage` = 0 AND `claim_status` <> 3 THEN 1 ELSE 0 END) AS d, "
            f"SUM(CASE WHEN `collect_stage` = 1 AND `claim_status` <> 3 THEN 1 ELSE 0 END) AS e, "
            f"SUM(CASE WHEN `claim_status` = 1 THEN 1 ELSE 0 END) AS c, "
            f"SUM(CASE WHEN {p_case} THEN 1 ELSE 0 END) AS p, "
            f"SUM(CASE WHEN {f_case} THEN 1 ELSE 0 END) AS f "
            f"FROM `{USER_ITEM_TABLE}`"
            + where_sql
        )
        # SELECT 中 p_case/f_case 的 %s 在 WHERE 之前，参数须 tail_args（pub_sid×2）再接 qargs
        with conn.cursor() as cur:
            cur.execute(sql, tuple(tail_args + qargs))
            r = cur.fetchone() or {}
        draft_n = int(r.get("d") or 0)
        edited_n = int(r.get("e") or 0)
        claimed_n = int(r.get("c") or 0)
        published_n = int(r.get("p") or 0)
        failed_n = int(r.get("f") or 0)

        out = {
            "draft": draft_n,
            "edited": edited_n,
            "unclaimed": edited_n,
            "collecting": draft_n,
            "claimed": claimed_n,
            "published": published_n,
            "failed": failed_n,
        }
        with _count_collected_stats_lock:
            _count_collected_stats_cache[cache_key] = (time.monotonic(), dict(out))
        return out
    except Exception as e:
        print(f"[WB DB] count_collected_by_status 失败: {e}", flush=True)
        if _stale_hit is not None:
            return dict(_stale_hit[1])
        return dict(_zero)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def batch_import_master_to_user_items(
    nm_ids: list,
    auth_user_id: int | None = None,
) -> tuple[bool, str, dict]:
    """
    选品市场「批量认领」：从总表 wb_collected_products 复制到当前用户工作表。
    已存在 (user_id, nm_id) 的跳过，避免重复归集。
    返回 ok, msg, {imported, skipped_exists, skipped_not_found, invalid}
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = list(dict.fromkeys(ids))
    out = {"imported": 0, "skipped_exists": 0, "skipped_not_found": 0, "invalid": 0}
    if not ids:
        return False, "请选择 nm_id", out
    if auth_user_id is None:
        return False, "缺少 auth_user_id", out
    uid = int(auth_user_id)
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", out
    try:
        import pymysql
        from pymysql.cursors import DictCursor

        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT `nm_id` FROM `{TABLE_NAME}` WHERE `nm_id` IN ({ph})",
                tuple(ids),
            )
            in_master = {int(r["nm_id"]) for r in (cur.fetchall() or []) if r.get("nm_id") is not None}
            cur.execute(
                f"SELECT `nm_id` FROM `{USER_ITEM_TABLE}` WHERE `user_id`=%s AND `nm_id` IN ({ph})",
                tuple([uid] + ids),
            )
            have = {int(r["nm_id"]) for r in (cur.fetchall() or []) if r.get("nm_id") is not None}
        out["skipped_not_found"] = len([i for i in ids if i not in in_master])
        out["skipped_exists"] = len([i for i in ids if i in in_master and i in have])
        todo = [i for i in ids if i in in_master and i not in have]
        if not todo:
            return True, "ok", out
        ph2 = ",".join(["%s"] * len(todo))
        sql = (
            f"INSERT INTO `{USER_ITEM_TABLE}` ("
            f"`user_id`,`nm_id`,`root_id`,`imt_id`,`title`,`description`,`sizes_json`,`images_json`,`main_image`,"
            f"`price_basic`,`price_product`,`subject_id`,`subject_parent_id`,`entity`,`brand`,`brand_id`,"
            f"`collect_shop_trade_mark`,`volume`,`weight`,`catalog_attrs_json`,`charcs_schema_json`,`raw_json`,"
            f"`product_specs_kv_json`,`vendor_code`,`dim_length`,`dim_width`,`dim_height`,`product_video_json`,`collect_stage`"
            f") SELECT "
            f"%s, c.`nm_id`, c.`root_id`, c.`imt_id`, c.`title`, c.`description`, c.`sizes_json`, c.`images_json`, c.`main_image`,"
            f"c.`price_basic`, c.`price_product`, c.`subject_id`, c.`subject_parent_id`, c.`entity`, c.`brand`, c.`brand_id`,"
            f"c.`collect_shop_trade_mark`, c.`volume`, c.`weight`, c.`catalog_attrs_json`, c.`charcs_schema_json`, c.`raw_json`,"
            f"c.`product_specs_kv_json`, c.`vendor_code`, c.`dim_length`, c.`dim_width`, c.`dim_height`, c.`product_video_json`, 0"
            f" FROM `{TABLE_NAME}` c WHERE c.`nm_id` IN ({ph2})"
        )
        with conn.cursor() as cur:
            cur.execute(sql, tuple([uid] + todo))
            out["imported"] = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", out
    except Exception as e:
        print(f"[WB DB] batch_import_master_to_user_items 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def clone_shop_products_to_collect_draft(
    user_id: int,
    source_seller_sid: str,
    nm_ids: list,
) -> tuple[bool, str, dict]:
    """
    商品管理「复制到发布列队」：把店铺商品快照（wb_shop_products）复制一份到总表 wb_collected_products
    + 当前用户草稿（wb_collected_user_items.collect_stage=0），
    供用户在「采集发布」页面批量编辑并加入列队，最终发布到其它店铺。

    语义：
    - (user_id, nm_id) 已在 user_items 的跳过（避免破坏用户在进中的编辑）
    - wb_collected_products 用 ON DUPLICATE KEY 合并，不覆盖已有关键字段
    - 完成时 user_items.collect_stage=0（草稿），claim_status=0（未认领），
      不绑定任何目标店铺——发布店铺在加入列队时单独选择

    返回 ok, msg, {cloned, skipped_exists, missing_in_shop, invalid}
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = list(dict.fromkeys(ids))
    out = {"cloned": 0, "skipped_exists": 0, "missing_in_shop": 0, "invalid": 0}
    if not ids:
        return False, "请选择 nm_id", out
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, "user_id 无效", out
    sid = (source_seller_sid or "").strip()[:128]
    if not sid:
        return False, "source_seller_sid 不能为空", out

    conn = _get_conn()
    if not conn:
        return False, "数据库未配置或连接失败", out
    try:
        import pymysql  # noqa: F401
        from pymysql.cursors import DictCursor

        init_table(conn)
        ph = ",".join(["%s"] * len(ids))

        # 1) 从 wb_shop_products 读出源店铺商品快照
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `imt_id`, `subject_id`, `subject_name`, `brand`, `title`,
                       `main_image`, `images_json`, `raw_json`, `vendor_code`
                FROM `{SHOP_PRODUCT_TABLE}`
                WHERE `user_id`=%s AND `seller_sid`=%s AND `nm_id` IN ({ph})
                """,
                tuple([uid, sid] + ids),
            )
            shop_rows = cur.fetchall() or []

        found_nm = {int(r["nm_id"]) for r in shop_rows if r.get("nm_id") is not None}
        out["missing_in_shop"] = len([i for i in ids if i not in found_nm])
        if not shop_rows:
            return False, "所选商品在源店铺快照中均不存在，请先同步商品", out

        # 2) 现有 user_items 不重复
        with conn.cursor(DictCursor) as cur:
            found_list = list(found_nm)
            ph2 = ",".join(["%s"] * len(found_list))
            cur.execute(
                f"SELECT `nm_id` FROM `{USER_ITEM_TABLE}` WHERE `user_id`=%s AND `nm_id` IN ({ph2})",
                tuple([uid] + found_list),
            )
            have_user = {int(r["nm_id"]) for r in (cur.fetchall() or []) if r.get("nm_id") is not None}
        out["skipped_exists"] = len(have_user)
        to_clone = [r for r in shop_rows if int(r["nm_id"]) not in have_user]
        if not to_clone:
            return True, "所选商品均已在你的采集草稿中（未重复导入）", out

        # 3) 从 raw_json 提取 sizes/price 等发布需要的字段
        def _extract(row) -> dict:
            raw = row.get("raw_json") or ""
            card = {}
            if isinstance(raw, (bytes, bytearray)):
                try:
                    raw = raw.decode("utf-8", errors="ignore")
                except Exception:
                    raw = ""
            if isinstance(raw, str) and raw.strip():
                try:
                    card = json.loads(raw)
                except Exception:
                    card = {}
            if not isinstance(card, dict):
                card = {}
            # WB cards/list: card.sizes=[{chrtID, techSize, wbSize, price{...}, skus[...], stocks[...]}]
            sizes_out: list = []
            try:
                for s in card.get("sizes") or []:
                    if not isinstance(s, dict):
                        continue
                    sizes_out.append(
                        {
                            "chrtID": s.get("chrtID"),
                            "techSize": s.get("techSize"),
                            "wbSize": s.get("wbSize"),
                            "skus": s.get("skus") or [],
                            "price": s.get("price") or {},
                        }
                    )
            except Exception:
                sizes_out = []
            price_basic = None
            price_product = None
            try:
                first_size = sizes_out[0] if sizes_out else {}
                pinfo = first_size.get("price") or {}
                price_basic = pinfo.get("basic")
                price_product = pinfo.get("product")
            except Exception:
                pass
            # card.photos=[{c246x328, big, ...}]
            images: list = []
            try:
                for ph_item in card.get("photos") or []:
                    if isinstance(ph_item, dict):
                        u = ph_item.get("big") or ph_item.get("c516x688") or ph_item.get("c246x328")
                        if u:
                            images.append(str(u))
                    elif isinstance(ph_item, str):
                        images.append(ph_item)
            except Exception:
                pass
            return {
                "sizes_json": json.dumps(sizes_out, ensure_ascii=False) if sizes_out else None,
                "images_json": json.dumps(images, ensure_ascii=False) if images else row.get("images_json"),
                "price_basic": price_basic,
                "price_product": price_product,
                "card_json": raw[: 6 * 1024 * 1024] if isinstance(raw, str) else None,
            }

        # 4) upsert 到总表 + 插入 user_items 草稿；整体一个事务
        with conn.cursor() as cur:
            for r in to_clone:
                try:
                    nm = int(r["nm_id"])
                except (TypeError, ValueError):
                    out["invalid"] += 1
                    continue
                ex = _extract(r)
                title = (r.get("title") or "")[:500]
                main_image = (r.get("main_image") or "")[:600]
                raw_str = r.get("raw_json")
                if isinstance(raw_str, (bytes, bytearray)):
                    try:
                        raw_str = raw_str.decode("utf-8", errors="ignore")
                    except Exception:
                        raw_str = None
                if isinstance(raw_str, str):
                    raw_str = raw_str[: 16 * 1024 * 1024]
                cur.execute(
                    f"""
                    INSERT INTO `{TABLE_NAME}`
                      (nm_id, imt_id, title, main_image, images_json, sizes_json, raw_json,
                       price_basic, price_product, subject_id, brand, card_json,
                       vendor_code, card_subj_name, source_platform, collect_entry_type)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      title = IFNULL(VALUES(title), title),
                      main_image = IFNULL(VALUES(main_image), main_image),
                      images_json = IFNULL(VALUES(images_json), images_json),
                      sizes_json = IFNULL(VALUES(sizes_json), sizes_json),
                      raw_json = IFNULL(VALUES(raw_json), raw_json),
                      price_basic = COALESCE(VALUES(price_basic), price_basic),
                      price_product = COALESCE(VALUES(price_product), price_product),
                      subject_id = COALESCE(VALUES(subject_id), subject_id),
                      brand = IFNULL(VALUES(brand), brand),
                      card_json = IFNULL(VALUES(card_json), card_json),
                      vendor_code = IFNULL(VALUES(vendor_code), vendor_code),
                      card_subj_name = IFNULL(VALUES(card_subj_name), card_subj_name),
                      updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        nm,
                        r.get("imt_id"),
                        title or None,
                        main_image or None,
                        ex["images_json"],
                        ex["sizes_json"],
                        raw_str,
                        ex["price_basic"],
                        ex["price_product"],
                        r.get("subject_id"),
                        (r.get("brand") or None),
                        ex["card_json"],
                        (r.get("vendor_code") or None),
                        (r.get("subject_name") or None),
                        "wb",
                        "cross_shop_clone",
                    ),
                )

            # 再从刚写入/已有的总表批量塞 user_items（collect_stage=0 草稿）
            todo_ids = [int(r["nm_id"]) for r in to_clone]
            ph3 = ",".join(["%s"] * len(todo_ids))
            cur.execute(
                f"INSERT INTO `{USER_ITEM_TABLE}` ("
                f"`user_id`,`nm_id`,`root_id`,`imt_id`,`title`,`description`,`sizes_json`,`images_json`,`main_image`,"
                f"`price_basic`,`price_product`,`subject_id`,`subject_parent_id`,`entity`,`brand`,`brand_id`,"
                f"`collect_shop_trade_mark`,`volume`,`weight`,`catalog_attrs_json`,`charcs_schema_json`,`raw_json`,"
                f"`product_specs_kv_json`,`vendor_code`,`dim_length`,`dim_width`,`dim_height`,`product_video_json`,`collect_stage`"
                f") SELECT "
                f"%s, c.`nm_id`, c.`root_id`, c.`imt_id`, c.`title`, c.`description`, c.`sizes_json`, c.`images_json`, c.`main_image`,"
                f"c.`price_basic`, c.`price_product`, c.`subject_id`, c.`subject_parent_id`, c.`entity`, c.`brand`, c.`brand_id`,"
                f"c.`collect_shop_trade_mark`, c.`volume`, c.`weight`, c.`catalog_attrs_json`, c.`charcs_schema_json`, c.`raw_json`,"
                f"c.`product_specs_kv_json`, c.`vendor_code`, c.`dim_length`, c.`dim_width`, c.`dim_height`, c.`product_video_json`, 0"
                f" FROM `{TABLE_NAME}` c WHERE c.`nm_id` IN ({ph3})",
                tuple([uid] + todo_ids),
            )
            out["cloned"] = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", out
    except Exception as e:
        print(f"[WB DB] clone_shop_products_to_collect_draft 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def claim_collected_products(
    nm_ids: list,
    claimed_seller_sid: str,
    *,
    warehouse_id: int | None = None,
    warehouse_name: str | None = None,
    auth_user_id: int | None = None,
) -> tuple[bool, str, int]:
    """将当前用户未绑定店铺的商品批量标记为已绑定并写入 seller sid。"""
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择要关联店铺的商品", 0
    sid = (claimed_seller_sid or "").strip()[:128]
    if not sid:
        return False, "请选择店铺", 0
    wid: int | None = None
    if warehouse_id is not None:
        try:
            wid = int(warehouse_id)
        except (TypeError, ValueError):
            return False, "warehouse_id 无效", 0
    wname = (warehouse_name or "").strip()[:512] if warehouse_name else ""
    if wid is None:
        wname = ""
    wname_arg = wname if wname else None
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        set_tail = (
            "`claimed_at`=CURRENT_TIMESTAMP, `claimed_warehouse_id`=%s, `claimed_warehouse_name`=%s, "
            "`publish_fail_reason`=NULL, `publish_failed_at`=NULL"
        )
        sql = (
            f"UPDATE `{USER_ITEM_TABLE}` SET `claim_status`=%s, `claimed_seller_sid`=%s, "
            f"{set_tail} "
            f"WHERE `user_id`=%s AND `nm_id` IN ({ph}) "
            f"AND (`claim_status` IN (0, 3))"
        )
        args: list = [1, sid, wid, wname_arg, int(auth_user_id)]
        args.extend(ids)
        with conn.cursor() as cur:
            cur.execute(sql, tuple(args))
            n = cur.rowcount
        conn.commit()
        return True, "ok", int(n)
    except Exception as e:
        print(f"[WB DB] claim_collected_products 失败: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_nm_claim_rows(nm_ids: list, auth_user_id: int | None = None) -> list[dict]:
    """批量读取 nm 的店铺绑定状态（用于发布前校验）。"""
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if not ids:
        return []
    if auth_user_id is None:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        import pymysql
        from pymysql.cursors import DictCursor

        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT `nm_id`, `claim_status`, `claimed_seller_sid`, "
                f"`claimed_warehouse_id`, `claimed_warehouse_name`, `edited_at`, `published_shops_json` "
                f"FROM `{USER_ITEM_TABLE}` "
                f"WHERE `user_id`=%s AND `nm_id` IN ({ph})",
                tuple([int(auth_user_id)] + ids),
            )
            raw = cur.fetchall() or []
        out: list[dict] = []
        for row in raw:
            wh_id = row.get("claimed_warehouse_id")
            try:
                wh_id_i = int(wh_id) if wh_id is not None else None
            except (TypeError, ValueError):
                wh_id_i = None
            out.append(
                {
                    "nm_id": int(row.get("nm_id") or 0),
                    "claim_status": int(row.get("claim_status") or 0),
                    "claimed_seller_sid": (str(row.get("claimed_seller_sid") or "").strip() or None),
                    "claimed_warehouse_id": wh_id_i,
                    "claimed_warehouse_name": (str(row.get("claimed_warehouse_name") or "").strip() or None),
                    "edited_at": row.get("edited_at"),
                    "published_shops_json": row.get("published_shops_json"),
                }
            )
        return out
    except Exception as e:
        print(f"[WB DB] get_nm_claim_rows 失败: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def rollback_claimed_items_to_edited(
    nm_ids: list,
    *,
    auth_user_id: int | None = None,
) -> tuple[bool, str, int]:
    """
    发布失败时，将 claim_status=1 的记录回退为可编辑状态（claim_status=0）。
    仅回退当前用户且命中的 nm_id；不会改动 claim_status=2（已发布）记录。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择要回退的商品", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{USER_ITEM_TABLE}` SET
                  `claim_status`=0,
                  `claimed_seller_sid`=NULL,
                  `claimed_at`=NULL,
                  `updated_at`=CURRENT_TIMESTAMP
                WHERE `user_id`=%s
                  AND `nm_id` IN ({ph})
                  AND `claim_status`=1
                """,
                tuple([int(auth_user_id)] + ids),
            )
            n = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", n
    except Exception as e:
        print(f"[WB DB] rollback_claimed_items_to_edited 失败: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def mark_collected_publish_failed(
    records: list[tuple[int, str]],
    *,
    auth_user_id: int | None = None,
) -> tuple[bool, str, int]:
    """
    发布失败或超时：将 claim_status=1（或已为 3 需更新原因）的采集行标为 3，并写入原因/时间。
    不修改 claim_status=2（已发布）。
    """
    clean: list[tuple[int, str]] = []
    for t in records or []:
        if not t or len(t) < 2:
            continue
        try:
            nmid = int(t[0])
        except (TypeError, ValueError):
            continue
        if nmid <= 0:
            continue
        msg = str(t[1] or "").strip()[:1000] or "发布失败"
        clean.append((nmid, msg))
    by_nm: dict[int, str] = {}
    for nmid, msg in clean:
        if nmid not in by_nm:
            by_nm[nmid] = msg
    clean = [(n, by_nm[n]) for n in sorted(by_nm.keys())]
    if not clean:
        return False, "无可标记记录", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        init_table(conn)
        n_ok = 0
        with conn.cursor() as cur:
            for nmid, reason in clean:
                cur.execute(
                    f"""
                    UPDATE `{USER_ITEM_TABLE}` SET
                      `claim_status`=3,
                      `publish_fail_reason`=%s,
                      `publish_failed_at`=CURRENT_TIMESTAMP,
                      `updated_at`=CURRENT_TIMESTAMP
                    WHERE `user_id`=%s AND `nm_id`=%s
                      AND `claim_status` IN (1, 3)
                    """,
                    (reason, int(auth_user_id), nmid),
                )
                n_ok += int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", n_ok
    except Exception as e:
        print(f"[WB DB] mark_collected_publish_failed 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def clear_user_draft_collected_items(auth_user_id: int | None = None) -> tuple[bool, str, int]:
    """
    一键清除当前用户「我的采集」：与列表 view=draft 一致
    （collect_stage=0 且 claim_status <> 3）。仅删 wb_collected_user_items，不碰总表。
    返回 (ok, message, deleted_row_count)。
    """
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    uid = int(auth_user_id)
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                DELETE FROM `{USER_ITEM_TABLE}`
                WHERE `user_id`=%s AND `collect_stage` = 0 AND `claim_status` <> %s
                """,
                (uid, 3),
            )
            n = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", n
    except Exception as e:
        print(f"[WB DB] clear_user_draft_collected_items 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def delete_collected_claimed_products(
    nm_ids: list,
    allowed_claimed_seller_sids: set[str],
    auth_user_id: int | None = None,
) -> tuple[bool, str, int, list[int]]:
    """
    删除当前用户采集工作表记录（仅 USER_ITEM_TABLE，不触碰总表）。
    allowed_claimed_seller_sids 参数为历史兼容，当前不再用于过滤。

    返回 (ok, message, deleted_count, missing_nm_ids)。
    missing_nm_ids：请求删除但在该用户采集表中不存在的 nm_id（发布失败 Tab 可能仍展示：合并了
    sessionStorage 会话记录，或列表与库短暂不一致）。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择要删除的商品", 0, []
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0, []
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0, []
    try:
        init_table(conn)
        ph_nm = ",".join(["%s"] * len(ids))
        uid = int(auth_user_id)
        args_sel: tuple = (uid,) + tuple(ids)
        found: set[int] = set()
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `nm_id` FROM `{USER_ITEM_TABLE}` WHERE `user_id`=%s AND `nm_id` IN ({ph_nm})",
                args_sel,
            )
            for row in cur.fetchall() or []:
                try:
                    v = row[0] if not isinstance(row, dict) else row.get("nm_id")
                    found.add(int(v))
                except (TypeError, ValueError):
                    continue
        missing = [i for i in ids if i not in found]
        if not found:
            conn.commit()
            return True, "ok", 0, missing
        ph_f = ",".join(["%s"] * len(found))
        ordered = sorted(found)
        args_del: tuple = (uid,) + tuple(ordered)
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{USER_ITEM_TABLE}` WHERE `user_id`=%s AND `nm_id` IN ({ph_f})",
                args_del,
            )
            n = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", n, missing
    except Exception as e:
        print(f"[WB DB] delete_collected_claimed_products 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e), 0, ids
    finally:
        try:
            conn.close()
        except Exception:
            pass


def batch_draft_title_affix(
    nm_ids: list,
    auth_user_id: int | None,
    *,
    prefix: str = "",
    suffix: str = "",
) -> tuple[bool, str, int]:
    """
    「我的采集」草稿：对标题做前后缀拼接（仅 collect_stage=0 且 claim_status<>3）。
    前缀、后缀可单独或同时使用；结果 title 最长 500。
    """
    pfx = str(prefix or "").strip()
    sfx = str(suffix or "").strip()
    if not pfx and not sfx:
        return False, "前缀与后缀至少填写一项", 0
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择商品 nm_ids", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    uid = int(auth_user_id)
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `title` FROM `{USER_ITEM_TABLE}`
                WHERE `user_id`=%s AND `nm_id` IN ({ph})
                  AND `collect_stage` = 0 AND `claim_status` <> %s
                """,
                tuple([uid] + ids + [3]),
            )
            rows = cur.fetchall() or []
        updates: list[tuple[int, dict]] = []
        for row in rows:
            if not row:
                continue
            if isinstance(row, dict):
                nmid = row.get("nm_id")
                old_t = row.get("title")
            else:
                nmid, old_t = row[0], row[1]
            try:
                ni = int(nmid)
            except (TypeError, ValueError):
                continue
            base = str(old_t or "").strip()
            new_t = (pfx + base + sfx).strip()
            if len(new_t) > 500:
                new_t = new_t[:500]
            if new_t == base:
                continue
            updates.append((ni, {"title": new_t}))
        if not updates:
            return False, "没有可更新的草稿标题（请确认已勾选「我的采集」且未进入已编辑）", 0
        ok, msg, n_up = batch_update_collected_products_local(updates, auth_user_id=uid)
        if not ok:
            return False, msg, 0
        return True, f"已更新 {n_up} 条标题", n_up
    except Exception as e:
        print(f"[WB DB] batch_draft_title_affix 失败: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _published_shops_list_from_raw(raw) -> list[dict]:
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except Exception:
            return []
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            v = json.loads(s)
            return v if isinstance(v, list) else []
        except json.JSONDecodeError:
            return []
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    return []


def collected_shop_already_published(
    auth_user_id: int, nm_id: int, seller_sid: str
) -> bool:
    """当前用户该 nm 是否已被指定 seller_sid 发布过（先查发布事实表，再读 published_shops_json 兼容旧数据）。"""
    sid = (seller_sid or "").strip()
    if not sid:
        return False
    conn = _get_conn()
    if not conn:
        return False
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM `{USER_ITEM_PUBLISHED_SHOP_TABLE}` "
                f"WHERE `user_id`=%s AND `nm_id`=%s AND `seller_sid`=%s LIMIT 1",
                (int(auth_user_id), int(nm_id), sid),
            )
            if cur.fetchone():
                return True
            cur.execute(
                f"SELECT `published_shops_json` FROM `{USER_ITEM_TABLE}` "
                f"WHERE `user_id`=%s AND `nm_id`=%s LIMIT 1",
                (int(auth_user_id), int(nm_id)),
            )
            row = cur.fetchone()
        if not row:
            return False
        raw = row[0] if not isinstance(row, dict) else row.get("published_shops_json")
        for it in _published_shops_list_from_raw(raw):
            if str(it.get("seller_sid") or "").strip() == sid:
                return True
        return False
    except Exception as e:
        print(f"[WB DB] collected_shop_already_published: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def collected_shop_already_published_batch(
    auth_user_id: int, nm_ids: list, seller_sid: str
) -> set[int]:
    """
    批量版本：一次查询判断哪些 nm 已被该 user+seller_sid 发布过。
    返回 nm_id 集合（所有在 user_item_published_shop 事实表里命中 或 published_shops_json 里包含该 sid 的）。
    语义与逐条调用 collected_shop_already_published 一致。
    """
    sid = (seller_sid or "").strip()
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = sorted(set(ids))
    out: set[int] = set()
    if not sid or not ids:
        return out
    conn = _get_conn()
    if not conn:
        return out
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            # 1) 发布事实表：一次 IN 筛
            cur.execute(
                f"SELECT `nm_id` FROM `{USER_ITEM_PUBLISHED_SHOP_TABLE}` "
                f"WHERE `user_id`=%s AND `seller_sid`=%s AND `nm_id` IN ({ph})",
                tuple([int(auth_user_id), sid] + ids),
            )
            for r in cur.fetchall() or []:
                val = r[0] if not isinstance(r, dict) else r.get("nm_id")
                if val is None:
                    continue
                try:
                    out.add(int(val))
                except (TypeError, ValueError):
                    pass
            # 2) 兼容旧数据：对未命中的再查 published_shops_json
            remain = [x for x in ids if x not in out]
            if remain:
                ph2 = ",".join(["%s"] * len(remain))
                cur.execute(
                    f"SELECT `nm_id`, `published_shops_json` FROM `{USER_ITEM_TABLE}` "
                    f"WHERE `user_id`=%s AND `nm_id` IN ({ph2})",
                    tuple([int(auth_user_id)] + remain),
                )
                for r in cur.fetchall() or []:
                    if isinstance(r, dict):
                        nmv, raw = r.get("nm_id"), r.get("published_shops_json")
                    else:
                        nmv, raw = r[0], r[1]
                    try:
                        nmi = int(nmv) if nmv is not None else None
                    except (TypeError, ValueError):
                        nmi = None
                    if nmi is None:
                        continue
                    for it in _published_shops_list_from_raw(raw):
                        if str(it.get("seller_sid") or "").strip() == sid:
                            out.add(nmi)
                            break
        return out
    except Exception as e:
        print(f"[WB DB] collected_shop_already_published_batch: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_user_item_claimed_seller_sid(
    auth_user_id: int, nm_id: int, seller_sid: str
) -> tuple[bool, str]:
    """仅更新绑定店铺 sid（用于已发布商品换店铺再次发布）。"""
    sid = (seller_sid or "").strip()[:128]
    if not sid:
        return False, "seller_sid 无效"
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{USER_ITEM_TABLE}` SET `claimed_seller_sid`=%s, `updated_at`=CURRENT_TIMESTAMP
                WHERE `user_id`=%s AND `nm_id`=%s
                """,
                (sid, int(auth_user_id), int(nm_id)),
            )
            n = cur.rowcount
        conn.commit()
        if n <= 0:
            return False, "未找到记录"
        return True, "ok"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def finalize_collected_publish_shop_records(
    auth_user_id: int,
    records: list[tuple],
) -> tuple[bool, str, int]:
    """
    发布成功后：按店铺追加 published_shops_json，claim_status→2。
    records 每项可为：
      (nm_id, seller_sid, seller_nm_id)
      或 (nm_id, seller_sid, seller_nm_id, warehouse_id, warehouse_name, pending_stock_amount)
    后三项可选，写入 JSON 便于多店多仓展示。
    同一 user+nm+seller_sid 已存在则失败（防重复）。
    """
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    clean: list[
        tuple[int, str, int | None, int | None, str | None, int | None]
    ] = []
    for t in records or []:
        if not t or len(t) < 2:
            continue
        try:
            nmid = int(t[0])
        except (TypeError, ValueError):
            continue
        sid = str(t[1] or "").strip()[:128]
        snm = None
        if len(t) > 2 and t[2] is not None:
            try:
                snm = int(t[2])
            except (TypeError, ValueError):
                snm = None
        if snm is not None and snm <= 0:
            snm = None
        wh_id: int | None = None
        wh_name: str | None = None
        pstock: int | None = None
        if len(t) >= 6:
            if t[3] is not None and str(t[3]).strip() != "":
                try:
                    wh_id = int(t[3])
                except (TypeError, ValueError):
                    wh_id = None
            if wh_id is not None and wh_id <= 0:
                wh_id = None
            raw_wn = t[4]
            if raw_wn is not None:
                wns = str(raw_wn).strip()[:512]
                wh_name = wns or None
            if t[5] is not None and str(t[5]).strip() != "":
                try:
                    pstock = int(t[5])
                except (TypeError, ValueError):
                    pstock = None
            if pstock is not None and pstock < 1:
                pstock = None
        if nmid > 0 and sid:
            clean.append((nmid, sid, snm, wh_id, wh_name, pstock))
    if not clean:
        return False, "无可写入记录", 0
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        import pymysql
        from pymysql.cursors import DictCursor

        init_table(conn)
        n_ok = 0
        try:
            conn.begin()
            with conn.cursor(DictCursor) as cur:
                for nmid, sid, snm, wh_id, wh_name, pstock in clean:
                    cur.execute(
                        f"SELECT `published_shops_json`, `claim_status`, `publish_seller_nm_id` "
                        f"FROM `{USER_ITEM_TABLE}` WHERE `user_id`=%s AND `nm_id`=%s FOR UPDATE",
                        (int(auth_user_id), nmid),
                    )
                    row = cur.fetchone()
                    if not row:
                        conn.rollback()
                        return False, f"nm_id={nmid} 不存在", 0
                    arr = _published_shops_list_from_raw(row.get("published_shops_json"))
                    for it in arr:
                        if str(it.get("seller_sid") or "").strip() == sid:
                            conn.rollback()
                            return False, f"nm_id={nmid}：店铺 {sid} 已发布过该商品", 0
                    now_s = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    entry: dict = {
                        "seller_sid": sid,
                        "published_at": now_s,
                        "seller_nm_id": snm,
                    }
                    if wh_id is not None and wh_id > 0:
                        entry["warehouse_id"] = wh_id
                    if wh_name:
                        entry["warehouse_name"] = wh_name
                    if pstock is not None and pstock >= 1:
                        entry["pending_stock_amount"] = pstock
                    arr.append(entry)
                    js = json.dumps(arr, ensure_ascii=False)
                    col_nm = snm if snm is not None else row.get("publish_seller_nm_id")
                    cur.execute(
                        f"""
                        UPDATE `{USER_ITEM_TABLE}` SET
                          `published_shops_json`=%s,
                          `claim_status`=2,
                          `published_at`=CURRENT_TIMESTAMP,
                          `publish_seller_nm_id`=COALESCE(%s, `publish_seller_nm_id`),
                          `publish_fail_reason`=NULL,
                          `publish_failed_at`=NULL
                        WHERE `user_id`=%s AND `nm_id`=%s
                        """,
                        (js, col_nm, int(auth_user_id), nmid),
                    )
                    n_ok += int(cur.rowcount or 0)
                    pnm_ins = None
                    if col_nm is not None:
                        try:
                            pnm_ins = int(col_nm)
                        except (TypeError, ValueError):
                            pnm_ins = None
                    if pnm_ins is not None and pnm_ins <= 0:
                        pnm_ins = None
                    cur.execute(
                        f"""
                        INSERT INTO `{USER_ITEM_PUBLISHED_SHOP_TABLE}`
                          (`user_id`,`nm_id`,`seller_sid`,`seller_nm_id`,`published_at`)
                        VALUES (%s,%s,%s,%s,%s)
                        ON DUPLICATE KEY UPDATE
                          `seller_nm_id`=VALUES(`seller_nm_id`),
                          `published_at`=VALUES(`published_at`)
                        """,
                        (int(auth_user_id), nmid, sid, pnm_ins, now_s),
                    )
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        return True, "ok", n_ok
    except Exception as e:
        print(f"[WB DB] finalize_collected_publish_shop_records 失败: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def publish_collected_products(
    nm_ids: list,
    auth_user_id: int | None = None,
    *,
    published_by_user_id: int | None = None,
) -> tuple[bool, str, int]:
    """
    兼容旧调用：按当前行的 claimed_seller_sid 追加发布记录（无卖家 nm 时用列上已有值）。
    新逻辑请优先使用 finalize_collected_publish_shop_records。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择商品", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    conn = _get_conn()
    if not conn:
        return False, "数据库未配置", 0
    try:
        import pymysql
        from pymysql.cursors import DictCursor

        init_table(conn)
        recs: list[tuple[int, str, int | None]] = []
        with conn.cursor(DictCursor) as cur:
            ph = ",".join(["%s"] * len(ids))
            cur.execute(
                f"SELECT `nm_id`,`claimed_seller_sid`,`publish_seller_nm_id` FROM `{USER_ITEM_TABLE}` "
                f"WHERE `user_id`=%s AND `nm_id` IN ({ph})",
                tuple([int(auth_user_id)] + ids),
            )
            by_nm = {int(r["nm_id"]): r for r in (cur.fetchall() or [])}
        for nmid in ids:
            r = by_nm.get(nmid)
            if not r:
                return False, f"nm_id={nmid} 不存在", 0
            cs = str(r.get("claimed_seller_sid") or "").strip()
            if not cs:
                return False, f"nm_id={nmid} 无绑定店铺", 0
            pnm = r.get("publish_seller_nm_id")
            try:
                snm = int(pnm) if pnm is not None and str(pnm).strip() != "" else None
            except (TypeError, ValueError):
                snm = None
            if snm is not None and snm <= 0:
                snm = None
            recs.append((nmid, cs, snm))
        return finalize_collected_publish_shop_records(int(auth_user_id), recs)
    except Exception as e:
        print(f"[WB DB] publish_collected_products 失败: {e}", flush=True)
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def find_published_anchor_seller_nm_for_imt(
    claimed_seller_sid: str,
    source_imt_id: int,
    exclude_source_nm_id: int,
    auth_user_id: int | None = None,
) -> int | None:
    """
    同店铺、同上家 imt_id、且已写入 publish_seller_nm_id 的采集行中取一条作为「挂接锚点」
    （按 updated_at 最新）。含 claim_status=1：批量发布时前几条刚成功写卖家 nm、尚未整批改为已发布，
    后几条需能挂接到同批第一条，故不限定为 claim_status=2。
    """
    sid = (claimed_seller_sid or "").strip()[:128]
    if not sid:
        return None
    try:
        imt = int(source_imt_id)
    except (TypeError, ValueError):
        return None
    try:
        ex = int(exclude_source_nm_id)
    except (TypeError, ValueError):
        ex = 0
    conn = _get_conn()
    if not conn:
        return None
    try:
        init_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT ui.`publish_seller_nm_id`
                FROM `{USER_ITEM_TABLE}` ui
                JOIN `{TABLE_NAME}` c ON c.`nm_id` = ui.`nm_id`
                WHERE ui.`claimed_seller_sid` = %s
                  AND ui.`user_id` = %s
                  AND ui.`imt_id` = %s
                  AND ui.`claim_status` IN (1, 2)
                  AND ui.`nm_id` <> %s
                  AND ui.`publish_seller_nm_id` IS NOT NULL
                ORDER BY ui.`updated_at` DESC
                LIMIT 1
                """,
                (sid, int(auth_user_id or 0), imt, ex),
            )
            row = cur.fetchone()
        if not row:
            return None
        v = row["publish_seller_nm_id"] if isinstance(row, dict) else row[0]
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None
    except Exception as e:
        print(f"[WB DB] find_published_anchor_seller_nm_for_imt 失败: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_collected_publish_seller_nm_ids(
    pairs: list[tuple[int, int]], auth_user_id: int | None = None
) -> tuple[bool, str]:
    """
    发布成功后写入卖家侧 nmID。pairs: (采集 nm_id, publish_seller_nm_id)。
    """
    clean: list[tuple[int, int]] = []
    for a, b in pairs or []:
        try:
            na = int(a)
            nb = int(b)
        except (TypeError, ValueError):
            continue
        if na > 0 and nb > 0:
            clean.append((na, nb))
    if not clean:
        return True, "ok"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    if auth_user_id is None:
        return False, "缺少 auth_user_id"
    try:
        init_table(conn)
        with conn.cursor() as cur:
            for nmid, seller_nm in clean:
                cur.execute(
                    f"UPDATE `{USER_ITEM_TABLE}` SET `publish_seller_nm_id`=%s, `updated_at`=CURRENT_TIMESTAMP "
                    f"WHERE `user_id`=%s AND `nm_id`=%s",
                    (seller_nm, int(auth_user_id), nmid),
                )
        conn.commit()
        return True, "ok"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _collect_origin_label_for_row(
    *,
    source_platform: object,
    collected_auth_user_id: object,
    viewer_user_id: int,
    in_my_collection: bool = False,
    viewer_origin_label: str | None = None,
) -> str:
    """
    与选品市场「来源」列一致：平台前缀 + 已采用 / 昵称或用户名 / 市场。
    总表 auth_user_id 为当前用户时：wb + 展示名（优先 display_name，空则用 username）。
    """
    raw_plat = source_platform
    ps = (str(raw_plat).strip().lower() if raw_plat is not None else "") or "wb"
    if ps == "wb":
        prefix = "wb"
    else:
        prefix = (str(raw_plat).strip() if raw_plat is not None else "") or "其他"
    if in_my_collection:
        return f"{prefix}已采用"
    mine_master = False
    if collected_auth_user_id is not None:
        try:
            mine_master = int(collected_auth_user_id) == int(viewer_user_id)
        except (TypeError, ValueError):
            mine_master = False
    if mine_master:
        lab = (viewer_origin_label or "").strip()
        if lab:
            return f"{prefix}{lab}"
        return f"{prefix}我的采集"
    return f"{prefix}市场"


def _collect_origin_display(
    *,
    view: str,
    source_platform: object,
    collected_auth_user_id: object,
    viewer_user_id: int | None,
    in_my_collection: bool = False,
    viewer_origin_label: str | None = None,
) -> str | None:
    """
    选品市场全库（view=all）：平台前缀 + 已采用 / wb昵称或用户名 / 市场。
    已采用：当前用户采集箱已有该 nm（含从市场批量归集）。本人写入总表：wb + 昵称优先否则登录名。
    """
    if view != "all" or viewer_user_id is None:
        return None
    return _collect_origin_label_for_row(
        source_platform=source_platform,
        collected_auth_user_id=collected_auth_user_id,
        viewer_user_id=int(viewer_user_id),
        in_my_collection=in_my_collection,
        viewer_origin_label=viewer_origin_label,
    )


def _wb_user_collect_origin_label(conn, user_id: int | None) -> str:
    """按 wb_users.id：优先 display_name，空则 username（与「来源」列本人展示一致）。"""
    if user_id is None:
        return ""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return ""
    if uid <= 0:
        return ""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT `display_name`, `username` FROM `wb_users` WHERE `id`=%s LIMIT 1",
                (uid,),
            )
            row = cur.fetchone()
        if not row:
            return ""
        if isinstance(row, dict):
            dn = str(row.get("display_name") or "").strip()
            un = str(row.get("username") or "").strip()
        else:
            dn = str(row[0] or "").strip()
            un = str(row[1] or "").strip()
        return dn if dn else un
    except Exception:
        return ""


def _collected_page_rows_to_items(
    raw_rows: list,
    vw: str,
    *,
    viewer_user_id: int | None = None,
    viewer_origin_label: str | None = None,
    omit_warehouse_region_display: bool = False,
) -> list[dict]:
    """将列表查询行转为 API 列表项（与 query_collected_products_page 一致）。"""
    items: list[dict] = []
    worm_all = None
    if (vw or "").strip().lower() == "all" and not omit_warehouse_region_display:
        try:
            import wb_office_region_map as worm_all
        except ImportError:
            try:
                from wb import wb_office_region_map as worm_all
            except ImportError:
                worm_all = None
    # 采集价卢布→人民币参考：选品市场 view=all 与列表其它视图共用同一汇率
    collect_cny_rate = None
    try:
        from .config import get_cny_rub_rate
    except ImportError:
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate
    try:
        collect_cny_rate = float(get_cny_rub_rate())
    except (TypeError, ValueError):
        collect_cny_rate = None
    if collect_cny_rate is not None and collect_cny_rate <= 0:
        collect_cny_rate = None
    first_wh_ids: list[int | None] | None = None
    wh_disp_map: dict[int, str] = {}
    if (vw or "").strip().lower() == "all" and worm_all is not None:
        first_wh_ids = []
        for row in raw_rows:
            fwi: int | None = None
            fw_cell = row.get("first_wh_id")
            if fw_cell is not None and str(fw_cell).strip() != "":
                try:
                    t_fw = int(fw_cell)
                    fwi = t_fw if t_fw > 0 else None
                except (TypeError, ValueError):
                    fwi = None
            if fwi is None:
                nm = row.get("nm_id")
                nm_for_wh: int | None = None
                if nm is not None:
                    try:
                        nm_for_wh = int(nm)
                    except (TypeError, ValueError):
                        nm_for_wh = None
                if nm_for_wh is not None and nm_for_wh <= 0:
                    nm_for_wh = None
                fwi = worm_all.first_wh_id_for_collected_row(
                    row.get("sizes_json"),
                    row.get("raw_json"),
                    nm_id=nm_for_wh,
                )
            first_wh_ids.append(fwi)
        wh_disp_map = worm_all.batch_office_id_display_strings(
            [w for w in first_wh_ids if w is not None]
        )

    for idx, row in enumerate(raw_rows):
        nm = row.get("nm_id")
        thumb = (row.get("main_image") or "").strip()
        title = (row.get("title") or "").strip() or ("nm_id " + str(nm))
        row_claimed = row.get("claimed_seller_sid")
        row_claimed_s = (str(row_claimed).strip() if row_claimed is not None else "") or ""
        trade_mark = (row.get("collect_shop_trade_mark") or "").strip()
        login_name = (row.get("collect_login_username") or "").strip()
        disp_name = (row.get("collect_user_display_name") or "").strip()
        viewer_label_row = disp_name if disp_name else login_name
        if vw == "all":
            status_label = ""
            st = 0
            pshops = []
        else:
            st = int(row.get("claim_status") or 0)
            pshops = _published_shops_list_from_raw(row.get("published_shops_json"))
        if vw == "draft":
            status_label = "草稿"
            shop_sid_for_display = ""
        elif vw in ("edited", "unclaimed"):
            # claim_status 仅作发布前技术状态；未真正发布过（无 published_shops）一律显示「已编辑」
            if st == 2 or (pshops and len(pshops) > 0):
                status_label = "已发布"
            else:
                status_label = "已编辑"
            shop_sid_for_display = row_claimed_s
        elif vw == "claimed":
            status_label = "已绑定店铺"
            shop_sid_for_display = row_claimed_s
        elif vw == "published":
            status_label = "已发布"
            shop_sid_for_display = row_claimed_s
        elif vw == "failed":
            status_label = "发布失败"
            shop_sid_for_display = row_claimed_s
        else:
            if vw == "all":
                shop_sid_for_display = ""
            elif st == 2:
                status_label = "已发布"
                shop_sid_for_display = row_claimed_s
            elif st == 1:
                status_label = "已绑定店铺"
                shop_sid_for_display = row_claimed_s
            else:
                status_label = "草稿"
                shop_sid_for_display = ""
        # 选品市场全库：仍可用上家店铺商标；登录用户工作表：采集归属为软件登录账号，非 WB 店铺
        if vw == "all":
            creator_display = trade_mark if trade_mark else (shop_sid_for_display if shop_sid_for_display else "—")
        else:
            creator_display = login_name if login_name else "—"
        wh_id = row.get("claimed_warehouse_id")
        try:
            wh_id_i = int(wh_id) if wh_id is not None else None
        except (TypeError, ValueError):
            wh_id_i = None
        wh_name = (row.get("claimed_warehouse_name") or "").strip() or None
        ps = row.get("pending_stock_amount")
        try:
            ps_i = int(ps) if ps is not None else None
        except (TypeError, ValueError):
            ps_i = None
        if ps_i is not None and ps_i < 1:
            ps_i = None
        imt_raw = row.get("imt_id")
        try:
            imt_out = int(imt_raw) if imt_raw is not None else None
        except (TypeError, ValueError):
            imt_out = None
        ps_nm = row.get("publish_seller_nm_id")
        try:
            ps_nm_out = int(ps_nm) if ps_nm is not None and str(ps_nm).strip() != "" else None
        except (TypeError, ValueError):
            ps_nm_out = None
        if ps_nm_out is not None and ps_nm_out <= 0:
            ps_nm_out = None
        sub_raw = row.get("subject_id")
        try:
            sub_out = int(sub_raw) if sub_raw is not None and str(sub_raw).strip() != "" else None
        except (TypeError, ValueError):
            sub_out = None
        subj_zh = (row.get("subject_name_zh") or "").strip()
        subj_raw = (row.get("card_subj_name") or "").strip()
        subj_best = subj_zh if subj_zh else subj_raw
        subject_display = subj_best if subj_best else (str(sub_out) if sub_out is not None else "—")
        in_my_collection = False
        if vw == "all":
            imc = row.get("in_my_collection")
            try:
                in_my_collection = bool(int(imc)) if imc is not None else False
            except (TypeError, ValueError):
                in_my_collection = False
        if vw == "all":
            collect_origin = _collect_origin_display(
                view=vw,
                source_platform=row.get("source_platform"),
                collected_auth_user_id=row.get("auth_user_id"),
                viewer_user_id=viewer_user_id,
                in_my_collection=in_my_collection,
                viewer_origin_label=viewer_origin_label,
            )
        elif viewer_user_id is not None:
            collect_origin = _collect_origin_label_for_row(
                source_platform=row.get("source_platform"),
                collected_auth_user_id=row.get("auth_user_id"),
                viewer_user_id=int(viewer_user_id),
                in_my_collection=False,
                viewer_origin_label=viewer_label_row or viewer_origin_label,
            )
        else:
            collect_origin = None
        can_batch_collect: bool | None = None
        if vw == "all" and viewer_user_id is not None:
            can_batch_collect = not in_my_collection
        if vw == "draft":
            time_disp = _format_sql_datetime(row.get("created_at") or row.get("updated_at"))
        elif vw in ("edited", "unclaimed"):
            time_disp = _format_sql_datetime(row.get("edited_at") or row.get("updated_at"))
        else:
            time_disp = _format_sql_datetime(row.get("created_at") or row.get("updated_at"))
        remark_disp = ""
        price_disp = _format_price_product_rub(row.get("price_product"))
        _collect_src = row.get("collect_price_product")
        if _collect_src is None:
            _collect_src = row.get("price_product")
        collect_price_disp = _format_price_product_rub(_collect_src)
        collect_rub = _kopecks_to_rub_int_round_display(_collect_src)
        collect_cny = (
            _rub_int_to_publish_cny_4dp(collect_rub, collect_cny_rate)
            if (collect_rub is not None and collect_cny_rate is not None)
            else None
        )
        row_item: dict = {
                "nm_id": int(nm) if nm is not None else 0,
                "root_id": row.get("root_id"),
                "imt_id": imt_out,
                "sku": str(nm) if nm is not None else "",
                "title": title,
                "thumb": thumb,
                "price_display": price_disp,
                "status": status_label,
                "remark": remark_disp,
                "time": time_disp,
                "edited_time": _format_sql_datetime(row.get("edited_at")),
                "published_at": _format_sql_datetime(row.get("published_at")),
                "published_shops": pshops,
                "published_by_username": None,
                "claimed_time": _format_sql_datetime(row.get("claimed_at")),
                "creator": creator_display,
                "collect_login_username": login_name or None,
                "collect_shop_trade_mark": (trade_mark or None) if vw == "all" else None,
                "claimed_seller_sid": row_claimed_s or None,
                "claim_status": st,
                "claimed_warehouse_id": wh_id_i,
                "claimed_warehouse_name": wh_name,
                "pending_stock_amount": ps_i,
                "publish_seller_nm_id": ps_nm_out,
                "subject_id": sub_out,
                "subject_display": subject_display,
                "collect_origin": collect_origin,
                "in_my_collection": in_my_collection if vw == "all" else None,
                "can_batch_collect": can_batch_collect,
                "collect_price_display": collect_price_disp,
                "collect_price_rub": collect_rub,
                "collect_price_cny": collect_cny,
        }
        if vw == "all" and worm_all is not None and first_wh_ids is not None:
            w0 = first_wh_ids[idx]
            if w0 is None:
                row_item["warehouse_region"] = None
            else:
                wr_disp = wh_disp_map.get(w0, "")
                row_item["warehouse_region"] = wr_disp if wr_disp else None
        elif vw == "all":
            row_item["warehouse_region"] = None
        if vw == "all":
            wh_id_ui: int | None = None
            if first_wh_ids is not None and idx < len(first_wh_ids):
                wh_id_ui = first_wh_ids[idx]
            if wh_id_ui is None:
                fc = row.get("first_wh_id")
                if fc is not None and str(fc).strip() != "":
                    try:
                        t_fw = int(fc)
                        wh_id_ui = t_fw if t_fw > 0 else None
                    except (TypeError, ValueError):
                        wh_id_ui = None
            row_item["warehouse_wh_id"] = wh_id_ui
        if vw != "all":
            pfr = (str(row.get("publish_fail_reason") or "").strip() or None)
            row_item["publish_fail_reason"] = pfr
            row_item["publish_failed_at"] = _format_sql_datetime(row.get("publish_failed_at"))
            row_item["publish_price_rub"] = _kopecks_to_rub_int_round_display(row.get("price_product"))
            row_item["publish_price_cny"] = _extract_first_publish_price_cny(row.get("sizes_json"))
            row_item["collect_time_display"] = _format_collect_time_mdy_hm(row.get("created_at"))
        items.append(row_item)
    return items


def query_collected_products_page(
    offset: int = 0,
    limit: int = 20,
    seller_sid: str | None = None,
    exclude_published_seller_sid: str | None = None,
    view: str = "edited",
    auth_user_id: int | None = None,
    *,
    viewer_user_id: int | None = None,
    hide_imported: bool = False,
    subject_leaf_ids: list[int] | None = None,
    include_total: bool = True,
    count_only: bool = False,
    warehouse_region_filter: str | None = None,
    warehouse_name_filter: str | None = None,
    warehouse_office_id_filter: int | None = None,
    omit_warehouse_region_display: bool = False,
    selection_market_pk_order: bool = False,
    selection_market_created_sort: str | None = None,
    raise_on_error: bool = False,
) -> tuple[int | None, list[dict]]:
    """
    分页读取用户工作表（按 updated_at 倒序）。
    view: all（选品市场全库）| draft 草稿 | edited 已编辑 | claimed | published | failed 发布失败
    seller_sid: 下拉进一步收窄时，claimed/published/failed 可按 claimed_seller_sid 过滤。
    exclude_published_seller_sid: 已废弃，忽略（已编辑仅按 collect_stage=1，不按店过滤）。
    auth_user_id: 与 Tab 统计一致的账号归属（仅登录 uid）；选品市场全库时为 None。
    viewer_user_id: 当前登录用户 id，view=all 时用于 collect_origin、是否已在我采集箱。
    hide_imported: view=all 时 True 表示不列出「已在我采集箱」或「总表归属为当前用户」的 nm（与过滤文案「已归集」一致）。
    subject_leaf_ids: 可选；view=all 时过滤总表 c.subject_id；用户工作表视图时过滤 ui.subject_id（叶子类目 id）。
    include_total: False 时不执行 COUNT(*)（仅分页列表），返回 (None, items)；用于翻页时省一次全量计数。
    count_only: True 时仅执行选品市场 COUNT(*)，返回 (total, [])，忽略 limit/offset/include_total。
    warehouse_region_filter: 仅 view=all；非空且非「全部」时按 sizes_json/raw_json 内 wh 与地区映射筛选（与 warehouse_name_filter 二选一，name 优先）。
    warehouse_name_filter: 仅 view=all；按 wb_office_catalog.name 精确匹配并展开 office_id/别名/绑定 warehouse_id 后筛 wh。
    warehouse_office_id_filter: 仅 view=all；按单个 office_id 展开（与弹层点选一致，优先于 warehouse_name）。
    omit_warehouse_region_display: True 时不解析/批量查发货仓展示（warehouse_region 恒为 null，减轻 Python 与目录侧开销）。
    selection_market_pk_order: 仅 view=all；True 时用 ORDER BY c.id DESC（走主键，快）。
    selection_market_created_sort: 仅 view=all；'desc'|'asc' 时按 c.created_at（及 updated_at）排序，显式按采集时间排（可能较慢）。
        非空时优先于 selection_market_pk_order。二者皆无时默认与 pk_order=False 相同：仍用 id DESC，避免误走全表时间排序。
    """
    try:
        off = max(0, int(offset))
    except (TypeError, ValueError):
        off = 0
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        lim = 20
    lim = max(1, min(500, lim))
    sid_filter = (seller_sid or "").strip()[:128] if seller_sid else ""
    vw = (view or "edited").strip().lower()
    if vw == "unclaimed":
        vw = "edited"
    if vw not in ("all", "draft", "edited", "claimed", "published", "failed"):
        vw = "edited"

    cfg = get_db_config()
    if not cfg:
        if raise_on_error:
            raise RuntimeError("数据库未配置")
        return 0, []
    try:
        import pymysql  # noqa: F401 - 下方 _sm_count_conn/_sm_list_conn 仍会用到
        from pymysql.cursors import DictCursor  # noqa: F401
    except ImportError:
        print("[WB DB] query_collected_products_page: 需要 pymysql", flush=True)
        if raise_on_error:
            raise
        return 0, []

    conn = None
    try:
        conn = get_pooled_conn_dict()
        if conn is None:
            raise RuntimeError("数据库连接失败")
        init_table(conn)
        # 选品市场：全库总表 wb_collected_products。
        if auth_user_id is None and vw == "all":
            # 不在主查询里 LEFT JOIN 用户采集箱：大表 + ORDER BY + JOIN 易拖死远程库。
            # in_my_collection 在 LIMIT 取页后按本页 nm_id 批量查 user_items 回填（至多一页条数）。
            join_my = ""
            jargs: list = []
            in_my_sel = "0 AS `in_my_collection`"
            vid: int | None = None
            fill_in_my_after_list = False
            if viewer_user_id is not None:
                vid = int(viewer_user_id)
                if not hide_imported:
                    fill_in_my_after_list = True
            where_parts: list[str] = []
            where_extra: list = []
            if hide_imported:
                if vid is not None:
                    where_parts.append(
                        f"NOT EXISTS (SELECT 1 FROM `{USER_ITEM_TABLE}` myitem "
                        f"WHERE myitem.`nm_id` = c.`nm_id` AND myitem.`user_id` = %s)"
                    )
                    where_extra.append(vid)
                    where_parts.append("(c.`auth_user_id` IS NULL OR c.`auth_user_id` <> %s)")
                    where_extra.append(vid)
                else:
                    where_parts.append("1=0")
            subj_ids: list[int] = []
            if subject_leaf_ids:
                for x in subject_leaf_ids:
                    try:
                        xi = int(x)
                    except (TypeError, ValueError):
                        continue
                    if xi > 0:
                        subj_ids.append(xi)
                subj_ids = subj_ids[:800]
            if subj_ids:
                ph = ",".join(["%s"] * len(subj_ids))
                where_parts.append(f"c.`subject_id` IN ({ph})")
                where_extra.extend(subj_ids)
            wo_i = 0
            if warehouse_office_id_filter is not None:
                try:
                    wo_i = int(warehouse_office_id_filter)
                except (TypeError, ValueError):
                    wo_i = 0
            wn_f = (warehouse_name_filter or "").strip() if warehouse_name_filter else ""
            wr_f = (warehouse_region_filter or "").strip() if warehouse_region_filter else ""
            if wo_i > 0:
                try:
                    import wb_office_region_map as _worm_sm
                except ImportError:
                    try:
                        from wb import wb_office_region_map as _worm_sm
                    except ImportError:
                        _worm_sm = None
                if _worm_sm is not None:
                    id_list = _worm_sm.wh_numeric_ids_for_office_catalog_row(wo_i)
                    if id_list:
                        frag, frag_args = _sql_fragment_cpwh_matches_wh_ids("c", id_list)
                        if frag:
                            where_parts.append(frag)
                            where_extra.extend(frag_args)
                        else:
                            where_parts.append("0=1")
                    else:
                        where_parts.append("0=1")
                else:
                    where_parts.append("0=1")
            elif wn_f:
                try:
                    import wb_office_region_map as _worm_sm
                except ImportError:
                    try:
                        from wb import wb_office_region_map as _worm_sm
                    except ImportError:
                        _worm_sm = None
                if _worm_sm is not None:
                    id_list = _worm_sm.wh_numeric_ids_for_office_catalog_name(wn_f)
                    if id_list:
                        frag, frag_args = _sql_fragment_cpwh_matches_wh_ids("c", id_list)
                        if frag:
                            where_parts.append(frag)
                            where_extra.extend(frag_args)
                        else:
                            where_parts.append("0=1")
                    else:
                        where_parts.append("0=1")
                else:
                    where_parts.append("0=1")
            elif wr_f and wr_f != "全部":
                try:
                    import wb_office_region_map as _worm_sm
                except ImportError:
                    try:
                        from wb import wb_office_region_map as _worm_sm
                    except ImportError:
                        _worm_sm = None
                if _worm_sm is not None:
                    id_list = _worm_sm.office_ids_for_region_filter(wr_f)
                    if id_list:
                        frag, frag_args = _sql_fragment_cpwh_matches_wh_ids("c", id_list)
                        if frag:
                            where_parts.append(frag)
                            where_extra.extend(frag_args)
                        else:
                            where_parts.append("0=1")
                    else:
                        where_parts.append("0=1")
                else:
                    where_parts.append("0=1")
            where_sql = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""
            base_from = (
                f" FROM `{TABLE_NAME}` c "
                f"LEFT JOIN `{WB_SUBJECT_NODES_TABLE}` sn ON sn.`id` = c.`subject_id` "
                f"{join_my}"
            )
            count_args = tuple(jargs + where_extra)
            # 选品市场排序：默认主键 id 倒序；仅请求 sm_created_sort 时按采集时间排（可能慢）。
            _cs = (selection_market_created_sort or "").strip().lower()
            if _cs == "asc":
                order_sql = " ORDER BY c.`created_at` ASC, c.`updated_at` ASC LIMIT %s OFFSET %s"
            elif _cs == "desc":
                order_sql = " ORDER BY c.`created_at` DESC, c.`updated_at` DESC LIMIT %s OFFSET %s"
            elif selection_market_pk_order:
                order_sql = " ORDER BY c.`id` DESC LIMIT %s OFFSET %s"
            else:
                order_sql = " ORDER BY c.`id` DESC LIMIT %s OFFSET %s"
            list_args = tuple(jargs + where_extra + [lim, off])
            list_sql = (
                f"""
                    SELECT
                      c.`nm_id`, c.`root_id`, c.`imt_id`, c.`title`, c.`main_image`, c.`price_product`,
                      c.`created_at`, c.`updated_at`, c.`collect_shop_trade_mark`, c.`subject_id`,
                      sn.`name_zh` AS `subject_name_zh`,
                      c.`card_subj_name`,
                      c.`auth_user_id`, c.`source_platform`,
                      c.`first_wh_id`,
                      {in_my_sel},
                      NULL AS `claim_status`,
                      NULL AS `claimed_seller_sid`,
                      NULL AS `claimed_at`,
                      NULL AS `claimed_warehouse_id`,
                      NULL AS `claimed_warehouse_name`,
                      NULL AS `pending_stock_amount`,
                      NULL AS `publish_seller_nm_id`
                    """
                + base_from
                + where_sql
                + order_sql
            )
            count_sql = f"SELECT COUNT(*) AS c {base_from}" + where_sql
            # 选品市场「共 N 条」：按产品要求直接取总表行数，忽略 hide_imported/subject/仓库等过滤条件。
            # 单表无 JOIN 无子查询，比原来的过滤 COUNT 快一个数量级；同样走 60s 缓存避免反复扫表。
            sm_total_count_sql = f"SELECT COUNT(*) AS c FROM `{TABLE_NAME}`"
            sm_total_count_args: tuple = ()
            total: int | None
            raw_rows: list
            if count_only:
                cached = _sm_count_cache_get(sm_total_count_sql, sm_total_count_args)
                if cached is not None:
                    return cached, []
                with conn.cursor() as cur:
                    cur.execute(sm_total_count_sql)
                    tr = cur.fetchone() or {}
                    total = int(tr.get("c") or 0)
                _sm_count_cache_put(sm_total_count_sql, sm_total_count_args, total)
                return total, []
            if include_total:
                # COUNT 已缓存（60s / 启动预热）＋ 无过滤单表取数，LIST 也走同一条池化连接。
                # 原来这里 ThreadPoolExecutor + 2 条远程连接并行跑，属于 COUNT 慢时代的遗物，
                # 现在 COUNT 命中缓存几乎零成本，串行反而少一次远程握手。
                def _sm_count_conn() -> int:
                    cached = _sm_count_cache_get(sm_total_count_sql, sm_total_count_args)
                    if cached is not None:
                        return cached
                    c2 = get_pooled_conn_dict()
                    if c2 is None:
                        raise RuntimeError("数据库连接失败")
                    try:
                        init_table(c2)
                        with c2.cursor() as cur2:
                            cur2.execute(sm_total_count_sql)
                            tr = cur2.fetchone() or {}
                            n = int(tr.get("c") or 0)
                        _sm_count_cache_put(sm_total_count_sql, sm_total_count_args, n)
                        return n
                    finally:
                        try:
                            c2.close()
                        except Exception:
                            pass

                def _sm_list_conn() -> list:
                    c2 = get_pooled_conn_dict()
                    if c2 is None:
                        raise RuntimeError("数据库连接失败")
                    try:
                        init_table(c2)
                        with c2.cursor() as cur2:
                            cur2.execute(list_sql, list_args)
                            return cur2.fetchall() or []
                    finally:
                        try:
                            c2.close()
                        except Exception:
                            pass

                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_count = pool.submit(_sm_count_conn)
                    fut_list = pool.submit(_sm_list_conn)
                    total = fut_count.result()
                    raw_rows = fut_list.result()
            else:
                total = None
                with conn.cursor() as cur:
                    cur.execute(list_sql, list_args)
                    raw_rows = cur.fetchall() or []
            if fill_in_my_after_list and vid is not None and raw_rows:
                seen_nm: set[int] = set()
                nm_page: list[int] = []
                for _rw in raw_rows:
                    nmc = _rw.get("nm_id")
                    try:
                        ni = int(nmc) if nmc is not None else 0
                    except (TypeError, ValueError):
                        ni = 0
                    if ni > 0 and ni not in seen_nm:
                        seen_nm.add(ni)
                        nm_page.append(ni)
                if nm_page:
                    ph_in = ",".join(["%s"] * len(nm_page))
                    with conn.cursor() as cur_im:
                        cur_im.execute(
                            f"SELECT DISTINCT `nm_id` FROM `{USER_ITEM_TABLE}` "
                            f"WHERE `user_id` = %s AND `nm_id` IN ({ph_in})",
                            [vid] + nm_page,
                        )
                        in_my_nm = {
                            int(r.get("nm_id"))
                            for r in (cur_im.fetchall() or [])
                            if r.get("nm_id") is not None
                        }
                    for _rw in raw_rows:
                        nmc = _rw.get("nm_id")
                        try:
                            ni = int(nmc) if nmc is not None else 0
                        except (TypeError, ValueError):
                            ni = 0
                        _rw["in_my_collection"] = 1 if ni in in_my_nm else 0
            v_un = _wb_user_collect_origin_label(conn, viewer_user_id) if viewer_user_id is not None else ""
            items = _collected_page_rows_to_items(
                raw_rows,
                vw,
                viewer_user_id=viewer_user_id,
                viewer_origin_label=v_un or None,
                omit_warehouse_region_display=omit_warehouse_region_display,
            )
            return total, items

        if auth_user_id is None:
            return 0, []

        where_parts: list[str] = []
        count_args: list = []
        vis_sql, vis_args = _collected_owner_visibility_sql(auth_user_id, table_alias="ui")
        if vis_sql:
            where_parts.append(vis_sql)
            count_args.extend(vis_args)
        if vw == "draft":
            where_parts.append("`ui`.`collect_stage` = 0")
            where_parts.append("`ui`.`claim_status` <> 3")
        elif vw == "edited":
            where_parts.append("`ui`.`collect_stage` = 1")
            where_parts.append("`ui`.`claim_status` <> 3")
        elif vw == "claimed":
            where_parts.append("`ui`.`claim_status` = 1")
            if sid_filter:
                where_parts.append("`ui`.`claimed_seller_sid` = %s")
                count_args.append(sid_filter)
        elif vw == "published":
            where_parts.append("`ui`.`claim_status` = 2")
            if sid_filter:
                where_parts.append("`ui`.`claimed_seller_sid` = %s")
                count_args.append(sid_filter)
        elif vw == "failed":
            where_parts.append("`ui`.`claim_status` = 3")
            if sid_filter:
                where_parts.append("`ui`.`claimed_seller_sid` = %s")
                count_args.append(sid_filter)

        subj_ui: list[int] = []
        if subject_leaf_ids:
            for x in subject_leaf_ids:
                try:
                    xi = int(x)
                except (TypeError, ValueError):
                    continue
                if xi > 0:
                    subj_ui.append(xi)
            subj_ui = subj_ui[:800]
        if subj_ui:
            phu = ",".join(["%s"] * len(subj_ui))
            where_parts.append(f"`ui`.`subject_id` IN ({phu})")
            count_args.extend(subj_ui)

        where_sql = " WHERE " + " AND ".join(where_parts) if where_parts else ""
        sql_from = (
            f"FROM `{USER_ITEM_TABLE}` ui "
            f"LEFT JOIN `{TABLE_NAME}` c ON c.`nm_id` = ui.`nm_id` "
            f"LEFT JOIN `{WB_SUBJECT_NODES_TABLE}` sn "
            f"ON sn.`id` = COALESCE(ui.`subject_id`, c.`subject_id`) "
            f"LEFT JOIN `wb_users` wu ON wu.`id` = ui.`user_id`"
        )
        select_cols = (
            "ui.`nm_id`, ui.`root_id`, ui.`imt_id`, ui.`title`, ui.`main_image`, ui.`price_product`, "
            "ui.`sizes_json`, "
            "c.`price_product` AS `collect_price_product`, "
            "ui.`created_at`, ui.`updated_at`, "
            "ui.`claimed_seller_sid`, ui.`claim_status`, ui.`collect_stage`, ui.`claimed_at`, "
            "ui.`publish_fail_reason`, ui.`publish_failed_at`, "
            "ui.`claimed_warehouse_id`, ui.`claimed_warehouse_name`, "
            "ui.`pending_stock_amount`, ui.`publish_seller_nm_id`, ui.`subject_id`, "
            "ui.`edited_at`, ui.`published_at`, "
            "ui.`published_shops_json`, "
            "sn.`name_zh` AS `subject_name_zh`, c.`card_subj_name`, "
            "c.`auth_user_id` AS `auth_user_id`, c.`source_platform` AS `source_platform`, "
            "wu.`username` AS `collect_login_username`, wu.`display_name` AS `collect_user_display_name`"
        )

        _qp_t0 = time.perf_counter()
        with conn.cursor() as cur:
            total: int | None
            if include_total:
                cur.execute(
                    f"SELECT COUNT(*) AS c {sql_from}" + where_sql,
                    tuple(count_args),
                )
                total_row = cur.fetchone() or {}
                total = int(total_row.get("c") or 0)
            else:
                total = None

            _qp_t1 = time.perf_counter()
            list_args = list(count_args) + [lim, off]
            cur.execute(
                f"SELECT {select_cols} {sql_from}"
                + where_sql
                + " ORDER BY ui.`updated_at` DESC LIMIT %s OFFSET %s",
                tuple(list_args),
            )
            raw_rows = cur.fetchall() or []

        _qp_t2 = time.perf_counter()
        uid_for_un = viewer_user_id if viewer_user_id is not None else auth_user_id
        v_un = _wb_user_collect_origin_label(conn, uid_for_un)
        _qp_t3 = time.perf_counter()
        items = _collected_page_rows_to_items(
            raw_rows,
            vw,
            viewer_user_id=viewer_user_id,
            viewer_origin_label=v_un or None,
            omit_warehouse_region_display=omit_warehouse_region_display,
        )
        _qp_t4 = time.perf_counter()
        _cnt_ms = (_qp_t1 - _qp_t0) * 1000.0 if include_total else 0.0
        _sel_ms = (_qp_t2 - _qp_t1) * 1000.0
        if _wb_sql_verbose_page_log():
            print(
                f"[WB DB] query_collected_products_page ui view={vw} user={auth_user_id} "
                f"lim={lim} off={off} "
                f"count_ms={_cnt_ms:.1f} select_ms={_sel_ms:.1f} "
                f"origin_label_ms={(_qp_t3 - _qp_t2) * 1000.0:.1f} "
                f"rows_to_items_ms={(_qp_t4 - _qp_t3) * 1000.0:.1f} "
                f"raw_rows={len(raw_rows)} items={len(items)} total={total!s}",
                flush=True,
            )
        return total, items
    except Exception as e:
        print(f"[WB DB] query_collected_products_page 失败: {e}", flush=True)
        if raise_on_error:
            raise
        return 0, []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


_JSON_COLLECTED_COLUMNS = frozenset(
    {
        "sizes_json",
        "images_json",
        "product_specs_kv_json",
        "catalog_attrs_json",
        "charcs_schema_json",
        "product_video_json",
    }
)

_COLLECTED_UPDATE_ALLOW = frozenset(
    {
        "title",
        "description",
        "subject_id",
        "subject_parent_id",
        "entity",
        "brand",
        "brand_id",
        "volume",
        "weight",
        "dim_length",
        "dim_width",
        "dim_height",
        "publish_seller_nm_id",
        "price_basic",
        "price_product",
        "sizes_json",
        "images_json",
        "main_image",
        "product_specs_kv_json",
        "catalog_attrs_json",
        "charcs_schema_json",
        "raw_json",
        "vendor_code",
        "product_video_json",
        "pending_stock_amount",
        "claimed_warehouse_id",
        "claimed_warehouse_name",
    }
)


def _hydrate_collected_row_dict(out: dict) -> None:
    for k in (
        "images_json",
        "sizes_json",
        "compositions_json",
        "charcs_schema_json",
        "catalog_attrs_json",
        "product_specs_kv_json",
        "card_json",
        "card_sizes_table_json",
        "card_selling_json",
        "card_media_json",
        "card_certificate_json",
        "card_colors_meta_json",
        "card_data_json",
        "card_flags_json",
        "v4_product_supplement_json",
        "product_video_json",
    ):
        v = out.get(k)
        if isinstance(v, str) and v.strip():
            try:
                out[k] = json.loads(v)
            except json.JSONDecodeError:
                pass
    _apply_card_json_weight_volume_to_row(out)


def get_user_item_publish_seller_nm_ids_only(auth_user_id: int, nm_ids: list) -> dict[int, int]:
    """
    仅读当前用户采集工作表 `publish_seller_nm_id`（不 JOIN 总表、不做 hydrate）。
    供「发布成功」批量列队展开在 publish_snapshot 缺行时补齐本店 nm 映射，口径与商品管理一致、避免拉整卡采集数据。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = sorted(set(ids))
    if not ids:
        return {}
    try:
        uid = int(auth_user_id)
    except (TypeError, ValueError):
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, int] = {}
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `publish_seller_nm_id`
                FROM `{USER_ITEM_TABLE}`
                WHERE `user_id`=%s AND `nm_id` IN ({ph})
                """,
                tuple([uid] + ids),
            )
            for row in cur.fetchall() or []:
                if not row:
                    continue
                try:
                    nmid = int(row[0])
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                pv = row[1] if len(row) > 1 else None
                try:
                    ps = int(pv) if pv is not None and str(pv).strip() != "" else 0
                except (TypeError, ValueError):
                    ps = 0
                if ps > 0:
                    out[nmid] = ps
        return out
    except Exception as e:
        print(f"[WB DB] get_user_item_publish_seller_nm_ids_only 失败: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_user_item_plan_stock_by_nm_ids(auth_user_id: int, nm_ids: list) -> dict[int, dict]:
    """
    仅读采集工作表计划仓与数量（不 JOIN 总表、不 hydrate）。
    供批量列队展开合并展示：批量编辑「保存计划库存」写入 claimed_* / pending_stock_amount，
    与店铺快照 stock_warehouses_text 独立。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = sorted(set(ids))
    if not ids:
        return {}
    try:
        uid = int(auth_user_id)
    except (TypeError, ValueError):
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[int, dict] = {}
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`, `claimed_warehouse_id`, `claimed_warehouse_name`, `pending_stock_amount`
                FROM `{USER_ITEM_TABLE}`
                WHERE `user_id`=%s AND `nm_id` IN ({ph})
                """,
                tuple([uid] + ids),
            )
            for row in cur.fetchall() or []:
                if not row:
                    continue
                try:
                    nmid = int(row[0])
                except (TypeError, ValueError):
                    continue
                if nmid < 1:
                    continue
                wh_id = row[1] if len(row) > 1 else None
                wh_name = row[2] if len(row) > 2 else None
                pstock = row[3] if len(row) > 3 else None
                try:
                    wi = int(wh_id) if wh_id is not None and str(wh_id).strip() != "" else 0
                except (TypeError, ValueError):
                    wi = 0
                try:
                    pi = int(pstock) if pstock is not None and str(pstock).strip() != "" else None
                except (TypeError, ValueError):
                    pi = None
                wn = (str(wh_name).strip() if wh_name is not None else "") or ""
                out[nmid] = {
                    "claimed_warehouse_id": wi if wi > 0 else None,
                    "claimed_warehouse_name": wn or None,
                    "pending_stock_amount": pi,
                }
        return out
    except Exception as e:
        print(f"[WB DB] get_user_item_plan_stock_by_nm_ids 失败: {e}", flush=True)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def user_items_set_collect_stage(
    auth_user_id: int,
    nm_ids: list,
    stage: int,
) -> int:
    """
    将当前用户指定 nm_id 的 collect_stage 批量设为 stage（仅更新已存在的行）。
    返回受影响行数。
    """
    try:
        st = int(stage)
    except (TypeError, ValueError):
        return 0
    if st not in (COLLECT_STAGE_DRAFT, COLLECT_STAGE_EDITED, COLLECT_STAGE_QUEUE):
        return 0
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = list(dict.fromkeys(ids))
    if not ids:
        return 0
    uid = int(auth_user_id)
    conn = _get_conn()
    if not conn:
        return 0
    n_total = 0
    try:
        init_table(conn)
        chunk_sz = 400
        for i in range(0, len(ids), chunk_sz):
            chunk = ids[i : i + chunk_sz]
            ph = ",".join(["%s"] * len(chunk))
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE `{USER_ITEM_TABLE}` SET `collect_stage`=%s
                    WHERE `user_id`=%s AND `nm_id` IN ({ph})
                    """,
                    tuple([st, uid] + chunk),
                )
                n_total += int(cur.rowcount or 0)
        conn.commit()
        return n_total
    except Exception as e:
        print(f"[WB DB] user_items_set_collect_stage 失败: {e}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_collected_products_by_nm_ids(
    nm_ids: list, auth_user_id: int | None = None
) -> dict[int, dict]:
    """
    一次查询多条采集记录，键为 nm_id。
    解析规则与 get_collected_product 一致。
    """
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = sorted(set(ids))
    if not ids:
        return {}
    _gb_t0 = time.perf_counter()
    conn = get_pooled_conn_dict()
    if conn is None:
        return {}
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            if auth_user_id is None:
                cur.execute(f"SELECT * FROM `{TABLE_NAME}` WHERE `nm_id` IN ({ph})", tuple(ids))
            else:
                # 与列表页一致：LEFT JOIN 总表。仅在工作表有行、总表无行时仍可批量改价/入队（INNER JOIN 会误报「记录不存在」）
                cur.execute(
                    f"""
                    SELECT ui.`nm_id` AS `_wb_effective_nm_id`, c.*, ui.`claim_status`, ui.`claimed_seller_sid`, ui.`claimed_at`,
                           ui.`claimed_warehouse_id`, ui.`claimed_warehouse_name`, ui.`pending_stock_amount`,
                           ui.`publish_seller_nm_id`, ui.`title`, ui.`description`, ui.`sizes_json`,
                           ui.`images_json`, ui.`main_image`, ui.`price_basic`, ui.`price_product`,
                           ui.`subject_id`, ui.`subject_parent_id`, ui.`entity`, ui.`brand`, ui.`brand_id`,
                           ui.`volume`, ui.`weight`, ui.`dim_length`, ui.`dim_width`, ui.`dim_height`,
                           ui.`vendor_code`, ui.`catalog_attrs_json`, ui.`product_specs_kv_json`,
                           ui.`charcs_schema_json`, ui.`raw_json`, ui.`product_video_json`, ui.`root_id`,
                           ui.`edited_at`, ui.`published_at`, ui.`published_by_user_id`,
                           ui.`published_shops_json`
                    FROM `{USER_ITEM_TABLE}` ui
                    LEFT JOIN `{TABLE_NAME}` c ON c.`nm_id` = ui.`nm_id`
                    WHERE ui.`user_id`=%s AND ui.`nm_id` IN ({ph})
                    """,
                    tuple([int(auth_user_id)] + ids),
                )
            raw_rows = cur.fetchall() or []
        out: dict[int, dict] = {}
        for row in raw_rows:
            if not row:
                continue
            d = dict(row)
            if auth_user_id is not None:
                eff = d.pop("_wb_effective_nm_id", None)
                if eff is not None:
                    try:
                        d["nm_id"] = int(eff)
                    except (TypeError, ValueError):
                        pass
                _collapse_user_item_prefixed_columns(d)
            _hydrate_collected_row_dict(d)
            try:
                nk = int(d.get("nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if nk:
                out[nk] = d
        print(
            f"[WB DB] get_collected_products_by_nm_ids ok n_in={len(ids)} rows={len(raw_rows)} "
            f"out={len(out)} ms={(time.perf_counter() - _gb_t0) * 1000.0:.1f} "
            f"user={auth_user_id!s}",
            flush=True,
        )
        return out
    except Exception as e:
        print(f"[WB DB] get_collected_products_by_nm_ids 失败: {e}", flush=True)
        return {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _collect_update_assignments(fields: dict) -> tuple[list[str], list] | tuple[None, str]:
    if not isinstance(fields, dict) or not fields:
        return None, "无可更新字段"
    sets: list[str] = []
    args: list = []
    for k, v in fields.items():
        if k not in _COLLECTED_UPDATE_ALLOW:
            continue
        vv = v
        if k in _JSON_COLLECTED_COLUMNS:
            if vv is None:
                pass
            elif not isinstance(vv, str):
                try:
                    vv = json.dumps(vv, ensure_ascii=False)
                except Exception:
                    return None, f"{k} JSON 序列化失败"
        if k == "title" and isinstance(vv, str):
            vv = vv[:500]
        if k == "main_image" and isinstance(vv, str):
            vv = vv[:600]
        if k in ("entity", "brand") and isinstance(vv, str):
            vv = vv[:200]
        if k == "vendor_code":
            if vv is None or (isinstance(vv, str) and not str(vv).strip()):
                vv = None
            elif isinstance(vv, str):
                vv = vv.strip()[:256] or None
            else:
                vv = str(vv).strip()[:256] or None
        if k == "pending_stock_amount":
            if vv is None:
                pass
            else:
                try:
                    pi = int(vv)
                except (TypeError, ValueError):
                    return None, "pending_stock_amount 须为整数或 null"
                vv = pi if pi >= 1 else None
        if k == "claimed_warehouse_id":
            if vv is None or (isinstance(vv, str) and not str(vv).strip()):
                vv = None
            else:
                try:
                    wi = int(vv)
                except (TypeError, ValueError):
                    return None, "claimed_warehouse_id 须为整数或 null"
                vv = wi if wi > 0 else None
        if k == "claimed_warehouse_name":
            if vv is None:
                pass
            elif isinstance(vv, str):
                vv = vv.strip()[:512] or None
            else:
                vv = str(vv).strip()[:512] or None
        sets.append(f"`{k}` = %s")
        args.append(vv)
    if not sets:
        return None, "无可更新字段"
    return sets, args


def _subject_package_dims_row_ok(dim_length, dim_width, dim_height, weight) -> bool:
    try:
        for x in (dim_length, dim_width, dim_height, weight):
            if x is None:
                return False
            v = float(x)
            if v != v or v in (float("inf"), float("-inf")) or v <= 0:
                return False
        return True
    except (TypeError, ValueError):
        return False


def get_subject_package_dims_batch(subject_ids: list) -> dict[int, dict]:
    """
    批量读取全站类目包装缓存。
    返回 {subject_id: {dim_length, dim_width, dim_height, weight}}，仅含四元组均 >0 的行。
    """
    ids: list[int] = []
    for x in subject_ids or []:
        try:
            i = int(x)
            if i > 0:
                ids.append(i)
        except (TypeError, ValueError):
            continue
    ids = sorted(set(ids))
    if not ids:
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `subject_id`, `dim_length`, `dim_width`, `dim_height`, `weight`
                FROM `{SUBJECT_PACKAGE_DIMS_TABLE}`
                WHERE `subject_id` IN ({ph})
                """,
                tuple(ids),
            )
            rows = cur.fetchall() or []
        out: dict[int, dict] = {}
        for r in rows:
            if not r:
                continue
            if isinstance(r, dict):
                sid = r.get("subject_id")
                dl = r.get("dim_length")
                dw = r.get("dim_width")
                dh = r.get("dim_height")
                wt = r.get("weight")
            else:
                sid, dl, dw, dh, wt = r[0], r[1], r[2], r[3], r[4]
            try:
                si = int(sid)
            except (TypeError, ValueError):
                continue
            if not _subject_package_dims_row_ok(dl, dw, dh, wt):
                continue
            out[si] = {
                "dim_length": float(dl),
                "dim_width": float(dw),
                "dim_height": float(dh),
                "weight": float(wt),
            }
        return out
    except Exception as e:
        print(f"[WB DB] get_subject_package_dims_batch 失败: {e}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def upsert_subject_package_dims(
    subject_id: int,
    dims: dict,
    *,
    sample_title: str | None = None,
    source: str = "deepseek",
) -> tuple[bool, str]:
    """写入或更新全站类目包装缓存（单条）。"""
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return False, "subject_id 无效"
    if sid < 1:
        return False, "subject_id 无效"
    dl = dims.get("dim_length")
    dw = dims.get("dim_width")
    dh = dims.get("dim_height")
    wt = dims.get("weight")
    if not _subject_package_dims_row_ok(dl, dw, dh, wt):
        return False, "尺寸或重量无效"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    try:
        init_table(conn)
        st = (sample_title or "").strip()[:500] or None
        src = (source or "deepseek").strip()[:32] or "deepseek"
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{SUBJECT_PACKAGE_DIMS_TABLE}`
                  (`subject_id`, `dim_length`, `dim_width`, `dim_height`, `weight`, `source`, `sample_title`)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                  `dim_length` = VALUES(`dim_length`),
                  `dim_width` = VALUES(`dim_width`),
                  `dim_height` = VALUES(`dim_height`),
                  `weight` = VALUES(`weight`),
                  `source` = VALUES(`source`),
                  `sample_title` = VALUES(`sample_title`),
                  `updated_at` = CURRENT_TIMESTAMP(6)
                """,
                (sid, float(dl), float(dw), float(dh), float(wt), src, st),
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


def batch_update_collected_products_local(
    updates: list[tuple[int, dict]],
    auth_user_id: int | None = None,
) -> tuple[bool, str, int]:
    """
    单连接、单事务：多条 UPDATE，全部成功 commit，任一条失败 rollback。
    updates: [(nm_id, fields), ...]
    返回 (ok, message, 成功条数)。

    nm_id 按升序更新以降低与并发请求交叉加锁顺序导致的死锁；去掉 UPDATE 后多余 SELECT 以缩短持锁时间。
    遇 MySQL 1205（Lock wait timeout）时最多重试 2 次（共 3 次尝试），缓解短时锁竞争。
    """
    if not updates:
        return False, "无可更新项", 0
    if auth_user_id is None:
        return False, "缺少 auth_user_id", 0
    try:
        updates_sorted = sorted(updates, key=lambda t: int(t[0]))
    except (TypeError, ValueError):
        return False, "nm_id 非法", 0

    try:
        from pymysql.err import OperationalError as _PyMySQLOperationalError
    except ImportError:
        _PyMySQLOperationalError = ()  # type: ignore

    max_attempts = 3
    for attempt in range(max_attempts):
        conn = _get_conn()
        if not conn:
            return False, "数据库连接失败", 0
        old_ac = True
        try:
            old_ac = bool(conn.get_autocommit())
        except Exception:
            old_ac = True
        try:
            init_table(conn)
            conn.autocommit(False)
            n_ok = 0
            with conn.cursor() as cur:
                for nmid_raw, fields in updates_sorted:
                    try:
                        nmid = int(nmid_raw)
                    except (TypeError, ValueError):
                        conn.rollback()
                        conn.autocommit(old_ac)
                        try:
                            conn.close()
                        except Exception:
                            pass
                        return False, "nm_id 非法", 0
                    built = _collect_update_assignments(fields)
                    if built[0] is None:
                        conn.rollback()
                        conn.autocommit(old_ac)
                        try:
                            conn.close()
                        except Exception:
                            pass
                        return False, str(built[1]), 0
                    sets, args = built
                    sets_ts = list(sets) + [
                        "`edited_at` = CURRENT_TIMESTAMP",
                        "`updated_at` = CURRENT_TIMESTAMP",
                        "`collect_stage` = IF(`collect_stage` = %s, %s, %s)",
                    ]
                    sql = (
                        f"UPDATE `{USER_ITEM_TABLE}` SET {', '.join(sets_ts)} "
                        f"WHERE `user_id` = %s AND `nm_id` = %s"
                    )
                    cur.execute(
                        sql,
                        tuple(
                            args
                            + [
                                COLLECT_STAGE_QUEUE,
                                COLLECT_STAGE_QUEUE,
                                COLLECT_STAGE_EDITED,
                                int(auth_user_id),
                                nmid,
                            ]
                        ),
                    )
                    rc = cur.rowcount
                    if rc < 1:
                        conn.rollback()
                        conn.autocommit(old_ac)
                        try:
                            conn.close()
                        except Exception:
                            pass
                        return False, f"未找到 nm_id={nmid}", n_ok
                    n_ok += 1
            conn.commit()
            conn.autocommit(old_ac)
            try:
                conn.close()
            except Exception:
                pass
            return True, "保存成功", n_ok
        except _PyMySQLOperationalError as e:
            code = e.args[0] if getattr(e, "args", None) else None
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.autocommit(old_ac)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            if code == 1205 and attempt + 1 < max_attempts:
                time.sleep(0.15 * float(attempt + 1))
                continue
            return False, f"保存失败: {e}", 0
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.autocommit(old_ac)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            return False, f"保存失败: {e}", 0

    return False, "保存失败: 锁等待超时，多次重试仍失败", 0


def update_collected_product_local(
    nm_id: int, fields: dict, auth_user_id: int | None = None
) -> tuple[bool, str]:
    """
    本地编辑采集商品（仅更新数据库，不调用 WB API）。
    返回 (success, message)。
    """
    try:
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return False, "nm_id 非法"
    built = _collect_update_assignments(fields)
    if built[0] is None:
        return False, str(built[1])
    sets, args = built

    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    if auth_user_id is None:
        return False, "缺少 auth_user_id"
    try:
        init_table(conn)
        sets.append("`edited_at` = CURRENT_TIMESTAMP")
        sets.append("`updated_at` = CURRENT_TIMESTAMP")
        sets.append(
            "`collect_stage` = IF(`collect_stage` = %s, %s, %s)"
        )
        sql = (
            f"UPDATE `{USER_ITEM_TABLE}` SET {', '.join(sets)} "
            f"WHERE `user_id` = %s AND `nm_id` = %s"
        )
        args.extend(
            [
                COLLECT_STAGE_QUEUE,
                COLLECT_STAGE_QUEUE,
                COLLECT_STAGE_EDITED,
                int(auth_user_id),
                nmid,
            ]
        )
        with conn.cursor() as cur:
            cur.execute(sql, tuple(args))
            n = cur.rowcount
        conn.commit()
        if n <= 0:
            return False, "未找到该 nm_id 或数据未变化"
        return True, "保存成功"
    except Exception as e:
        return False, f"保存失败: {e}"
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _extract_first_publish_row_index_and_cny(sizes_list: list, rate: float) -> tuple[int | None, float | None]:
    """取首条有 publish_price_cny 的行下标与人民币值（元）。列表/发布价锚定不读采集戈比。"""
    del rate  # 保留参数以兼容旧调用
    if not isinstance(sizes_list, list):
        return None, None
    for i, row in enumerate(sizes_list):
        if not isinstance(row, dict):
            continue
        v = row.get("publish_price_cny")
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0 and fv < 1_000_000_000:
            return i, round(fv, 2)
    return None, None


def _parse_publish_discount_pct_int(s: dict) -> int | None:
    raw = s.get("publish_discount_pct")
    if raw is None:
        return None
    if isinstance(raw, str) and not str(raw).strip():
        return None
    try:
        d = int(round(float(raw)))
    except (TypeError, ValueError):
        return None
    if 0 <= d <= 99:
        return d
    return None


def _discount_pct_from_publish_basic_final_pair(s: dict) -> int | None:
    raw_b = s.get("publish_basic_cny")
    raw_f = s.get("publish_price_cny")
    if raw_b is None or raw_f is None:
        return None
    try:
        b = float(raw_b)
        f = float(raw_f)
    except (TypeError, ValueError):
        return None
    if b <= 0 or f <= 0 or f > b * 1.000001:
        return None
    return max(0, min(99, int(round((1.0 - f / b) * 100.0))))


def _list_row_effective_discount_pct(s: dict) -> int:
    d = _parse_publish_discount_pct_int(s)
    if d is not None:
        return d
    pair = _discount_pct_from_publish_basic_final_pair(s)
    if pair is not None:
        return pair
    return 0


def _publish_basic_cny_from_final_and_discount(final_cny: float, disc_pct: int) -> float:
    f = float(final_cny)
    d = int(disc_pct)
    if d <= 0:
        return round(f, 4)
    factor = 1.0 - d / 100.0
    if factor <= 0:
        return round(f, 4)
    return round(f / factor, 4)


def _row_final_cny_publish_only(row: dict) -> float | None:
    if not isinstance(row, dict):
        return None
    v = row.get("publish_price_cny")
    if v is None:
        return None
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None
    if fv > 0 and fv < 1_000_000_000:
        return fv
    return None


def _cny_roundtrip_product_kopecks(cny: float, rate: float) -> tuple[float, int]:
    """人民币最终价 → 汇率换算卢布整数 → 戈比；再反算人民币两位小数（与列表/编辑口径一致）。"""
    rub_int = max(1, int(round(float(cny) * float(rate))))
    cny_round = round(float(rub_int) / float(rate), 2)
    kopecks = int(rub_int * 100)
    return cny_round, kopecks


def _sizes_json_apply_list_anchor_delta_publish_cny(
    sizes_json_str: str | None, new_anchor_cny: float
) -> tuple[str | None, int | None, str | None]:
    """
    列表「最终价格(¥)」：只改每条尺码的 publish_price_cny / publish_basic_cny / publish_discount_pct。
    不修改 price.basic / price.product（采集戈比）。
    锚定行：首条有 publish_price_cny；若无则失败（须先在编辑页保存生成发布价）。
    有锚定行时：凡带采集 price.product 的尺码须已有 publish_price_cny，否则失败。
    各尺码在最终价¥上平移同一差额；划线¥按该行 publish_discount_pct 或 basic/final 对重算，缺省为 0 折扣。
    返回 (新 JSON 字符串, user 表 price_product 列用锚定行 publish_price_cny 换算的戈比, 错误信息)。
    """
    if not isinstance(new_anchor_cny, (int, float)) or new_anchor_cny <= 0 or new_anchor_cny >= 1_000_000_000:
        return None, None, "最终价格须为大于 0 的人民币金额"
    raw = sizes_json_str
    if raw is None or (isinstance(raw, str) and not str(raw).strip()):
        return None, None, "缺少规格数据，请先在编辑页保存"
    try:
        sizes_list = json.loads(raw)
    except json.JSONDecodeError:
        return None, None, "规格 JSON 无效"
    if not isinstance(sizes_list, list) or len(sizes_list) < 1:
        return None, None, "规格为空，请先在编辑页保存"
    try:
        from .config import get_cny_rub_rate
    except ImportError:
        try:
            from wb.config import get_cny_rub_rate
        except Exception:
            try:
                from .config import get_cny_rub_rate
            except Exception:
                from config import get_cny_rub_rate
    rate = float(get_cny_rub_rate())
    if rate <= 0:
        rate = 11.5
    new_anchor = round(float(new_anchor_cny), 2)
    ref_idx, ref_cny = _extract_first_publish_row_index_and_cny(sizes_list, rate)
    if ref_idx is None or ref_cny is None:
        return None, None, "未找到发布价：请先在编辑页保存以生成各尺码人民币发布价"

    def _row_has_collect_product(s: dict) -> bool:
        pr = s.get("price") if isinstance(s.get("price"), dict) else {}
        pk = pr.get("product")
        if pk is None:
            return False
        try:
            return int(float(pk)) > 0
        except (TypeError, ValueError):
            return False

    for s in sizes_list:
        if not isinstance(s, dict):
            continue
        if _row_has_collect_product(s) and _row_final_cny_publish_only(s) is None:
            return None, None, "存在仍有采集价但未生成发布价的尺码，请先在编辑页保存"

    delta = round(new_anchor - ref_cny, 2)
    updated = 0
    for s in sizes_list:
        if not isinstance(s, dict):
            continue
        old_f = _row_final_cny_publish_only(s)
        if old_f is None or old_f <= 0:
            continue
        disc = _list_row_effective_discount_pct(s)
        new_f = round(old_f + delta, 2)
        if new_f <= 0:
            return None, None, "调整金额过大，存在尺码最终价须大于 0"
        s["publish_price_cny"] = new_f
        s["publish_discount_pct"] = disc
        s["publish_basic_cny"] = _publish_basic_cny_from_final_and_discount(new_f, disc)
        updated += 1
    if updated <= 0:
        return None, None, "未找到可更新的尺码价格"
    try:
        ref_sz = sizes_list[ref_idx] if isinstance(sizes_list[ref_idx], dict) else None
        if not ref_sz:
            return None, None, "锚定行无效"
        ppc = ref_sz.get("publish_price_cny")
        try:
            pv = float(ppc)
        except (TypeError, ValueError):
            return None, None, "锚定行 publish_price_cny 无效"
        if pv <= 0:
            return None, None, "锚定行 publish_price_cny 无效"
        _, kp_ref = _cny_roundtrip_product_kopecks(pv, rate)
        if kp_ref <= 0:
            return None, None, "锚定行戈比换算失败"
        return json.dumps(sizes_list, ensure_ascii=False), kp_ref, None
    except Exception as e:
        return None, None, f"规格 JSON 序列化失败: {e}"


def update_user_item_publish_price_cny(
    nm_id: int,
    price_cny: float,
    *,
    auth_user_id: int | None = None,
) -> tuple[bool, str]:
    """
    列表「最终价格(¥)」：锚定首条 publish_price_cny；须已在编辑页保存生成各尺码发布价。
    将输入视为锚定行新最终价，对其余已有 publish_price_cny 的行施加同一人民币差额，并按每行折扣重算划线。
    仅更新 publish_price_cny / publish_basic_cny / publish_discount_pct，不改 price.* 戈比。
    同时写入 user 表 price_product（由锚定行 publish_price_cny 换算）。不修改总表 c。
    """
    try:
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return False, "nm_id 非法"
    try:
        cny = float(price_cny)
    except (TypeError, ValueError):
        return False, "最终价格须为有效人民币金额"
    if cny <= 0 or cny >= 1_000_000_000:
        return False, "最终价格人民币须在有效范围内"
    if auth_user_id is None:
        return False, "缺少 auth_user_id"
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败"
    try:
        from pymysql.cursors import DictCursor

        init_table(conn)
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT `sizes_json` FROM `{USER_ITEM_TABLE}` "
                f"WHERE `user_id`=%s AND `nm_id`=%s LIMIT 1",
                (int(auth_user_id), nmid),
            )
            row = cur.fetchone()
            if not row:
                return False, "未找到该采集记录"
            new_sizes, kopecks, err = _sizes_json_apply_list_anchor_delta_publish_cny(
                row.get("sizes_json"), cny
            )
            if err:
                return False, err
            cur.execute(
                f"UPDATE `{USER_ITEM_TABLE}` SET "
                f"`price_product`=%s, `sizes_json`=%s, "
                f"`edited_at`=CURRENT_TIMESTAMP, `updated_at`=CURRENT_TIMESTAMP, "
                f"`collect_stage`=IF(`collect_stage`=%s,%s,%s) "
                f"WHERE `user_id`=%s AND `nm_id`=%s",
                (
                    kopecks,
                    new_sizes,
                    COLLECT_STAGE_QUEUE,
                    COLLECT_STAGE_QUEUE,
                    COLLECT_STAGE_EDITED,
                    int(auth_user_id),
                    nmid,
                ),
            )
            if int(cur.rowcount or 0) <= 0:
                return False, "更新失败"
        conn.commit()
        return True, "保存成功"
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, f"保存失败: {e}"
    finally:
        try:
            conn.close()
        except Exception:
            pass


def admin_delete_collected_products(nm_ids: list[int]) -> tuple[bool, str, int]:
    """超管：物理删除总表，并清理用户工作表对应 nm。"""
    ids: list[int] = []
    for x in nm_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return False, "请选择要删除的商品", 0
    conn = _get_conn()
    if not conn:
        return False, "数据库连接失败", 0
    try:
        init_table(conn)
        ph = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM `{COLLECTED_PRODUCT_WH_TABLE}` WHERE `nm_id` IN ({ph})",
                tuple(ids),
            )
            cur.execute(f"DELETE FROM `{USER_ITEM_TABLE}` WHERE `nm_id` IN ({ph})", tuple(ids))
            cur.execute(f"DELETE FROM `{TABLE_NAME}` WHERE `nm_id` IN ({ph})", tuple(ids))
            n = int(cur.rowcount or 0)
        conn.commit()
        return True, "ok", n
    except Exception as e:
        return False, str(e), 0
    finally:
        try:
            conn.close()
        except Exception:
            pass
