# -*- coding: utf-8 -*-
"""
采集管理 Web：静态文件 + JSON API（采集列表、WB 店铺、用户注册/登录、用户关联店铺）。

在 wb_config.json 配置 db 后，在 wbweb 目录执行：

    python api_server.py

打开 http://127.0.0.1:8765/app/（Vue SPA 壳）或各 *.html 独立页。
"""
from __future__ import annotations

import base64
import copy
import json
import os
import re
import subprocess
import sys
import threading
import types
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from decimal import Decimal
from http import HTTPStatus
from typing import Any
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

_WEB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WEB_DIR not in sys.path:
    sys.path.insert(0, _WEB_DIR)
# 与 systemd Environment=PYTHONPATH=… 同理：wb 是「目录名即包名」的包，须把其父目录加入 path，
# 否则 import wb / from wb.xxx 会 No module named 'wb'；仅 _WEB_DIR 时只能 import wb_db 等同目录平铺模块。
_WB_PACKAGE_PARENT = os.path.dirname(_WEB_DIR)
if _WB_PACKAGE_PARENT not in sys.path:
    sys.path.insert(0, _WB_PACKAGE_PARENT)

WEB_ROOT = os.path.dirname(os.path.abspath(__file__))
if WEB_ROOT not in sys.path:
    sys.path.insert(0, WEB_ROOT)

# 供 wbweb.* 子模块 `import wbweb.api_server as api` 使用；桌面端用 importlib 加载时 __package__ 为空会导致相对导入失败。
if "wbweb" not in sys.modules:
    _wbweb_pkg = types.ModuleType("wbweb")
    _wbweb_pkg.__path__ = [WEB_ROOT]
    _wbweb_pkg.__package__ = "wbweb"
    sys.modules["wbweb"] = _wbweb_pkg
if __name__ == "__main__":
    sys.modules.setdefault("wbweb.api_server", sys.modules["__main__"])

from collected_save_fields import collect_product_delta_fields_from_request

# 编辑页本地上传视频（仅本机采集管理；需登录后通过 /api/product-video-file 拉流）
_MAX_PRODUCT_VIDEO_BYTES = 100 * 1024 * 1024
_ALLOWED_PRODUCT_VIDEO_EXT = {".mp4", ".webm", ".mov"}

# 编辑页本地上传商品图（images_json 存相对 API URL；需登录后通过 /api/product-image-file 读取）
_MAX_PRODUCT_IMAGE_BYTES = 8 * 1024 * 1024
_ALLOWED_PRODUCT_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}

# wb 包根目录（与 wbweb 同级），用于载入 subject_id_zh.json
_WB_PKG_ROOT = os.path.dirname(WEB_ROOT)


def _wbweb_runtime_log_path() -> str:
    """运行时错误日志（优先写入可执行文件同目录）。"""
    try:
        if getattr(sys, "frozen", False):
            return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "wb_web_runtime.log")
    except Exception:
        pass
    return os.path.join(WEB_ROOT, "wb_web_runtime.log")


_WBWEB_RUNTIME_LOG_MAX_BYTES = 10 * 1024 * 1024  # 10MB
_WBWEB_RUNTIME_LOG_BACKUP = 5


def _wbweb_runtime_log_rotate_if_large(path: str) -> None:
    """
    wb_web_runtime.log 由 _wbweb_log_line 每次 open-append-close 写入；没有自轮转能力。
    每次 append 前调一次：若当前 size ≥ 10MB，把 .log → .log.1（最多保留 5 份），旧的丢弃。
    """
    try:
        if not os.path.exists(path):
            return
        if os.path.getsize(path) < _WBWEB_RUNTIME_LOG_MAX_BYTES:
            return
        for i in range(_WBWEB_RUNTIME_LOG_BACKUP - 1, 0, -1):
            src_i = f"{path}.{i}"
            dst_i = f"{path}.{i + 1}"
            if os.path.exists(src_i):
                try:
                    os.replace(src_i, dst_i)
                except OSError:
                    pass
        try:
            os.replace(path, f"{path}.1")
        except OSError:
            pass
        oldest = f"{path}.{_WBWEB_RUNTIME_LOG_BACKUP}"
        if os.path.exists(oldest):
            try:
                os.remove(oldest)
            except OSError:
                pass
    except Exception:
        pass


def _wbweb_log_line(msg: str) -> None:
    try:
        p = _wbweb_runtime_log_path()
        _wbweb_runtime_log_rotate_if_large(p)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _wb_web_verbose() -> bool:
    """WB_WEB_VERBOSE=1：采集列表/角标/SQL 分页等逐请求调试输出。"""
    return (os.environ.get("WB_WEB_VERBOSE") or "").strip().lower() in ("1", "true", "yes", "on")


def _wb_web_access_log_mode() -> str:
    """
    WB_WEB_ACCESS_LOG：
    - off：不打印 HTTP 访问行
    - errors（默认）：仅 4xx/5xx，且忽略 favicon/.map/.well-known 等常见无效 404
    - all：与标准库一致，每条请求一行
    """
    v = (os.environ.get("WB_WEB_ACCESS_LOG") or "errors").strip().lower()
    if v in ("0", "off", "none", "no"):
        return "off"
    if v in ("1", "all", "full", "debug"):
        return "all"
    return "errors"


def _wb_web_http_log_status_and_line(combined: str) -> tuple[int | None, str]:
    """解析 log_message 的 format%args，形如 "GET /x HTTP/1.1" 200 -"""
    m = re.search(r" (\d{3}) -\s*$", combined)
    code = int(m.group(1)) if m else None
    return code, combined


def _wb_web_http_skip_error_log(combined: str, code: int) -> bool:
    """errors 模式下可忽略的 404（无对应静态文件、浏览器/开发工具探测）。"""
    if code != 404:
        return False
    low = combined.lower()
    return any(
        frag in low
        for frag in (
            "/favicon.ico",
            "/.well-known/",
            ".css.map",
            ".js.map",
        )
    )


def _wb_web_print_routes_on_startup() -> bool:
    return (os.environ.get("WB_WEB_HELP_ROUTES") or "").strip().lower() in ("1", "true", "yes", "on")


def _parse_v4_root_from_raw(raw) -> dict | None:
    """从 raw_json 字符串或 dict 解析为顶层 JSON 对象（限制长度避免超大解析）。"""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        if len(s) > 2 * 1024 * 1024:
            s = s[: 2 * 1024 * 1024]
        try:
            o = json.loads(s)
        except json.JSONDecodeError:
            return None
        return o if isinstance(o, dict) else None
    return None


def _v4_first_product(root: dict | None) -> dict | None:
    """v4/detail：取 products 第一項（兼容包在 data 下）。"""
    if not isinstance(root, dict):
        return None
    for prods in (root.get("products"),):
        if isinstance(prods, list):
            for x in prods:
                if isinstance(x, dict):
                    return x
    data = root.get("data")
    if isinstance(data, dict):
        prods = data.get("products")
        if isinstance(prods, list):
            for x in prods:
                if isinstance(x, dict):
                    return x
    return None


def _coerce_int_or_none(v):
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _merge_id_zh_dict(out: dict, path: str, label: str) -> None:
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            o = json.load(f)
        if not isinstance(o, dict):
            return
        for k, v in o.items():
            if v is None:
                continue
            s = str(v).strip()
            if s:
                out[str(k).strip()] = s
    except Exception as e:
        print(f"[api_server] {label} 读取失败: {e}", flush=True)


def _subject_id_zh_auto_paths() -> list[str]:
    """机翻 id→中文档优先顺序（存在则用，仅载入第一份避免混用）。"""
    return [
        os.path.join(_WB_PKG_ROOT, "wb_subject_catalog_deepseek_zh", "subject_id_zh_auto.json"),
        os.path.join(_WB_PKG_ROOT, "wb_subject_catalog_out3", "subject_id_zh_auto.json"),
    ]


def _linger_ie_export_disk_path(nm_count: int) -> str:
    """
    内衣导出在本机磁盘上的保存路径（与响应头 X-WB-Export-Saved-Path-B64 一致）。
    目录可用环境变量 WB_LINGERIE_EXPORT_DIR 覆盖；默认可用「文档」或「下载」下的 WB采集台导出。
    """
    env = (os.environ.get("WB_LINGERIE_EXPORT_DIR") or "").strip()
    if env:
        base = env
    else:
        home = os.path.expanduser("~")
        doc_root = os.path.join(home, "Documents")
        doc = os.path.join(doc_root, "WB采集台导出")
        dl = os.path.join(home, "Downloads", "WB采集台导出")
        base = doc if os.path.isdir(doc_root) else dl
    os.makedirs(base, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(base, f"wb_lingerie_{nm_count}sku_{ts}.xlsx")


def _open_local_export_file(path: str) -> None:
    """本机保存成功后用系统默认程序打开（如 Excel）；失败仅打日志。可用 WB_LINGERIE_EXPORT_NO_AUTO_OPEN=1 关闭。"""
    if (os.environ.get("WB_LINGERIE_EXPORT_NO_AUTO_OPEN") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return
    path = os.path.normpath(os.path.abspath(path))
    if not os.path.isfile(path):
        return
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path], close_fds=True)
        else:
            subprocess.Popen(["xdg-open", path], close_fds=True)
        print(f"[wbweb] 已尝试打开导出文件: {path}", flush=True)
    except OSError as e:
        print(f"[wbweb] 导出后打开文件失败: {e}", flush=True)


def _excel_task_store_path() -> str:
    """
    批量列队发布任务的本机持久化文件路径（JSON 数组）。
    与导出目录保持一致，便于用户定位。
    """
    base = os.path.dirname(_linger_ie_export_disk_path(1))
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "wb_excel_tasks.json")


def _excel_tasks_legacy_json_import_marker_path(uid: int) -> str:
    """标记「该用户已从 wb_excel_tasks.json 做过一次性迁移」，避免删光 MySQL 任务后再次从旧 JSON 复活数据。"""
    return os.path.join(
        os.path.dirname(_excel_task_store_path()),
        f".wb_excel_tasks_legacy_imported_{int(uid)}",
    )


def _excel_task_seq_path() -> str:
    """历史侧文件：与任务 JSON 同目录；新逻辑已将序号写入任务文件，此处仅作迁移/同步备份。"""
    return os.path.join(os.path.dirname(_excel_task_store_path()), "wb_excel_task_seq.json")


def _excel_task_seq_read() -> dict[str, int]:
    p = _excel_task_seq_path()
    try:
        if not os.path.isfile(p):
            return {}
        with open(p, "r", encoding="utf-8") as f:
            o = json.load(f)
        if not isinstance(o, dict):
            return {}
        out: dict[str, int] = {}
        for k, v in o.items():
            ks = str(k).strip()
            if len(ks) != 8 or not ks.isdigit():
                continue
            try:
                iv = int(v)
            except (TypeError, ValueError):
                continue
            if iv >= 0:
                out[ks] = iv
        return out
    except Exception:
        return {}


def _excel_task_seq_write(data: dict[str, int]) -> None:
    p = _excel_task_seq_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _excel_task_max_suffix_in_tasks(tasks: list, day: str) -> int:
    """从任务列表解析 YYYYMMDD + 数字后缀 的当日最大后缀（不含日期 8 位）。"""
    max_n = 0
    for t in tasks:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("task_id") or "").strip()
        if not tid.isdigit() or not tid.startswith(day) or len(tid) <= 8:
            continue
        suf = tid[8:]
        if suf.isdigit():
            max_n = max(max_n, int(suf))
    return max_n


def _excel_tasks_merge_seq_from_task_ids(tasks: list, seq_by_day: dict[str, int]) -> None:
    """根据已有 task_id 推高各日序号，避免从旧「纯数组」文件迁移时 seq 为空导致重用 001。"""
    for t in tasks:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("task_id") or "").strip()
        if len(tid) <= 8 or not tid.isdigit():
            continue
        day = tid[:8]
        suf = tid[8:]
        if not suf.isdigit():
            continue
        try:
            n = int(suf)
        except ValueError:
            continue
        if n >= 0:
            seq_by_day[day] = max(seq_by_day.get(day, 0), n)


def _excel_tasks_load_store() -> dict[str, Any]:
    """
    批量列队发布任务持久化：统一对象结构，内含任务列表与按日序号，避免仅依赖旁路 seq 文件导致删除任务后从 001 重来。

    兼容旧版「纯 JSON 数组」任务文件；并与 wb_excel_task_seq.json 合并（取各日 max）。
    """
    # 已迁移到 MySQL：保留该函数名供旧调用点使用（返回 tasks 列表；seq 不再使用）。
    # 仍读取旧 JSON 仅用于一次性迁移（库为空时导入）。
    try:
        import wb_db
    except Exception:
        return {"tasks": [], "seq_by_day": {}}
    try:
        # 若库中已有数据，直接返回
        # 注意：此函数无法拿到 uid，因此迁移/读取在 _excel_tasks_read_all 里按用户处理。
        return {"tasks": [], "seq_by_day": {}}
    except Exception:
        return {"tasks": [], "seq_by_day": {}}


def _excel_tasks_save_store(store: dict[str, Any]) -> None:
    p = _excel_task_store_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tasks = store.get("tasks") or []
    if not isinstance(tasks, list):
        tasks = []
    seq_by_day = store.get("seq_by_day") or {}
    if not isinstance(seq_by_day, dict):
        seq_by_day = {}
    clean_seq: dict[str, int] = {}
    for k, v in seq_by_day.items():
        ks = str(k).strip()
        if len(ks) != 8 or not ks.isdigit():
            continue
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv >= 0:
            clean_seq[ks] = iv
    body = {
        "version": 1,
        "excel_task_seq_by_day": clean_seq,
        "tasks": tasks,
    }
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    try:
        _excel_task_seq_write(dict(clean_seq))
    except Exception:
        pass


def _excel_tasks_read_all() -> list[dict]:
    # 兼容旧调用：此处仍要求调用方在 handler 场景下使用 _excel_tasks_read_all_for_user(uid)。
    return []


def _excel_tasks_read_all_for_user(uid: int) -> list[dict]:
    """
    从 MySQL 读取当前用户的任务列表（updated_at 倒序）。
    仅使用数据库：不再从本机 wb_excel_tasks.json 迁移/复活任务，避免“删除后重启又恢复”。
    """
    try:
        import wb_db
    except Exception:
        return []
    try:
        tasks, err = wb_db.excel_tasks_list_for_user(int(uid), limit=2000)
    except Exception:
        tasks, err = ([], "读取失败")
    if err:
        return []
    return list(tasks)


def _excel_tasks_write_all(tasks: list[dict]) -> None:
    # 已迁移到 MySQL：批量覆盖写入（逐条 upsert）。
    try:
        import wb_db
    except Exception:
        return
    mutated = False
    for t in tasks or []:
        if not isinstance(t, dict):
            continue
        try:
            ok, _err = wb_db.excel_task_upsert(t)
            if ok:
                mutated = True
        except Exception:
            continue
    if mutated:
        _excel_tasks_nm_id_set_cache_clear()


def _wb_first_photo_url_from_layer(layer: dict) -> str:
    if not isinstance(layer, dict):
        return ""
    ph = layer.get("photos")
    if ph is None:
        ph = layer.get("Photos")
    if not isinstance(ph, list) or not ph:
        return ""
    first = ph[0]
    if isinstance(first, str) and first.strip().startswith("http"):
        return first.strip()
    if isinstance(first, dict):
        for k in ("big", "c516x688", "c246x328", "square", "hq", "tm"):
            u = first.get(k)
            if u and str(u).strip().startswith("http"):
                return str(u).strip()
    return ""


def _wb_pick_variant_for_seller_nm(card: dict, seller_nm_id: int) -> dict | None:
    from wb_api import _extract_variants_from_card

    try:
        target = int(seller_nm_id)
    except (TypeError, ValueError):
        return None
    if target <= 0:
        return None
    variants = _extract_variants_from_card(card)
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") if v.get("nmID") is not None else v.get("nmId")
        try:
            if int(nid) == target:
                return v
        except (TypeError, ValueError):
            continue
    if len(variants) == 1 and isinstance(variants[0], dict):
        return variants[0]
    return None


def _wb_seller_card_to_excel_expand_item(
    *,
    local_nm_id: int,
    seller_nm_id: int | None,
    seller_sid: str,
    card: dict | None,
    fetch_err: str,
    finished_at: str | None,
) -> dict[str, Any]:
    from wb_api import _extract_subject_id_from_card, _imt_id_from_seller_card

    sid_s = str(seller_sid or "").strip()
    snm_out = int(seller_nm_id) if seller_nm_id is not None and int(seller_nm_id) > 0 else None
    pshops: list[dict[str, Any]] = []
    if sid_s and snm_out:
        pshops.append({"seller_sid": sid_s, "seller_nm_id": snm_out})

    base: dict[str, Any] = {
        "nm_id": int(local_nm_id),
        "root_id": None,
        "imt_id": None,
        "sku": str(local_nm_id),
        "title": "",
        "thumb": "",
        "price_display": "—",
        "status": "已发布",
        "remark": "店铺数据（WB）",
        "time": (finished_at or "").strip() or "—",
        "edited_time": None,
        "published_at": None,
        "published_shops": pshops,
        "published_by_username": None,
        "claimed_time": None,
        "creator": None,
        "collect_login_username": None,
        "collect_shop_trade_mark": None,
        "claimed_seller_sid": sid_s or None,
        "claim_status": 2,
        "claimed_warehouse_id": None,
        "claimed_warehouse_name": None,
        "pending_stock_amount": None,
        "publish_seller_nm_id": snm_out,
        "subject_id": None,
        "subject_display": "—",
        "collect_origin": None,
        "in_my_collection": None,
        "can_batch_collect": None,
        "collect_price_display": "—",
        "collect_price_rub": None,
        "collect_price_cny": None,
        "publish_fail_reason": None,
        "publish_failed_at": None,
        "publish_price_rub": None,
        "publish_price_cny": None,
        "collect_time_display": None,
    }

    if not snm_out:
        base["title"] = (fetch_err or "无卖家 nmID")[:500] or "无卖家 nmID"
        return base

    if not isinstance(card, dict):
        base["title"] = (fetch_err or "未拉到店铺卡片")[:500] or "未拉到店铺卡片"
        return base

    variant = _wb_pick_variant_for_seller_nm(card, snm_out)
    layer: dict = variant if isinstance(variant, dict) else card
    title = str(layer.get("title") or card.get("title") or "").strip()
    base["title"] = title or f"nmID {snm_out}"
    base["thumb"] = _wb_first_photo_url_from_layer(layer) or _wb_first_photo_url_from_layer(card)

    imt = _imt_id_from_seller_card(card)
    if imt is not None:
        base["imt_id"] = int(imt)

    sid_sub = _extract_subject_id_from_card(card)
    if sid_sub is not None:
        base["subject_id"] = int(sid_sub)
    sub_name = card.get("subjectName") or card.get("subject_name") or card.get("subject")
    if isinstance(sub_name, str) and sub_name.strip():
        base["subject_display"] = sub_name.strip()[:500]
    elif base["subject_id"] is not None:
        base["subject_display"] = str(base["subject_id"])

    return base


def _merge_excel_publish_snapshot_into_items(
    items: list[dict[str, Any]],
    publish_snapshot: Any,
) -> None:
    """把任务 publish_snapshot 按 nm_id 合并到展开行，供前端「发布结果」列展示。"""
    if not isinstance(items, list) or not isinstance(publish_snapshot, list):
        return
    by_nm: dict[int, dict[str, Any]] = {}
    for row in publish_snapshot:
        if not isinstance(row, dict):
            continue
        try:
            nmid = int(row.get("nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nmid > 0:
            by_nm[nmid] = row
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            nid = int(it.get("nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nid <= 0:
            continue
        ent = by_nm.get(nid)
        if not isinstance(ent, dict):
            continue
        rok = bool(ent.get("row_ok"))
        it["excel_publish_row_ok"] = rok
        it["excel_publish_stock_ok"] = ent.get("stock_ok")
        it["excel_publish_prices_discount_ok"] = ent.get("prices_discount_ok")
        it["excel_publish_media_save_ok"] = ent.get("media_save_ok")
        err = str(ent.get("row_error") or "").strip()
        it["excel_publish_row_error"] = err[:500]
        vc = str(ent.get("vendor_code") or "").strip()
        if vc:
            it["excel_publish_vendor_code"] = vc[:256]
        parts: list[str] = []
        if rok:
            plog = str(ent.get("prices_discount_log") or "")
            if ent.get("prices_discount_ok") is False or (
                "prices/discount 批量失败" in plog or "生成 upload/task 参数失败" in plog
            ):
                parts.append("折扣失败")
            if ent.get("stock_ok") is False:
                parts.append("库存失败")
            if ent.get("media_save_ok") is False:
                parts.append("挂图失败")
        it["excel_publish_detail_hint"] = "；".join(parts)[:400]


def _excel_task_publish_snapshot_for_seller_sid(
    hit: dict[str, Any], seller_sid: str
) -> list[dict[str, Any]] | None:
    """
    行级发布快照：新任务按店铺分桶 publish_snapshots_by_seller_sid；
    仅有全局 publish_snapshot 的旧任务仍读 publish_snapshot。
    若已有多店铺分桶但当前 sid 无记录，返回 []（不把「最后一次发布」错套到未发布的店铺）。
    未传 seller_sid 且存在分桶时退回全局 publish_snapshot（兼容旧请求未带店铺）。
    """
    sid = str(seller_sid or "").strip()
    by_shop = hit.get("publish_snapshots_by_seller_sid")
    if isinstance(by_shop, dict) and by_shop:
        if not sid:
            snap0 = hit.get("publish_snapshot")
            return snap0 if isinstance(snap0, list) else None
        snap = by_shop.get(sid)
        if snap is None:
            for k, v in by_shop.items():
                if str(k).strip() == sid and isinstance(v, list):
                    snap = v
                    break
        return snap if isinstance(snap, list) else []
    snap = hit.get("publish_snapshot")
    return snap if isinstance(snap, list) else None


def _excel_task_list_row_overlay_shop_view(row: dict[str, Any], seller_sid: str) -> None:
    """列表行在带 seller_sid 查询时，用该店铺快照覆盖 success/fail/库存失败/状态（与展开列一致）。"""
    sid = str(seller_sid or "").strip()
    if not sid:
        return
    by_shop = row.get("publish_snapshots_by_seller_sid")
    if not isinstance(by_shop, dict) or not by_shop:
        return
    snap = by_shop.get(sid)
    if snap is None:
        for k, v in by_shop.items():
            if str(k).strip() == sid and isinstance(v, list):
                snap = v
                break
    if snap is None:
        snap = []
    if not isinstance(snap, list):
        return
    try:
        tot_i = int(row.get("total") or 0)
    except (TypeError, ValueError):
        tot_i = 0
    if tot_i <= 0:
        nms = row.get("nm_ids")
        if isinstance(nms, list) and nms:
            tot_i = len(nms)
    if tot_i <= 0:
        tot_i = len(snap)
    if not snap:
        row["inventory_fail_count"] = 0
        row["success_count"] = 0
        row["fail_count"] = int(max(0, tot_i))
        if tot_i > 0:
            row["status"] = "failed"
        return
    ok_n = sum(1 for s in snap if isinstance(s, dict) and bool(s.get("row_ok")))
    fail_n = max(0, tot_i - ok_n)
    inv_fail_n = sum(
        1
        for s in snap
        if isinstance(s, dict) and bool(s.get("row_ok")) and s.get("stock_ok") is False
    )
    row["inventory_fail_count"] = int(inv_fail_n)
    row["success_count"] = int(ok_n)
    row["fail_count"] = int(fail_n)
    if ok_n <= 0:
        row["status"] = "failed"
    elif ok_n >= tot_i:
        row["status"] = "partial_success" if inv_fail_n > 0 else "success"
    else:
        row["status"] = "partial_success"
    if str(row.get("status") or "").strip().lower() == "success" and inv_fail_n > 0:
        row["status"] = "partial_success"


def _excel_task_expand_items_from_wb(
    *,
    token: str,
    seller_sid: str,
    nm_ids: list[int],
    publish_snapshot: list[dict[str, Any]] | None,
    finished_at: str | None,
    uid: int,
) -> tuple[list[dict[str, Any]], str]:
    """按任务 nm 顺序，用卖家 nmID 拉 WB get/cards/list 单卡，组装列表项（不读本地采集行正文）。"""
    import wb_api
    import wb_auth_db
    import wb_db

    sid_s = str(seller_sid or "").strip()
    if not sid_s:
        return [], "缺少 seller_sid（请在左侧栏选择店铺后重试展开）"
    if not wb_auth_db.user_has_shop_sid(int(uid), sid_s):
        return [], "无权使用该店铺"
    if not token:
        return [], "该店铺未配置 API Token，无法拉取店铺商品数据"

    by_nm: dict[int, dict[str, Any]] = {}
    if isinstance(publish_snapshot, list):
        for row in publish_snapshot:
            if not isinstance(row, dict):
                continue
            try:
                nmid = int(row.get("nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if nmid > 0:
                by_nm[nmid] = row

    # 旧任务无 snapshot：仅从库读取 publish_seller_nm_id（不取标题/图片等本地字段）
    need_nm = [n for n in nm_ids if n > 0 and n not in by_nm]
    if need_nm:
        rows_m = wb_db.get_collected_products_by_nm_ids(need_nm, auth_user_id=int(uid))
        for nmid in need_nm:
            r = rows_m.get(nmid)
            ps = r.get("publish_seller_nm_id") if isinstance(r, dict) else None
            try:
                ps_i = int(ps) if ps is not None and str(ps).strip() != "" else 0
            except (TypeError, ValueError):
                ps_i = 0
            by_nm[nmid] = {
                "nm_id": nmid,
                "seller_nm_id": ps_i if ps_i > 0 else None,
                "vendor_code": "",
                "row_ok": ps_i > 0,
                "row_error": "" if ps_i > 0 else "无 publish_seller_nm_id",
            }

    max_pages = 5
    try:
        max_pages = int((os.environ.get("WB_EXCEL_EXPAND_FIND_CARD_MAX_PAGES") or "5").strip() or "5")
    except ValueError:
        max_pages = 5
    max_pages = max(1, min(max_pages, 30))
    # WB OpenAPI 对「每卖家」有全局限流；并发拉 100 张卡会触发 HTTP 429（见控制台 too many requests）
    # 默认串行 + 间隔；可用 WB_EXCEL_EXPAND_WB_CONCURRENCY=2 略提速（仍可能 429，风险自负）
    try:
        inter_gap = float((os.environ.get("WB_EXCEL_EXPAND_INTER_REQUEST_SLEEP_SEC") or "0.25").strip() or "0.25")
    except ValueError:
        inter_gap = 0.25
    inter_gap = max(0.0, min(inter_gap, 5.0))
    try:
        workers = int((os.environ.get("WB_EXCEL_EXPAND_WB_CONCURRENCY") or "1").strip() or "1")
    except ValueError:
        workers = 1
    workers = max(1, min(workers, 4))

    jobs: list[tuple[int, int | None]] = []
    for nmid in nm_ids:
        if nmid <= 0:
            continue
        ent = by_nm.get(nmid) or {}
        snm = ent.get("seller_nm_id")
        try:
            snm_i = int(snm) if snm is not None and str(snm).strip() != "" else None
        except (TypeError, ValueError):
            snm_i = None
        if snm_i is not None and snm_i <= 0:
            snm_i = None
        jobs.append((nmid, snm_i))

    results: dict[int, tuple[dict | None, str]] = {}

    def _is_rate_limited_err(err_s: str) -> bool:
        t = (err_s or "").lower()
        return "429" in err_s or "too many" in t or "limiter" in t or "461" in err_s

    def _fetch_one(nmid: int, snm_i: int) -> tuple[dict | None, str]:
        max_429 = 6
        last_err = ""
        for att in range(max_429):
            card, err = wb_api._find_seller_card_by_nm(token, int(snm_i), max_pages=max_pages)
            if isinstance(card, dict):
                return card, ""
            last_err = str(err or "")
            if _is_rate_limited_err(last_err) and att + 1 < max_429:
                time.sleep(min(8.0, 0.8 * (2**att)))
                continue
            break
        return None, last_err or "拉取店铺卡片失败"

    if workers == 1:
        for ji, job in enumerate(jobs):
            nmid, snm_i = job
            if not snm_i:
                results[nmid] = (None, "无卖家 nmID")
                continue
            card, err = _fetch_one(nmid, int(snm_i))
            results[nmid] = ((card if isinstance(card, dict) else None), err)
            if ji + 1 < len(jobs) and inter_gap > 0:
                time.sleep(inter_gap)
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _fetch_job(job: tuple[int, int | None]) -> tuple[int, dict | None, str]:
            nmid, snm_i = job
            if not snm_i:
                return nmid, None, "无卖家 nmID"
            card, err = _fetch_one(nmid, int(snm_i))
            return nmid, (card if isinstance(card, dict) else None), err

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_fetch_job, j) for j in jobs]
            for fut in as_completed(futs):
                nmid, card, err = fut.result()
                results[nmid] = (card, err)

    out: list[dict[str, Any]] = []
    for nmid in nm_ids:
        if nmid <= 0:
            continue
        ent = by_nm.get(nmid) or {}
        snm_raw = ent.get("seller_nm_id")
        try:
            snm_i = int(snm_raw) if snm_raw is not None and str(snm_raw).strip() != "" else None
        except (TypeError, ValueError):
            snm_i = None
        if snm_i is not None and snm_i <= 0:
            snm_i = None
        card, err = results.get(nmid, (None, ""))
        msg = err or (str(ent.get("row_error") or "") if not snm_i else "")
        out.append(
            _wb_seller_card_to_excel_expand_item(
                local_nm_id=nmid,
                seller_nm_id=snm_i,
                seller_sid=sid_s,
                card=card,
                fetch_err=msg,
                finished_at=finished_at,
            )
        )
    return out, ""


def _excel_task_allocate_id(store: dict[str, Any]) -> str:
    """在已 load 的 store 上分配新 task_id（只改内存中的 seq_by_day，须由调用方 save_store）。"""
    # 迁移到 MySQL 后由 wb_db.excel_task_allocate_id 负责分配；此处仅保留旧签名避免误用。
    day = datetime.now().strftime("%Y%m%d")
    return day + "001"


# 同一进程内短 TTL：「已编辑」列表与 collected-counts 常连续调用，避免重复扫任务表。
_excel_nm_id_set_cache: dict[int, tuple[float, frozenset[int]]] = {}
_EXCEL_NM_SET_CACHE_TTL_SEC = 4.0


def _excel_tasks_nm_id_set_cache_clear() -> None:
    _excel_nm_id_set_cache.clear()


def _excel_tasks_nm_id_set_for_user(user_id: int) -> set[int]:
    """当前账号的批量列队发布任务中包含的 nm_id 集合（用于从「已编辑」列表中隐藏）。"""
    import time

    uid = int(user_id)
    now = time.monotonic()
    ent = _excel_nm_id_set_cache.get(uid)
    if ent is not None and (now - ent[0]) < _EXCEL_NM_SET_CACHE_TTL_SEC:
        return set(ent[1])
    out: set[int] = set()
    for t in _excel_tasks_read_all_for_user(uid):
        if not isinstance(t, dict):
            continue
        if int(t.get("created_by") or 0) != uid:
            continue
        raw = t.get("nm_ids")
        if not isinstance(raw, list):
            continue
        for x in raw:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0:
                out.add(n)
    fs = frozenset(out)
    _excel_nm_id_set_cache[uid] = (now, fs)
    return set(fs)


def _excel_tasks_remove_nm_ids_everywhere(nm_ids: list[int]) -> int:
    """从所有批量列队发布任务中移除指定 nm_id；返回发生变化的任务数。"""
    if not nm_ids:
        return 0
    rm = {int(x) for x in nm_ids if int(x) > 0}
    if not rm:
        return 0
    # 该函数在“批量删除采集记录”时被调用；这里没有 uid 入参，无法安全只修改当前用户的数据。
    # 为避免越权改动，改为不执行（返回 0）。
    tasks: list[dict] = []
    changed = 0
    kept: list[dict] = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        raw = t.get("nm_ids")
        if not isinstance(raw, list):
            kept.append(t)
            continue
        before = [int(x) for x in raw if isinstance(x, (int, float, str)) and str(x).isdigit()]
        after = [x for x in before if int(x) not in rm]
        if len(after) != len(before):
            changed += 1
            t["nm_ids"] = after
        # 任务被清空则直接丢弃
        if after:
            kept.append(t)
    if changed:
        _excel_tasks_write_all(kept)
    return changed


def _load_subject_id_zh_map() -> dict:
    """subject_id（字符串键）-> 中文名。先载入机翻库，再用 subject_id_zh.json 覆盖（手工优先）。"""
    out: dict = {}
    for auto_path in _subject_id_zh_auto_paths():
        if os.path.isfile(auto_path):
            _merge_id_zh_dict(out, auto_path, "subject_id_zh_auto.json")
            break
    manual_path = os.path.join(_WB_PKG_ROOT, "subject_id_zh.json")
    _merge_id_zh_dict(out, manual_path, "subject_id_zh.json")
    return out


# 仅从 MySQL wb_subject_nodes 载入类目（无 JSON / 无 WB object-all 兜底）
_CATALOG_DB_NODES: dict[int, dict] | None = None
# 首次读库失败时**不要**把空结果写入 _CATALOG_DB_NODES，否则与列表页（每次 SQL JOIN 同表）表现不一致且只能重启恢复。
_CATALOG_LOAD_FAIL_UNTIL_MONO: float = 0.0
_CATALOG_LOAD_RETRY_SEC = 15.0


def _load_wb_catalog_nodes_dict() -> dict[int, dict]:
    """id -> 节点；仅来自表 wb_subject_nodes；成功后才进程内缓存。"""
    global _CATALOG_DB_NODES, _CATALOG_LOAD_FAIL_UNTIL_MONO
    import time

    now = time.monotonic()
    if _CATALOG_DB_NODES is not None:
        return _CATALOG_DB_NODES
    if now < _CATALOG_LOAD_FAIL_UNTIL_MONO:
        return {}
    try:
        from wb_db import load_wb_subject_nodes_dict

        d = load_wb_subject_nodes_dict()
        if d:
            _CATALOG_DB_NODES = d
            print(
                f"[api_server] 类目库: MySQL wb_subject_nodes ({len(_CATALOG_DB_NODES)} 条)",
                flush=True,
            )
        else:
            print("[api_server] 类目库: MySQL 无数据或连接失败（不读 JSON）；将稍后重试", flush=True)
            _CATALOG_LOAD_FAIL_UNTIL_MONO = now + _CATALOG_LOAD_RETRY_SEC
            return {}
    except Exception as e:
        print(f"[api_server] 类目库加载失败: {e}", flush=True)
        _CATALOG_LOAD_FAIL_UNTIL_MONO = now + _CATALOG_LOAD_RETRY_SEC
        return {}
    return _CATALOG_DB_NODES


# 常见 WB 俄语类目/entity 名 -> 简体中文（键为小写俄语，便于匹配）
_ENTITY_RU_ZH_BUILTIN: dict[str, str] = {
    "футболки": "T恤",
    "футболка": "T恤",
    "рубашки": "衬衫",
    "рубашка": "衬衫",
    "брюки": "长裤",
    "брюка": "长裤",
    "джинсы": "牛仔裤",
    "шорты": "短裤",
    "платья": "连衣裙",
    "платье": "连衣裙",
    "юбки": "半身裙",
    "юбка": "半身裙",
    "куртки": "夹克",
    "куртка": "夹克",
    "пальто": "大衣",
    "плащи": "风衣",
    "плащ": "风衣",
    "свитеры": "毛衣",
    "свитер": "毛衣",
    "худи": "连帽卫衣",
    "толстовки": "卫衣",
    "толстовка": "卫衣",
    "обувь": "鞋靴",
    "кроссовки": "运动鞋",
    "ботинки": "靴子",
    "сапоги": "长靴",
    "сумки": "包袋",
    "сумка": "包袋",
    "рюкзаки": "双肩包",
    "рюкзак": "双肩包",
    "нижнее белье": "内衣",
    "носки": "袜子",
    "носк": "袜子",
    "головные уборы": "帽子",
    "шапки": "针织帽",
    "шапка": "针织帽",
    "кепки": "棒球帽",
    "кепка": "棒球帽",
    "аксессуары": "配饰",
    "украшения": "首饰",
    "часы": "手表",
    "очки": "眼镜",
}


def _load_entity_ru_to_zh_map() -> dict[str, str]:
    """
    俄语类目显示名 -> 中文。合并内置表与 entity_ru_to_zh.json（文件覆盖同名键）。
    JSON 键为俄语原文（任意大小写），值为中文。
    """
    out = dict(_ENTITY_RU_ZH_BUILTIN)
    path = os.path.join(_WB_PKG_ROOT, "entity_ru_to_zh.json")
    if not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8") as f:
            o = json.load(f)
        if not isinstance(o, dict):
            return out
        for k, v in o.items():
            if k is None or v is None:
                continue
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                out[ks.casefold()] = vs
    except Exception as e:
        print(f"[api_server] entity_ru_to_zh.json 读取失败: {e}", flush=True)
    return out


def _lookup_ru_entity_zh(name: str | None, ru_map: dict[str, str]) -> str | None:
    if not name or not str(name).strip():
        return None
    key = str(name).strip().casefold()
    return ru_map.get(key)


def _norm_object_all_item(it: dict) -> tuple[int | None, str]:
    """解析 object/all 单条为 (subjectId, 展示名)。"""
    sid = None
    for k in ("subjectID", "subjectId", "id"):
        v = it.get(k)
        if v is not None:
            try:
                sid = int(v)
                break
            except (TypeError, ValueError):
                continue
    name = ""
    for k in ("subjectName", "name", "title"):
        v = it.get(k)
        if isinstance(v, str) and v.strip():
            name = v.strip()
            break
    return sid, name


def _build_category_display(
    subject_id,
    entity: str,
    name_zh: str | None,
    name_api: str | None,
) -> str:
    """有中文则只显示中文，避免界面混用俄语。"""
    if name_zh and str(name_zh).strip():
        return str(name_zh).strip()
    if name_api and str(name_api).strip():
        return str(name_api).strip()
    if entity and str(entity).strip():
        return str(entity).strip()
    if subject_id is not None:
        return f"类目 ID {subject_id}"
    return ""


def _json_default(o):
    """让 json.dumps 支持 PyMySQL 常见的 Decimal / 日期类型。"""
    if isinstance(o, Decimal):
        if o % 1 == 0:
            try:
                return int(o)
            except (ValueError, OverflowError):
                return float(o)
        return float(o)
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, date):
        return o.isoformat()
    if isinstance(o, (bytes, bytearray)):
        return o.decode("utf-8", errors="replace")
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


# 店铺商品同步进度（内存，单进程；重启后丢失）
_SYNC_STATE_LOCK = threading.Lock()
_SYNC_PROGRESS: dict[int, dict] = {}
_SYNC_ACTIVE_SHOP: dict[tuple[int, str], int] = {}

# 店铺仓库库存同步（run_id 自 1_000_000_001 起，与 MySQL 商品同步 run_id 区分）
_STOCK_SYNC_LOCK = threading.Lock()
_STOCK_SYNC_PROGRESS: dict[int, dict] = {}
_STOCK_ACTIVE_SHOP: dict[tuple[int, str], int] = {}
_STOCK_RUN_SEQ = 0

# 店铺 Цены и скидки 价格快照同步（run_id 自 2_000_000_001 起，与库存同步区分）
_PRICE_SYNC_LOCK = threading.Lock()
_PRICE_SYNC_PROGRESS: dict[int, dict] = {}
_PRICE_ACTIVE_SHOP: dict[tuple[int, str], int] = {}
_PRICE_RUN_SEQ = 0

# 轮询进度接口去重：仅当 note/计数变化时打一行，避免刷屏
_STOCK_SYNC_POLL_SIG: dict[int, str] = {}
_PRICE_SYNC_POLL_SIG: dict[int, str] = {}


class _RunSeq:
    def __init__(self, base: int, start: int = 0):
        self.base = int(base)
        self.value = int(start)

    def alloc(self, lock: threading.Lock) -> int:
        with lock:
            self.value += 1
            return int(self.base + self.value)


def _memjob_peek_active_run_id(
    lock: threading.Lock,
    active_shop: dict[tuple[int, str], int],
    progress: dict[int, dict],
    user_id: int,
    seller_sid: str,
) -> int | None:
    key = (int(user_id), (seller_sid or "").strip())
    with lock:
        rid = active_shop.get(key)
        if rid is None:
            return None
        p = progress.get(int(rid))
        if p and p.get("phase") == "running":
            return int(rid)
        return None


def _memjob_progress_init(
    lock: threading.Lock,
    progress: dict[int, dict],
    run_id: int,
    initial: dict,
) -> None:
    with lock:
        progress[int(run_id)] = dict(initial or {})


def _memjob_progress_upsert(
    lock: threading.Lock,
    progress: dict[int, dict],
    run_id: int,
    **kwargs,
) -> None:
    with lock:
        d = progress.setdefault(int(run_id), {})
        d.update(kwargs)


def _memjob_register_shop_run(
    lock: threading.Lock,
    active_shop: dict[tuple[int, str], int],
    user_id: int,
    seller_sid: str,
    run_id: int,
) -> None:
    key = (int(user_id), (seller_sid or "").strip())
    with lock:
        active_shop[key] = int(run_id)


def _memjob_clear_shop_run(
    lock: threading.Lock,
    active_shop: dict[tuple[int, str], int],
    user_id: int,
    seller_sid: str,
    run_id: int,
) -> None:
    key = (int(user_id), (seller_sid or "").strip())
    with lock:
        if active_shop.get(key) == int(run_id):
            del active_shop[key]


def _wb_stock_sync_log_poll(run_id: int, running: bool, phase: str, p: dict) -> None:
    tot = int(p.get("total_rows") or 0)
    up = int(p.get("updated_rows") or 0)
    el = float(p.get("elapsed_sec") or 0)
    note = str(p.get("note") or "").replace("\n", " ").strip()[:100]
    sid = str(p.get("seller_sid") or "").strip()
    sid_short = (sid[:8] + "…") if len(sid) > 10 else sid
    sig = f"{running}|{phase}|{tot}|{up}|{note}"
    if _STOCK_SYNC_POLL_SIG.get(run_id) == sig:
        return
    _STOCK_SYNC_POLL_SIG[run_id] = sig
    tag = "进行中" if running else "结束"
    print(
        f"[wb_stock_sync] 取回进度 run_id={run_id} {tag} total={tot} 写库={up} {el:.0f}s sid={sid_short} | {note}",
        flush=True,
    )
    if not running:
        _STOCK_SYNC_POLL_SIG.pop(run_id, None)


def _wb_price_sync_log_poll(run_id: int, running: bool, phase: str, p: dict) -> None:
    pr = int(p.get("processed_rows") or 0)
    tot = int(p.get("total_rows") or 0)
    up = int(p.get("updated_rows") or 0)
    el = float(p.get("elapsed_sec") or 0)
    note = str(p.get("note") or "").replace("\n", " ").strip()[:100]
    sid = str(p.get("seller_sid") or "").strip()
    sid_short = (sid[:8] + "…") if len(sid) > 10 else sid
    # 进行中：按每 100 个 nm + 每 30s 分桶，避免轮询 800ms 反复打同一量级日志
    if running:
        pr_b = (pr // 100) * 100 if pr > 0 else 0
        el_b = int(el) // 30
        sig = f"run|{phase}|{pr_b}|{tot}|{el_b}"
    else:
        sig = f"done|{phase}|{pr}|{tot}|{up}|{note}"
    if _PRICE_SYNC_POLL_SIG.get(run_id) == sig:
        return
    _PRICE_SYNC_POLL_SIG[run_id] = sig
    tag = "进行中" if running else "结束"
    print(
        f"[wb_price_sync] 取回进度 run_id={run_id} {tag} {pr}/{tot}nm 写库={up} {el:.0f}s sid={sid_short} | {note}",
        flush=True,
    )
    if not running:
        _PRICE_SYNC_POLL_SIG.pop(run_id, None)


def _sync_peek_active_run_id(user_id: int, seller_sid: str) -> int | None:
    return _memjob_peek_active_run_id(_SYNC_STATE_LOCK, _SYNC_ACTIVE_SHOP, _SYNC_PROGRESS, user_id, seller_sid)


def _sync_progress_init(run_id: int, user_id: int, shop_id: int, seller_sid: str) -> None:
    _memjob_progress_init(
        _SYNC_STATE_LOCK,
        _SYNC_PROGRESS,
        run_id,
        {
            "user_id": int(user_id),
            "shop_id": int(shop_id),
            "seller_sid": (seller_sid or "").strip(),
            "phase": "running",
            "page": 0,
            "total_fetched": 0,
            "total_upsert": 0,
            "total_failed": 0,
            "note": "正在准备同步…",
            "elapsed_sec": 0.0,
        },
    )


def _sync_progress_upsert(run_id: int, **kwargs) -> None:
    _memjob_progress_upsert(_SYNC_STATE_LOCK, _SYNC_PROGRESS, run_id, **kwargs)


def _sync_register_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_register_shop_run(_SYNC_STATE_LOCK, _SYNC_ACTIVE_SHOP, user_id, seller_sid, run_id)


def _sync_clear_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_clear_shop_run(_SYNC_STATE_LOCK, _SYNC_ACTIVE_SHOP, user_id, seller_sid, run_id)


_STOCK_RUN_SEQ = _RunSeq(1_000_000_000, 0)


def _alloc_stock_sync_run_id() -> int:
    return _STOCK_RUN_SEQ.alloc(_STOCK_SYNC_LOCK)


def _stock_sync_peek_active_run_id(user_id: int, seller_sid: str) -> int | None:
    return _memjob_peek_active_run_id(_STOCK_SYNC_LOCK, _STOCK_ACTIVE_SHOP, _STOCK_SYNC_PROGRESS, user_id, seller_sid)


def _stock_sync_progress_init(run_id: int, user_id: int, shop_id: int, seller_sid: str) -> None:
    _memjob_progress_init(
        _STOCK_SYNC_LOCK,
        _STOCK_SYNC_PROGRESS,
        run_id,
        {
            "user_id": int(user_id),
            "shop_id": int(shop_id),
            "seller_sid": (seller_sid or "").strip(),
            "phase": "running",
            "note": "正在准备…",
            "elapsed_sec": 0.0,
            "updated_rows": 0,
            "total_rows": 0,
        },
    )


def _stock_sync_progress_upsert(run_id: int, **kwargs) -> None:
    _memjob_progress_upsert(_STOCK_SYNC_LOCK, _STOCK_SYNC_PROGRESS, run_id, **kwargs)


def _stock_sync_register_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_register_shop_run(_STOCK_SYNC_LOCK, _STOCK_ACTIVE_SHOP, user_id, seller_sid, run_id)


def _stock_sync_clear_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_clear_shop_run(_STOCK_SYNC_LOCK, _STOCK_ACTIVE_SHOP, user_id, seller_sid, run_id)


_PRICE_RUN_SEQ = _RunSeq(2_000_000_000, 0)


def _alloc_price_sync_run_id() -> int:
    return _PRICE_RUN_SEQ.alloc(_PRICE_SYNC_LOCK)


def _price_sync_peek_active_run_id(user_id: int, seller_sid: str) -> int | None:
    return _memjob_peek_active_run_id(_PRICE_SYNC_LOCK, _PRICE_ACTIVE_SHOP, _PRICE_SYNC_PROGRESS, user_id, seller_sid)


def _price_sync_progress_init(run_id: int, user_id: int, shop_id: int, seller_sid: str) -> None:
    _memjob_progress_init(
        _PRICE_SYNC_LOCK,
        _PRICE_SYNC_PROGRESS,
        run_id,
        {
            "user_id": int(user_id),
            "shop_id": int(shop_id),
            "seller_sid": (seller_sid or "").strip(),
            "phase": "running",
            "note": "正在准备…",
            "elapsed_sec": 0.0,
            "updated_rows": 0,
            "total_rows": 0,
            "processed_rows": 0,
        },
    )


def _price_sync_progress_upsert(run_id: int, **kwargs) -> None:
    _memjob_progress_upsert(_PRICE_SYNC_LOCK, _PRICE_SYNC_PROGRESS, run_id, **kwargs)


def _price_sync_register_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_register_shop_run(_PRICE_SYNC_LOCK, _PRICE_ACTIVE_SHOP, user_id, seller_sid, run_id)


def _price_sync_clear_shop_run(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_clear_shop_run(_PRICE_SYNC_LOCK, _PRICE_ACTIVE_SHOP, user_id, seller_sid, run_id)


_FBS_RANGE_LOCK = threading.Lock()
_FBS_RANGE_ACTIVE: dict[tuple[int, str], int] = {}


def _fbs_range_peek_active(user_id: int, seller_sid: str) -> int | None:
    key = (int(user_id), (seller_sid or "").strip())
    with _FBS_RANGE_LOCK:
        rid = _FBS_RANGE_ACTIVE.get(key)
        return int(rid) if rid is not None else None


def _fbs_range_register(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_register_shop_run(_FBS_RANGE_LOCK, _FBS_RANGE_ACTIVE, user_id, seller_sid, run_id)


def _fbs_range_clear(user_id: int, seller_sid: str, run_id: int) -> None:
    _memjob_clear_shop_run(_FBS_RANGE_LOCK, _FBS_RANGE_ACTIVE, user_id, seller_sid, run_id)


def _run_fbs_sync_range_worker(
    run_id: int,
    uid: int,
    shop_id: int,
    seller_sid: str,
    token: str,
    date_from: int | None,
    date_to: int | None,
) -> None:
    import wb_api
    import wb_db

    try:
        all_orders: list[dict] = []
        next_c = 0
        for _ in range(400):
            r = wb_api.get_fbs_orders(token, 1000, next_c, date_from, date_to)
            if not r.get("success"):
                wb_db.finish_fbs_sync_run(
                    int(run_id), status="error", note=r.get("error") or "拉单失败", fetched=len(all_orders)
                )
                return
            batch = r.get("orders") or []
            if not batch:
                break
            all_orders.extend(batch)
            if len(batch) < 1000:
                break
            next_c = int(r.get("next") or 0)
            if next_c == 0:
                break

        by_id: dict[int, dict] = {}
        for o in all_orders:
            if isinstance(o, dict) and o.get("id") is not None:
                try:
                    by_id[int(o["id"])] = o
                except (TypeError, ValueError):
                    continue
        merged_list = list(by_id.values())
        uniq_ids = sorted(by_id.keys())
        status_rows: list[dict] = []
        for i in range(0, len(uniq_ids), 1000):
            chunk = uniq_ids[i : i + 1000]
            sr = wb_api.post_fbs_orders_status(token, chunk)
            if not sr.get("success"):
                wb_db.finish_fbs_sync_run(
                    int(run_id),
                    status="error",
                    fetched=len(all_orders),
                    note=sr.get("error") or "状态接口失败",
                )
                return
            status_rows.extend(sr.get("orders") or [])

        n, err = wb_db.upsert_fbs_orders_from_api(
            uid, int(shop_id), seller_sid, merged_list, status_rows
        )
        wb_db.finish_fbs_sync_run(
            int(run_id),
            status="done" if not err else "error",
            fetched=len(all_orders),
            upserted=n,
            note=err or "",
        )
    except Exception as e:
        try:
            import wb_db

            wb_db.finish_fbs_sync_run(int(run_id), status="error", note=str(e))
        except Exception:
            pass
    finally:
        _fbs_range_clear(uid, seller_sid, int(run_id))


def _run_wb_shop_stock_sync_worker(
    run_id: int,
    uid: int,
    shop_id: int,
    seller_sid: str,
    token: str,
) -> None:
    import wb_db

    t0 = time.time()
    status = "done"
    note = ""
    updated_rows = 0
    total_rows = 0
    try:
        rows, err = wb_db.list_shop_product_nm_raw_for_stock_sync(uid, int(shop_id))
        if err:
            status = "failed"
            note = err
            print(f"[wb_stock_sync] 读库失败 run_id={run_id}: {err}", flush=True)
        elif not rows:
            note = "本地无已同步商品，请先「同步商品」"
        else:
            total_rows = len(rows)
            print(
                f"[wb_stock_sync] 后台开始 run_id={run_id} shop_id={shop_id} 商品={total_rows}",
                flush=True,
            )
            _stock_sync_progress_upsert(
                run_id,
                total_rows=total_rows,
                note=f"已加载 {total_rows} 条，正在请求 Marketplace 库存…",
                elapsed_sec=round(time.time() - t0, 1),
            )
            items: list[dict] = []
            raw_cards: list[dict] = []
            for nmid, raw_j in rows:
                items.append({"nm_id": nmid})
                card: dict = {}
                if raw_j is not None:
                    s = str(raw_j).strip()
                    if s:
                        try:
                            p = json.loads(s)
                            if isinstance(p, dict):
                                card = p
                        except json.JSONDecodeError:
                            card = {}
                raw_cards.append(card)
            hint = _wb_enrich_items_warehouse_stocks(token, items, raw_cards)
            snapshots: list[tuple[int, str]] = []
            for it in items:
                nm = it.get("nm_id")
                if nm is None:
                    continue
                try:
                    nmid = int(nm)
                except (TypeError, ValueError):
                    continue
                lines = it.get("warehouses") if isinstance(it.get("warehouses"), list) else []
                text = (it.get("warehouses_text") or "") if it.get("warehouses_text") is not None else ""
                try:
                    js = json.dumps({"lines": lines, "text": text}, ensure_ascii=False)
                except Exception:
                    js = '{"lines":[],"text":""}'
                snapshots.append((nmid, js))
            upd, uerr = wb_db.apply_shop_product_stock_snapshots(uid, int(shop_id), snapshots)
            if uerr:
                status = "failed"
                note = "写入库存快照失败: " + (uerr or "")[:500]
                print(f"[wb_stock_sync] 写库失败 run_id={run_id}: {uerr}", flush=True)
            else:
                updated_rows = int(upd)
                note = "完成，已更新 %s 条库存快照" % updated_rows
                if hint:
                    note += "。" + hint.strip()
    except Exception as e:
        status = "failed"
        note = str(e)
        print(f"[wb_stock_sync] 异常 run_id={run_id}: {e}", flush=True)
    finally:
        phase = "done" if status == "done" else "failed"
        _stock_sync_progress_upsert(
            run_id,
            phase=phase,
            note=note or ("完成" if status == "done" else "失败"),
            elapsed_sec=round(time.time() - t0, 1),
            updated_rows=updated_rows,
            total_rows=total_rows,
        )
        _stock_sync_clear_shop_run(uid, seller_sid, run_id)
        print(
            f"[wb_stock_sync] 结束 run_id={run_id} ok={status == 'done'} 写库={updated_rows}/{total_rows} {round(time.time() - t0)}s",
            flush=True,
        )


def _run_wb_shop_price_sync_worker(
    run_id: int,
    uid: int,
    shop_id: int,
    seller_sid: str,
    token: str,
    max_pages: int | None = None,
) -> None:
    import wb_api
    import wb_db

    t0 = time.time()
    status = "done"
    note = ""
    updated_rows = 0
    total_rows = 0
    snap_n = 0
    try:
        if max_pages is not None:
            try:
                mp = int(max_pages)
            except (TypeError, ValueError):
                mp = 0
            mp = max(1, min(mp, 2000))
            nm_list, err = wb_db.list_shop_product_nm_ids_for_price_sync_latest_pages(uid, int(shop_id), mp)
        else:
            nm_list, err = wb_db.list_shop_product_nm_ids_for_price_sync(uid, int(shop_id))
        if err:
            status = "failed"
            note = err
            print(f"[wb_price_sync] 读库失败 run_id={run_id}: {err}", flush=True)
        elif not nm_list:
            note = "本地无已同步商品，请先「同步商品」"
        else:
            total_rows = len(nm_list)
            nm_set: set[int] = set()
            for x in nm_list:
                try:
                    v = int(x)
                except (TypeError, ValueError):
                    continue
                if v > 0:
                    nm_set.add(v)
            head_limit = ""
            if max_pages is not None:
                head_limit = f"（仅最新 {mp} 页）"
            print(
                f"[wb_price_sync] 后台开始 run_id={run_id} shop_id={shop_id} 本地nm={total_rows}{head_limit}（分页 GET list/goods/filter）",
                flush=True,
            )
            _price_sync_progress_upsert(
                run_id,
                total_rows=total_rows,
                note=(
                    f"已加载 {total_rows} 个 nmID"
                    + (f"（仅最新 {mp} 页）" if max_pages is not None else "")
                    + "，分页拉取「Цены и скидки」（每页≤1000，远快于逐 nm GET）…"
                ),
                elapsed_sec=round(time.time() - t0, 1),
                processed_rows=0,
            )
            fetched: dict[int, tuple[int, int, int]] = {}
            offset = 0
            page_i = 0
            fail_msg = ""
            while True:
                if page_i > 0:
                    time.sleep(_WB_PRICES_API_MIN_INTERVAL_SEC)
                pres = wb_api.prices_list_goods_filter_page(token, 1000, offset)
                if not pres.get("success"):
                    fail_msg = str(pres.get("error") or "list/goods/filter 分页失败")[:500]
                    status = "failed"
                    note = fail_msg
                    print(f"[wb_price_sync] 分页失败 run_id={run_id} offset={offset}: {fail_msg}", flush=True)
                    break
                goods = pres.get("list_goods")
                if not isinstance(goods, list) or not goods:
                    break
                page_i += 1
                _wb_prices_list_goods_merge_into_fetched_prices(goods, nm_set, fetched)
                offset += len(goods)
                hit_n = len(fetched)
                _price_sync_progress_upsert(
                    run_id,
                    note=f"分页第 {page_i} 页（offset={offset - len(goods)}），已命中本地有价 nm {hit_n}/{total_rows}",
                    processed_rows=min(hit_n, total_rows),
                    elapsed_sec=round(time.time() - t0, 1),
                )
                if page_i == 1 or page_i % 5 == 0 or hit_n >= total_rows:
                    print(
                        f"[wb_price_sync] 分页 run_id={run_id} 第{page_i}页 +{len(goods)} 条API商品 命中本地价={hit_n}/{total_rows} {round(time.time() - t0)}s",
                        flush=True,
                    )
                if nm_set.issubset(fetched.keys()):
                    print(
                        f"[wb_price_sync] 已覆盖全部本地 nm，提前结束分页 run_id={run_id} 第{page_i}页",
                        flush=True,
                    )
                    break
                if len(goods) < 1000:
                    break
            snapshots: list[tuple] = []
            if status != "failed":
                for nmid, pack in fetched.items():
                    try:
                        fk, bk, disc = pack
                    except Exception:
                        continue
                    snapshots.append((int(nmid), int(fk), int(bk), int(disc)))
            snap_n = len(snapshots)
            if status != "failed":
                upd, uerr = wb_db.apply_shop_product_price_snapshots(uid, int(shop_id), snapshots)
                if uerr:
                    status = "failed"
                    note = "写入价格快照失败: " + (uerr or "")[:500]
                    print(f"[wb_price_sync] 写库失败 run_id={run_id}: {uerr}", flush=True)
                else:
                    updated_rows = int(upd)
                    note = "完成，已更新 %s 条价格快照（有回价 nm 计 %s）" % (updated_rows, len(snapshots))
    except Exception as e:
        status = "failed"
        note = str(e)
        print(f"[wb_price_sync] 异常 run_id={run_id}: {e}", flush=True)
    finally:
        phase = "done" if status == "done" else "failed"
        _price_sync_progress_upsert(
            run_id,
            phase=phase,
            note=note or ("完成" if status == "done" else "失败"),
            elapsed_sec=round(time.time() - t0, 1),
            updated_rows=updated_rows,
            total_rows=total_rows,
            processed_rows=total_rows,
        )
        _price_sync_clear_shop_run(uid, seller_sid, run_id)
        print(
            f"[wb_price_sync] 结束 run_id={run_id} ok={status == 'done'} 写库行={updated_rows} 有价nm={snap_n} 总nm={total_rows} {round(time.time() - t0)}s",
            flush=True,
        )


def _run_wb_shop_products_sync_worker(
    run_id: int,
    uid: int,
    shop_id: int,
    seller_sid: str,
    token: str,
    nm_id_val: int | None,
    text_search: str | None = None,
    max_pages: int | None = None,
) -> None:
    import wb_api
    import wb_db

    t0 = time.time()
    limit = 100
    max_pages = 2000 if max_pages is None else max(1, int(max_pages))
    cursor_next = None
    total_fetched = 0
    total_upsert = 0
    total_failed = 0
    page = 0
    note = ""
    status = "done"
    natural_end = False
    seen_nm_ids: set[int] = set()
    reconcile_deleted = 0
    try:
        print(
            f"[wb_sync] 开始 run_id={run_id} user_id={uid} shop_id={shop_id} seller_sid={seller_sid} nm_filter={nm_id_val if nm_id_val is not None else '-'}",
            flush=True,
        )
        while page < max_pages:
            page += 1
            _sync_progress_upsert(
                run_id,
                page=page,
                note=f"正在拉取第 {page} 页…",
                elapsed_sec=round(time.time() - t0, 1),
            )
            r = wb_api.get_product_list(
                token,
                limit=limit,
                cursor_next=cursor_next,
                verbose=False,
                text_search=(
                    (str(nm_id_val).strip() if nm_id_val is not None else None)
                    if not (isinstance(text_search, str) and text_search.strip())
                    else str(text_search).strip()
                ),
            )
            if not r.get("success"):
                status = "failed"
                note = "拉取第 %s 页失败: %s" % (page, (r.get("error") or "未知错误"))
                print(
                    f"[wb_sync] 失败 run_id={run_id} page={page} reason={note} elapsed={time.time() - t0:.1f}s",
                    flush=True,
                )
                break
            cards = [x for x in (r.get("data") or []) if isinstance(x, dict)]
            if not cards:
                if page == 1:
                    note = "未拉取到商品"
                # 仅第 1 页空结果视为「WB 无商品」；后续页空表可能是异常，不做对账删除以免误删本地
                natural_end = page == 1
                print(
                    f"[wb_sync] 结束(run内空页) run_id={run_id} page={page} fetched_total={total_fetched} upsert_total={total_upsert} failed_total={total_failed} elapsed={time.time() - t0:.1f}s",
                    flush=True,
                )
                break
            for c in cards:
                if not isinstance(c, dict):
                    continue
                nm_raw = c.get("nmID") if "nmID" in c else c.get("nmId")
                try:
                    seen_nm_ids.add(int(nm_raw))
                except (TypeError, ValueError):
                    pass
            total_fetched += len(cards)
            _sync_progress_upsert(
                run_id,
                page=page,
                note=f"第 {page} 页已拉取 {len(cards)} 条，正在写入数据库…",
                total_fetched=total_fetched,
                elapsed_sec=round(time.time() - t0, 1),
            )
            ok_n, fail_n, db_err = wb_db.upsert_shop_products_from_cards(
                user_id=uid,
                shop_id=int(shop_id),
                seller_sid=seller_sid,
                cards=cards,
                sync_run_id=run_id,
            )
            total_upsert += int(ok_n)
            total_failed += int(fail_n)
            print(
                f"[wb_sync] 进度 run_id={run_id} page={page} page_cards={len(cards)} page_upsert={ok_n} page_fail={fail_n} total_fetched={total_fetched} total_upsert={total_upsert} total_failed={total_failed} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            _sync_progress_upsert(
                run_id,
                page=page,
                total_fetched=total_fetched,
                total_upsert=total_upsert,
                total_failed=total_failed,
                note=f"第 {page} 页已完成（本页入库 {ok_n} 条）",
                elapsed_sec=round(time.time() - t0, 1),
            )
            if db_err:
                status = "failed"
                note = "第 %s 页入库失败: %s" % (page, db_err)
                print(
                    f"[wb_sync] 失败 run_id={run_id} page={page} reason={note} elapsed={time.time() - t0:.1f}s",
                    flush=True,
                )
                break
            resp_cursor = r.get("cursor")
            if not isinstance(resp_cursor, dict):
                resp_cursor = {}
            tot_raw = resp_cursor.get("total")
            if tot_raw is not None:
                try:
                    if int(tot_raw) < limit:
                        natural_end = True
                        print(
                            f"[wb_sync] 游标结束 run_id={run_id} page={page} cursor_total={tot_raw}(<{limit}) elapsed={time.time() - t0:.1f}s",
                            flush=True,
                        )
                        break
                except (TypeError, ValueError):
                    pass
            elif len(cards) < limit:
                natural_end = True
                print(
                    f"[wb_sync] 末页结束 run_id={run_id} page={page} page_cards={len(cards)}(<{limit}) elapsed={time.time() - t0:.1f}s",
                    flush=True,
                )
                break
            nm_id_c = resp_cursor.get("nmID") if "nmID" in resp_cursor else resp_cursor.get("nmId")
            updated_at_c = resp_cursor.get("updatedAt")
            if nm_id_c is None and updated_at_c is None and cards:
                last = cards[-1] if isinstance(cards[-1], dict) else {}
                nm_id_c = last.get("nmID") if "nmID" in last else last.get("nmId")
                updated_at_c = last.get("updatedAt")
            if nm_id_c is None and updated_at_c is None:
                natural_end = False
                break
            cursor_next = {"limit": limit, "nmID": nm_id_c, "updatedAt": updated_at_c}

        if page >= max_pages and status == "done" and not natural_end:
            note = "已拉取 %s 页（达到单次同步页数上限 %s），可再次点击「同步商品」继续。" % (page, max_pages)
        elif not note and status == "done":
            note = "完成"

        # 仅"全量同步"（无 nm_id 且无 textSearch）才做对账删除。搜索/定向同步只补充本地快照，避免误删。
        # 安全护栏：WB 本次返回 0 条（seen_nm_ids 空）时**禁止**触发删除——否则一次 API 抖动就能把本地几千条扫光。
        # 实际场景：Token 短暂失效 / WB 服务端抖动 / 限流空响应 都会是 0 条；这些都不该理解为"店铺变空了"。
        if (
            status == "done"
            and nm_id_val is None
            and not (isinstance(text_search, str) and text_search.strip())
            and natural_end
            and seen_nm_ids  # 至少拉到 1 条才允许对账；空集合视为 WB 侧异常，跳过删除
        ):
            del_n, del_err = wb_db.delete_shop_products_not_in_nm_ids(uid, int(shop_id), seen_nm_ids)
            if del_err:
                tail = "对账删除失败: " + (del_err or "")[:300]
                note = (note + "；" + tail) if note else tail
                print(f"[wb_sync] 对账删除失败 run_id={run_id}: {del_err}", flush=True)
            else:
                reconcile_deleted = int(del_n)
                if reconcile_deleted > 0:
                    tail = "已删除本地多余 %s 条（全量对账）" % reconcile_deleted
                    note = (note + "；" + tail) if note else tail
                print(
                    f"[wb_sync] 对账删除 run_id={run_id} deleted={reconcile_deleted} keep_nms={len(seen_nm_ids)}",
                    flush=True,
                )
        elif (
            status == "done"
            and nm_id_val is None
            and not (isinstance(text_search, str) and text_search.strip())
            and natural_end
            and not seen_nm_ids
        ):
            # 让前端明确看到"因为 WB 返回空所以本次不做对账删除"
            tail = "WB 返回 0 条，已跳过对账删除（防止误清空本地快照）"
            note = (note + "；" + tail) if note else tail
            print(
                f"[wb_sync] 跳过对账删除 run_id={run_id} 原因=WB 返回空",
                flush=True,
            )
        print(
            f"[wb_sync] 完成 run_id={run_id} status={status} pages={page} fetched_total={total_fetched} upsert_total={total_upsert} failed_total={total_failed} note={note} elapsed={time.time() - t0:.1f}s",
            flush=True,
        )
        # 同步落地后失效该店标签缓存，让下一次 tags-local 重算（标签集合变化罕见，但应在同步后立即生效）
        try:
            wb_db.shop_products_distinct_tags_invalidate(uid, int(shop_id))
        except Exception:
            pass
    except Exception as e:
        status = "failed"
        note = str(e)
        print(f"[wb_sync] 异常 run_id={run_id}: {e}", flush=True)
    finally:
        try:
            wb_db.finish_shop_product_sync_run(
                run_id=run_id,
                fetched_count=total_fetched,
                upsert_count=total_upsert,
                failed_count=total_failed,
                status=status,
                note=note[:2000] if note else "",
            )
        except Exception as fe:
            print(f"[wb_sync] finish_shop_product_sync_run 失败 run_id={run_id}: {fe}", flush=True)
        phase = "done" if status == "done" else "failed"
        _sync_progress_upsert(
            run_id,
            phase=phase,
            page=page,
            total_fetched=total_fetched,
            total_upsert=total_upsert,
            total_failed=total_failed,
            note=note or ("完成" if status == "done" else "失败"),
            status=status,
            elapsed_sec=round(time.time() - t0, 1),
        )
        _sync_clear_shop_run(uid, seller_sid, run_id)


def _pending_stock_for_published_item(raw) -> int | None:
    try:
        ps = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        ps = None
    if ps is None or ps < 1:
        return None
    return ps


def _seller_card_image_urls(variant: dict, card: dict, max_n: int = 60) -> list[str]:
    import wb_api

    urls: list[str] = []
    for layer in (variant, card):
        if not isinstance(layer, dict):
            continue
        for key in ("photos", "Photos", "mediaFiles"):
            block = layer.get(key)
            if block is None:
                continue
            chunk = wb_api.wb_media_urls_from_api_response(
                block if isinstance(block, (list, dict)) else []
            )
            for u in chunk:
                if isinstance(u, str) and u.startswith("http") and u not in urls:
                    urls.append(u)
        if len(urls) >= max_n:
            break
    return urls[:max_n]


def _wb_sizes_to_edit_sizes_json(sizes: list, cny_rub: float) -> list[dict]:
    """卖家卡 sizes[] → 编辑页 sizes_json（publish_price_cny + 卢布戈比价供界面展示）。"""
    if not isinstance(sizes, list) or not (cny_rub and cny_rub > 0):
        return []
    out: list[dict] = []
    cr = float(cny_rub)
    for wb_s in sizes:
        if not isinstance(wb_s, dict):
            continue
        row: dict[str, Any] = {}
        ts = wb_s.get("techSize") or wb_s.get("tech_size")
        if ts:
            row["tech_size"] = str(ts)[:200]
        wb_sz = wb_s.get("wbSize")
        if wb_sz:
            row["wbSize"] = str(wb_sz)[:200]
        ch = wb_s.get("chrtID") if wb_s.get("chrtID") is not None else wb_s.get("chrtId")
        if ch is not None:
            try:
                row["chrt_id"] = int(ch)
            except (TypeError, ValueError):
                pass
        skus = wb_s.get("skus")
        if isinstance(skus, list) and skus:
            clean = [str(x).strip() for x in skus if x is not None and str(x).strip()]
            if clean:
                row["skus"] = clean[:30]
        price_raw = wb_s.get("price")
        if price_raw is not None:
            try:
                py = int(float(price_raw))
            except (TypeError, ValueError):
                py = None
            if py is not None and py > 0:
                row["publish_price_cny"] = float(py)
                final_rub = max(1, int(round(py * cr)))
                row["price"] = {"product": int(final_rub * 100)}
        out.append(row)
    return out


def _wb_sizes_merge_prices_from_discounts_api(
    rows: list[dict],
    api_sizes: list,
    cny_rub: float,
) -> None:
    """将 Цены и скидки list/goods/filter 的 sizes 合并进编辑行（chrt_id ↔ sizeID，必要时 tech_size ↔ techSizeName）。"""
    if not rows or not api_sizes or not (cny_rub and cny_rub > 0):
        return
    cr = float(cny_rub)
    by_sid: dict[int, dict] = {}
    by_tech: dict[str, dict] = {}
    for s in api_sizes:
        if not isinstance(s, dict):
            continue
        sid_raw = s.get("sizeID") if s.get("sizeID") is not None else s.get("sizeId")
        if sid_raw is None:
            sid_raw = s.get("chrtId") or s.get("chrtID")
        si = None
        if sid_raw is not None and str(sid_raw).strip() != "":
            try:
                si = int(sid_raw)
            except (TypeError, ValueError):
                si = None
        if si is not None:
            by_sid[si] = s
        for key in ("techSizeName", "techSize", "wbSize"):
            tn = s.get(key)
            if tn is None or str(tn).strip() == "":
                continue
            by_tech.setdefault(str(tn).strip(), s)
            break

    def _ruble_to_kopecks(v: Any) -> int | None:
        if v is None:
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        if x <= 0:
            return None
        return int(round(x * 100))

    for row in rows:
        if not isinstance(row, dict):
            continue
        ap = None
        cid = row.get("chrt_id")
        if cid is not None:
            try:
                ap = by_sid.get(int(cid))
            except (TypeError, ValueError):
                ap = None
        if ap is None:
            for k in ("tech_size", "wbSize"):
                tt = row.get(k)
                if tt is None:
                    continue
                ap = by_tech.get(str(tt).strip())
                if ap is not None:
                    break
        if ap is None:
            continue
        strike_k = _ruble_to_kopecks(ap.get("price"))
        disc_raw = ap.get("discountedPrice")
        if disc_raw is None:
            disc_raw = ap.get("discounted_price")
        final_k = _ruble_to_kopecks(disc_raw)
        if final_k is None or final_k <= 0:
            final_k = strike_k
        if final_k is None or final_k <= 0:
            continue
        row.setdefault("price", {})
        row["price"]["product"] = final_k
        if strike_k is not None and strike_k > 0 and strike_k >= final_k:
            row["price"]["basic"] = strike_k
        else:
            row["price"]["basic"] = final_k
        # 不写 publish_price_cny / publish_basic_cny：人民币发布字段仅由编辑页保存；列表展示等对无 publish_* 时按戈比换算。


def _wb_prices_api_sizes_to_min_price_kopecks(sizes: list) -> int | None:
    """Цены и скидки list/goods/filter 单商品 sizes[] → 列表展示用最低价（戈比），与 _wb_sizes_merge_prices_from_discounts_api 一致：优先 discountedPrice。"""
    if not isinstance(sizes, list):
        return None

    def _ruble_to_kopecks(v: Any) -> int | None:
        if v is None:
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        if x <= 0:
            return None
        return int(round(x * 100))

    candidates: list[int] = []
    for s in sizes:
        if not isinstance(s, dict):
            continue
        strike_k = _ruble_to_kopecks(s.get("price"))
        disc_raw = s.get("discountedPrice")
        if disc_raw is None:
            disc_raw = s.get("discounted_price")
        final_k = _ruble_to_kopecks(disc_raw)
        if final_k is None or final_k <= 0:
            final_k = strike_k
        if final_k is not None and final_k > 0:
            candidates.append(final_k)
    if not candidates:
        return None
    return min(candidates)


def _wb_prices_list_goods_row_nm_and_kopecks(g: dict) -> tuple[int | None, int | None]:
    """list/goods/filter 单条 listGoods：nmID + sizes[] → 最低戈比。"""
    if not isinstance(g, dict):
        return None, None
    gnm = g.get("nmID") if g.get("nmID") is not None else g.get("nmId")
    try:
        nmid = int(gnm)
    except (TypeError, ValueError):
        return None, None
    if nmid < 1:
        return None, None
    sz = g.get("sizes")
    if not isinstance(sz, list):
        return nmid, None
    kop = _wb_prices_api_sizes_to_min_price_kopecks(sz)
    return nmid, kop


def _wb_prices_list_goods_row_nm_final_basic_disc(g: dict) -> tuple[int | None, int | None, int | None, int | None]:
    """list/goods/filter 单条 listGoods：nmID + sizes[] → (final_kop, basic_kop, discount_pct)。"""
    if not isinstance(g, dict):
        return None, None, None, None
    gnm = g.get("nmID") if g.get("nmID") is not None else g.get("nmId")
    try:
        nmid = int(gnm)
    except (TypeError, ValueError):
        return None, None, None, None
    if nmid < 1:
        return None, None, None, None
    sz = g.get("sizes")
    if not isinstance(sz, list) or not sz:
        return nmid, None, None, None
    fk, sk = _wb_sizes_min_final_and_strike_kopecks(sz)
    if fk is None or fk < 1:
        return nmid, None, None, None
    basic = sk if (sk is not None and sk > 0) else fk
    disc = _wb_discount_pct_from_strike_final_kopecks(basic, fk)
    return nmid, fk, basic, disc


def _wb_task_price_int_from_kopecks(k: int) -> int:
    """upload/task 整数价：戈比 → ÷100 四舍五入（与 wb_publish_service 一致）。"""
    return max(1, int(round(float(k) / 100.0)))


def _wb_sizes_ruble_to_kopecks(v: Any) -> int | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x <= 0:
        return None
    return int(round(x * 100))


def _wb_sizes_min_final_and_strike_kopecks(sizes: list) -> tuple[int | None, int | None]:
    """sizes[] 中取最低 discountedPrice 对应尺码的 (final_kop, strike_kop)。"""
    best_f: int | None = None
    best_sk: int | None = None
    for s in sizes or []:
        if not isinstance(s, dict):
            continue
        sk = _wb_sizes_ruble_to_kopecks(s.get("price"))
        disc_raw = s.get("discountedPrice")
        if disc_raw is None:
            disc_raw = s.get("discounted_price")
        fk = _wb_sizes_ruble_to_kopecks(disc_raw)
        if fk is None or fk <= 0:
            fk = sk
        if fk is None or fk <= 0:
            continue
        if best_f is None or fk < best_f:
            best_f = fk
            best_sk = sk
    return (best_f, best_sk)


def _wb_discount_pct_from_strike_final_kopecks(strike_k: int | None, final_k: int) -> int:
    if strike_k is None or strike_k <= 0:
        return 0
    if strike_k <= final_k:
        return 0
    pct = int(round((1.0 - float(final_k) / float(strike_k)) * 100.0))
    return max(0, min(99, pct))


def _wb_upload_price_and_discount_from_cny(
    price_cny: float,
    *,
    rate: float,
    existing_disc: int,
) -> tuple[int, int]:
    """由人民币目标价与当前折扣%，生成 upload/task 的 (price 整数, discount)。"""
    import wb_db

    _, new_kop = wb_db._cny_roundtrip_product_kopecks(float(price_cny), float(rate))
    disc = max(0, min(99, int(existing_disc)))
    if disc <= 0:
        return _wb_task_price_int_from_kopecks(int(new_kop)), 0
    factor = 1.0 - disc / 100.0
    if factor <= 1e-6:
        factor = 1.0
    strike_kop = int(round(float(new_kop) / factor))
    if strike_kop < new_kop:
        strike_kop = new_kop
    return _wb_task_price_int_from_kopecks(int(strike_kop)), disc


def _wb_inline_task_price_discount_from_discounted_cny(
    price_cny: float, discount_pct: int, *, rate: float | None = None
) -> tuple[int, int]:
    """
    列表内联改价：折后人民币（元）与折扣 → upload/task 的 (price, discount)。

    折后价四舍五入为整数，直接作为「成交侧」整数；有折扣时在同量级上反推折前整数。
    不做元×100/÷100 的戈比形制（rate 已忽略）。
    """
    _ = rate
    try:
        sale_int = int(round(float(price_cny)))
    except (TypeError, ValueError):
        return (1, 0)
    if sale_int < 1:
        return (1, 0)
    disc = max(0, min(99, int(discount_pct)))
    if disc <= 0:
        return (sale_int, 0)
    factor = 1.0 - disc / 100.0
    if factor <= 1e-6:
        factor = 1.0
    strike_int = int(round(float(sale_int) / factor))
    if strike_int < sale_int:
        strike_int = sale_int
    return (strike_int, disc)


_WB_PRICES_API_MIN_INTERVAL_SEC = 0.62


def _wb_prices_list_goods_merge_into_fetched(
    list_goods: list, nm_set: set[int], fetched: dict[int, int]
) -> None:
    for g in list_goods:
        if not isinstance(g, dict):
            continue
        nmid, kop = _wb_prices_list_goods_row_nm_and_kopecks(g)
        if nmid is None or nmid not in nm_set or kop is None or kop < 1:
            continue
        fetched[nmid] = kop


def _wb_prices_list_goods_merge_into_fetched_prices(
    list_goods: list, nm_set: set[int], fetched: dict[int, tuple[int, int, int]]
) -> None:
    """将 listGoods 命中本地 nm 的 (final,basic,disc) 合并进 fetched。"""
    for g in list_goods:
        if not isinstance(g, dict):
            continue
        nmid, fk, bk, disc = _wb_prices_list_goods_row_nm_final_basic_disc(g)
        if nmid is None or nmid not in nm_set or fk is None or fk < 1:
            continue
        if bk is None or bk < 1:
            bk = fk
        d = int(disc) if disc is not None else 0
        if d < 0 or d > 99:
            d = 0
        fetched[nmid] = (int(fk), int(bk), int(d))


def _wb_characteristics_to_catalog_attrs(characteristics) -> dict[str, Any]:
    if not isinstance(characteristics, list):
        return {"options": []}
    opts: list[dict[str, Any]] = []
    for c in characteristics:
        if not isinstance(c, dict):
            continue
        cid = c.get("id") if c.get("id") is not None else c.get("charcID")
        val = c.get("value")
        name = c.get("name")
        if name is None or str(name).strip() == "":
            if cid is None:
                continue
            name = str(cid)
        else:
            name = str(name).strip()[:500]
        if val is None:
            continue
        entry: dict[str, Any] = {"name": name, "value": val}
        if cid is not None:
            try:
                entry["charcID"] = int(cid)
            except (TypeError, ValueError):
                pass
        opts.append(entry)
    return {"options": opts}


def _wb_dimensions_to_row_dims(dims: dict | None) -> dict[str, Any]:
    if not isinstance(dims, dict):
        return {}
    out: dict[str, Any] = {}
    for src, dst in (
        ("length", "dim_length"),
        ("width", "dim_width"),
        ("height", "dim_height"),
    ):
        if src not in dims:
            continue
        try:
            fv = float(dims[src])
        except (TypeError, ValueError):
            continue
        if fv > 0:
            out[dst] = fv
    wb = dims.get("weightBrutto")
    if wb is not None:
        try:
            fw = float(wb)
        except (TypeError, ValueError):
            fw = None
        if fw is not None and fw >= 0.01:
            out["weight"] = fw
            pl = float(out.get("dim_length") or 0)
            pw = float(out.get("dim_width") or 0)
            ph = float(out.get("dim_height") or 0)
            if pl > 0 and pw > 0 and ph > 0:
                out["volume"] = int(round(pl * pw * ph))
    return out


def build_published_edit_item_from_wb(
    collect_nm_id: int,
    card: dict,
    variant: dict,
    row_claim: dict,
    cny_rub: float,
    *,
    content_token: str | None = None,
    seller_nm_id: int | None = None,
) -> dict[str, Any]:
    """
    已发布编辑：商品展示字段来自卖家 content 列表卡；仅店铺/仓库/计划库存来自 row_claim。
    """
    import wb_api

    sid = wb_api._extract_subject_id_from_card(card) if isinstance(card, dict) else None
    spid = None
    if isinstance(card, dict):
        for k in ("subjectParentID", "subjectParentId"):
            if card.get(k) is None:
                continue
            try:
                spid = int(card[k])
            except (TypeError, ValueError):
                spid = None
            if spid is not None:
                break
    title = ""
    desc = ""
    brand = ""
    vendor = ""
    if isinstance(variant, dict):
        title = str(variant.get("title") or "")[:500]
        desc = str(variant.get("description") or "")[:20000]
        brand = str(variant.get("brand") or "")[:200]
        vendor = str(variant.get("vendorCode") or "")[:256]
    sizes_src = variant.get("sizes") if isinstance(variant, dict) else None
    if not isinstance(sizes_src, list):
        sizes_src = []
    sizes_json = _wb_sizes_to_edit_sizes_json(sizes_src, cny_rub)
    tok = (content_token or "").strip()
    snm = int(seller_nm_id or 0)
    if tok and snm > 0:
        pr = wb_api.prices_list_goods_filter_by_nm(tok, snm)
        if pr.get("success") and pr.get("sizes"):
            _wb_sizes_merge_prices_from_discounts_api(
                sizes_json, pr["sizes"], cny_rub
            )
        elif not pr.get("success") and (pr.get("error") or "").strip():
            print(
                f"[wbweb][published-edit] prices filter nm={snm}: "
                f"{str(pr.get('error'))[:500]}",
                flush=True,
            )
    images = _seller_card_image_urls(
        variant if isinstance(variant, dict) else {}, card if isinstance(card, dict) else {}
    )
    main_image = images[0] if images else ""
    chars = variant.get("characteristics") if isinstance(variant, dict) else None
    catalog_attrs_json = _wb_characteristics_to_catalog_attrs(chars)
    dim_patch = _wb_dimensions_to_row_dims(
        variant.get("dimensions") if isinstance(variant, dict) else None
    )
    entity = ""
    if isinstance(card, dict):
        for k in ("subjectName", "subject_name", "imtName"):
            v = card.get(k)
            if isinstance(v, str) and v.strip():
                entity = v.strip()[:200]
                break
    cat_disp = ""
    if entity:
        cat_disp = entity
    if sid is not None:
        cat_disp = f"{cat_disp} / subjectId={sid}" if cat_disp else f"subjectId={sid}"
    ps_out = _pending_stock_for_published_item(row_claim.get("pending_stock_amount"))
    item: dict[str, Any] = {
        "nm_id": int(collect_nm_id),
        "title": title,
        "description": desc,
        "brand": brand,
        "vendor_code": vendor,
        "subject_id": sid,
        "subject_parent_id": spid,
        "entity": entity,
        "category_display": cat_disp,
        "category_name_zh": "",
        "category_name_api": "",
        "sizes_json": sizes_json,
        "images_json": images,
        "main_image": main_image,
        "catalog_attrs_json": catalog_attrs_json,
        "charcs_schema_json": None,
        "card_json": card if isinstance(card, dict) else None,
        "cny_rub_rate": float(cny_rub),
        "claim_status": 2,
        "publish_seller_nm_id": row_claim.get("publish_seller_nm_id"),
        "claimed_seller_sid": row_claim.get("claimed_seller_sid"),
        "claimed_warehouse_id": row_claim.get("claimed_warehouse_id"),
        "claimed_warehouse_name": row_claim.get("claimed_warehouse_name") or "",
        "pending_stock_amount": ps_out,
        "published_from_wb_api": True,
        "charc_display_names": {},
        "size_attr_display_names": {},
        "catalog_option_display_names": {},
    }
    item.update(dim_patch)
    return item


def _resolve_published_wb_identity_for_row(row: dict) -> tuple[str, int]:
    """
    调 Wildberries 所需的 seller_sid 与卖家 nmID。
    优先 `claimed_seller_sid` + `publish_seller_nm_id`；若店铺列未填，则从 `published_shops_json` 解析，
    与「发布记录仅存 JSON」的库形态兼容。
    """
    import wb_db

    sid_claim = str(row.get("claimed_seller_sid") or "").strip()
    try:
        snm_col = int(row.get("publish_seller_nm_id") or 0)
    except (TypeError, ValueError):
        snm_col = 0
    if sid_claim and snm_col > 0:
        return sid_claim, snm_col

    pubs = wb_db._published_shops_list_from_raw(row.get("published_shops_json"))
    if snm_col > 0:
        for it in pubs:
            esid = str(it.get("seller_sid") or "").strip()
            try:
                enm = int(it.get("seller_nm_id") or 0)
            except (TypeError, ValueError):
                enm = 0
            if enm == snm_col and esid:
                return esid, snm_col

    for it in pubs:
        esid = str(it.get("seller_sid") or "").strip()
        try:
            enm = int(it.get("seller_nm_id") or 0)
        except (TypeError, ValueError):
            enm = 0
        if esid and enm > 0:
            return esid, enm

    return "", 0


def _wb_enrich_items_warehouse_stocks(token: str, items: list[dict], raw_cards: list[dict]) -> str:
    """
    按 WB Marketplace POST /api/v3/stocks/{warehouseId}（body.chrtIds）逐仓查询，读取 amount。
    每行商品按卖家仓汇总件数，回填 items[].warehouses（如「仓名 12」）、warehouses_text（分号拼接）。
    若项上无 chrt_id，则从对应 raw_cards 尺寸行补第一枚 chrtID。
    raw_cards 与 items 须等长且按下标对应。
    """
    import wb_api

    if not items or len(items) != len(raw_cards):
        return " 仓库列：行与卡片数据长度不一致，未查询库存。"
    for idx, c in enumerate(raw_cards):
        if idx >= len(items):
            break
        if not isinstance(c, dict):
            continue
        it = items[idx]
        if it.get("chrt_id") is not None:
            continue
        for s in c.get("sizes") or []:
            if isinstance(s, dict):
                cid0 = wb_api.size_row_chrt_id(s)
                if cid0 is not None:
                    it["chrt_id"] = cid0
                    break

    wh_r = wb_api.get_seller_warehouses(token)
    warehouses = wh_r.get("data") if wh_r.get("success") else []
    if not isinstance(warehouses, list):
        warehouses = []
    page_skus: list[str] = []
    seen_sku: set[str] = set()
    card_skus_list: list[list[str]] = []
    page_chrts: list[int] = []
    seen_chrt: set[int] = set()
    card_chrts_list: list[list[int]] = []
    for c in raw_cards:
        if not isinstance(c, dict):
            c = {}
        sks = wb_api.all_skus_for_marketplace_stocks(c)
        card_skus_list.append(sks)
        for s in sks:
            t = str(s).strip() if s is not None else ""
            if t and t not in seen_sku:
                seen_sku.add(t)
                page_skus.append(t)
        chrts = wb_api.all_chrt_ids_for_marketplace_stocks(c)
        card_chrts_list.append(chrts)
        for ci in chrts:
            if ci not in seen_chrt:
                seen_chrt.add(ci)
                page_chrts.append(ci)

    chrt_wh_qty: dict[int, dict[str, int]] = {}
    sku_wh_qty: dict[str, dict[str, int]] = {}
    chunk_chrt = 800
    chunk_sku = 80
    if warehouses:
        if page_chrts:
            for w in warehouses:
                if not isinstance(w, dict):
                    continue
                try:
                    wid = int(w.get("id"))
                except (TypeError, ValueError):
                    continue
                wname = (w.get("name") or str(wid))[:200]
                wh_amt: dict[int, int] = {}
                for i in range(0, len(page_chrts), chunk_chrt):
                    chunk = page_chrts[i : i + chunk_chrt]
                    qr = wb_api.post_marketplace_stocks_query_chrt_ids(token, wid, chunk)
                    if not qr.get("success"):
                        continue
                    for row in qr.get("rows") or []:
                        if not isinstance(row, dict):
                            continue
                        ck = row.get("chrt_id")
                        if ck is None:
                            continue
                        try:
                            cid_k = int(ck)
                        except (TypeError, ValueError):
                            continue
                        try:
                            am = int(row.get("amount") or 0)
                        except (TypeError, ValueError):
                            am = 0
                        wh_amt[cid_k] = max(wh_amt.get(cid_k, 0), am)
                for cid_k, am in wh_amt.items():
                    if am > 0:
                        d = chrt_wh_qty.setdefault(cid_k, {})
                        d[wname] = max(d.get(wname, 0), am)
        elif page_skus:
            for w in warehouses:
                if not isinstance(w, dict):
                    continue
                try:
                    wid = int(w.get("id"))
                except (TypeError, ValueError):
                    continue
                wname = (w.get("name") or str(wid))[:200]
                wh_amt_s: dict[str, int] = {}
                for i in range(0, len(page_skus), chunk_sku):
                    chunk = page_skus[i : i + chunk_sku]
                    qr = wb_api.post_marketplace_stocks_query(token, wid, chunk)
                    if not qr.get("success"):
                        continue
                    for row in qr.get("rows") or []:
                        if not isinstance(row, dict):
                            continue
                        sku_k = str(row.get("sku") or "").strip()
                        if not sku_k:
                            continue
                        try:
                            am = int(row.get("amount") or 0)
                        except (TypeError, ValueError):
                            am = 0
                        wh_amt_s[sku_k] = max(wh_amt_s.get(sku_k, 0), am)
                for sku_k, am in wh_amt_s.items():
                    if am > 0:
                        d = sku_wh_qty.setdefault(sku_k, {})
                        d[wname] = max(d.get(wname, 0), am)

    for idx in range(len(items)):
        tot: dict[str, int] = {}
        for cid in card_chrts_list[idx] if idx < len(card_chrts_list) else []:
            for wn, q in chrt_wh_qty.get(cid, {}).items():
                tot[wn] = tot.get(wn, 0) + int(q)
        if not tot and idx < len(card_skus_list):
            for sku_k in card_skus_list[idx]:
                sk = str(sku_k).strip()
                if not sk:
                    continue
                for wn, q in sku_wh_qty.get(sk, {}).items():
                    tot[wn] = tot.get(wn, 0) + int(q)
        lines: list[str] = []
        for wn in sorted(tot.keys()):
            qv = tot[wn]
            if qv > 0:
                lines.append(f"{wn} {qv}")
        items[idx]["warehouses"] = lines
        items[idx]["warehouses_text"] = "; ".join(lines)

    if not wh_r.get("success"):
        return " 仓库列：拉取仓库列表失败（需 Marketplace 权限 Token）—" + (wh_r.get("error") or "")[:120]
    if not warehouses:
        return " 仓库列：无卖家仓库数据。"
    if not page_chrts and not page_skus:
        return " 仓库列：本页商品无尺寸 ID（chrtID）/条码，无法查库存。"
    return (
        " 仓库列：按官方 POST /api/v3/stocks/{warehouseId} 返回的 amount，按卖家仓汇总件数并展示（多尺寸在同一仓会相加）。"
        + (" 无 chrtID 时已回退按 sku 查询。" if not page_chrts and page_skus else "")
    )


def _wb_seller_warehouse_display_name(token: str, warehouse_id: int) -> str:
    """卖家仓 id → 名称（与 _wb_enrich_items_warehouse_stocks 里 wname 口径一致）。"""
    import wb_api

    wh_r = wb_api.get_seller_warehouses(token)
    warehouses = wh_r.get("data") if wh_r.get("success") else []
    if not isinstance(warehouses, list):
        return ""
    try:
        want = int(warehouse_id)
    except (TypeError, ValueError):
        return ""
    for w in warehouses:
        if not isinstance(w, dict):
            continue
        try:
            wid = int(w.get("id"))
        except (TypeError, ValueError):
            continue
        if wid == want:
            return str(w.get("name") or "").strip()[:200]
    return ""


def _wb_merge_stock_snapshot_warehouse_line(prev_json: Any, warehouse_name: str, amount: int) -> str:
    """
    在 stock_warehouses_json 中更新或追加「仓名 数量」行，与 list_goods 里 lines/text 结构一致。
    """
    lines: list[str] = []
    if prev_json is not None:
        s = str(prev_json).strip()
        if s:
            try:
                o = json.loads(s)
                if isinstance(o, dict):
                    raw_lines = o.get("lines")
                    if isinstance(raw_lines, list):
                        lines = [str(x).strip() for x in raw_lines if x is not None and str(x).strip()]
                    if not lines:
                        t = o.get("text")
                        if t is not None and str(t).strip():
                            lines = [x.strip() for x in str(t).split(";") if x.strip()]
            except json.JSONDecodeError:
                lines = []
    wn = str(warehouse_name or "").strip()
    ai = int(amount)
    new_line = f"{wn} {ai}" if wn else str(ai)
    matched = False
    out_lines: list[str] = []
    for ln in lines:
        st = ln.strip()
        if wn and (st == wn or st.startswith(wn + " ")):
            out_lines.append(new_line)
            matched = True
        else:
            out_lines.append(st)
    if not matched:
        out_lines.append(new_line)
    text_join = "; ".join(out_lines)
    return json.dumps({"lines": out_lines, "text": text_join}, ensure_ascii=False)


def _wb_resolve_cny_rub_rate_for_list_api() -> float:
    """
    商品管理列表 API 用：1 CNY 折合多少 RUB（与 wb.config.get_cny_rub_rate 一致）。
    解析失败时返回 11.5，保证响应里始终有可用的 cny_rub_rate 供前端换算副行卢布。
    """
    try:
        try:
            from wb.config import get_cny_rub_rate
        except ImportError:
            from config import get_cny_rub_rate

        v = float(get_cny_rub_rate())
        if 0 < v < 1_000_000:
            return v
    except (TypeError, ValueError):
        pass
    return 11.5


def _wb_parse_zero_stock_flag(qs: dict) -> bool:
    """GET 参数 zero_stock=1|true|yes|on 时，商品管理列表仅保留「本地库存快照中无任何正数量」的商品。"""
    v = str((qs.get("zero_stock") or [""])[0] or "").strip().lower()
    return v in ("1", "true", "yes", "on")


def _wb_parse_all_products_db_qs(
    qs: dict,
) -> tuple[
    int,
    int,
    int | None,
    list[int],
    int | None,
    int | None,
    str | None,
    str | None,
    date | None,
    date | None,
    str | None,
    str | None,
    str | None,
    str | None,
]:
    """
    解析店铺商品本地库分页 query（与 /api/wb/all-products/db 一致）。
    返回 (page, page_size, nm_id, subject_leaf_ids, warehouse_id, tag_id,
          list_search 关键词或 None,
          time_field publish|update 或 None, time_from, time_to,
          sort_price asc|desc|None, sort_time asc|desc|None, sort_time_field publish|update|None, err)。
    err 非空表示参数非法。传入非空 list_search 时忽略 nm_id（由服务端只走关键词 OR 条件）。
    sort_time 与 sort_price 互斥：若传 sort_time 则忽略 sort_price。
    """
    try:
        page = int((qs.get("page") or ["1"])[0] or 1)
    except ValueError:
        page = 1
    try:
        page_size = int((qs.get("page_size") or ["20"])[0] or 20)
    except ValueError:
        page_size = 20
    allowed = (20, 50, 100, 300, 500)
    if page_size not in allowed:
        page_size = 20
    sortt_raw = str((qs.get("sort_time") or [""])[0] or "").strip().lower()
    sort_time_val: str | None = None
    sort_time_field_val: str | None = None
    if sortt_raw:
        if sortt_raw not in ("asc", "desc"):
            return (
                page,
                page_size,
                None,
                [],
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                "sort_time 须为 asc 或 desc",
            )
        sort_time_val = sortt_raw
        stf_raw = str((qs.get("sort_time_field") or [""])[0] or "").strip().lower()
        sort_time_field_val = (
            "update" if stf_raw in ("update", "updated", "wb_updated") else "publish"
        )
    sortp = str((qs.get("sort_price") or [""])[0] or "").strip().lower()
    price_sort_val: str | None = None
    if sort_time_val is None and sortp:
        if sortp not in ("asc", "desc"):
            return (
                page,
                page_size,
                None,
                [],
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                "sort_price 须为 asc 或 desc",
            )
        price_sort_val = sortp
    search_raw = (qs.get("search") or [""])[0]
    list_search_val: str | None = None
    if search_raw is not None:
        st = str(search_raw).strip()
        if len(st) > 200:
            return (
                page,
                page_size,
                None,
                [],
                None,
                None,
                None,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "search 过长（最多 200 字符）",
            )
        list_search_val = st if st else None
    nm_search = (qs.get("nm_id") or [""])[0].strip()
    nm_id_val = None
    if not list_search_val and nm_search:
        try:
            nm_id_val = int(nm_search)
        except ValueError:
            return (
                page,
                page_size,
                None,
                [],
                None,
                None,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "nm_id 须为整数",
            )
    subj_blocks = qs.get("subject_ids") or []
    subject_leaf_ids: list[int] = []
    seen_sp: set[int] = set()
    for block in subj_blocks:
        for part in str(block or "").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                xi = int(part)
            except ValueError:
                continue
            if xi > 0 and xi not in seen_sp:
                seen_sp.add(xi)
                subject_leaf_ids.append(xi)
                if len(subject_leaf_ids) >= 800:
                    break
        if len(subject_leaf_ids) >= 800:
            break
    wh_raw = (qs.get("warehouse_id") or [""])[0].strip()
    warehouse_id_val: int | None = None
    if wh_raw:
        try:
            warehouse_id_val = int(wh_raw)
        except ValueError:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                None,
                None,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "warehouse_id 须为整数",
            )
        if warehouse_id_val <= 0:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                None,
                None,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "warehouse_id 须为正整数",
            )
    tag_raw = (qs.get("tag_id") or [""])[0].strip()
    tag_id_val: int | None = None
    if tag_raw:
        try:
            tag_id_val = int(tag_raw)
        except ValueError:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                warehouse_id_val,
                None,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "tag_id 须为整数",
            )
        if tag_id_val <= 0:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                warehouse_id_val,
                None,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "tag_id 须为正整数",
            )
    time_field_raw = (qs.get("time_field") or [""])[0].strip().lower()
    time_mode: str | None = None
    if time_field_raw in ("publish", "published", "wb_created"):
        time_mode = "publish"
    elif time_field_raw in ("update", "updated", "wb_updated"):
        time_mode = "update"
    tfs = (qs.get("time_from") or [""])[0].strip()
    tts = (qs.get("time_to") or [""])[0].strip()
    time_from_d: date | None = None
    time_to_d: date | None = None
    if tfs:
        try:
            time_from_d = date.fromisoformat(tfs[:10])
        except ValueError:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                warehouse_id_val,
                tag_id_val,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "time_from 须为 YYYY-MM-DD",
            )
    if tts:
        try:
            time_to_d = date.fromisoformat(tts[:10])
        except ValueError:
            return (
                page,
                page_size,
                nm_id_val,
                subject_leaf_ids,
                warehouse_id_val,
                tag_id_val,
                list_search_val,
                None,
                None,
                None,
                price_sort_val,
                sort_time_val,
                sort_time_field_val,
                "time_to 须为 YYYY-MM-DD",
            )
    if time_from_d is not None and time_to_d is not None and time_from_d > time_to_d:
        return (
            page,
            page_size,
            nm_id_val,
            subject_leaf_ids,
            warehouse_id_val,
            tag_id_val,
            list_search_val,
            None,
            None,
            None,
            price_sort_val,
            sort_time_val,
            sort_time_field_val,
            "time_from 不能晚于 time_to",
        )
    if time_from_d is None and time_to_d is None:
        time_mode = None
    elif not time_mode:
        time_mode = "publish"
    return (
        page,
        page_size,
        nm_id_val,
        subject_leaf_ids,
        warehouse_id_val,
        tag_id_val,
        list_search_val,
        time_mode,
        time_from_d,
        time_to_d,
        price_sort_val,
        sort_time_val,
        sort_time_field_val,
        None,
    )


def _wb_resolve_warehouse_filter_name(
    uid: int, seller_sid: str, warehouse_id: int | None
) -> tuple[str | None, str | None]:
    """
    将筛选参数 warehouse_id 解析为库存快照中的仓名字符串前缀（与 wb_user_shop_warehouses 缓存一致）。
    返回 (name_prefix 或 None, error 或 None)。
    """
    if warehouse_id is None:
        return None, None
    import wb_auth_db

    try:
        wid = int(warehouse_id)
    except (TypeError, ValueError):
        return None, "warehouse_id 无效"
    if wid <= 0:
        return None, "warehouse_id 须为正整数"
    arr = wb_auth_db.list_user_shop_warehouses(int(uid), str(seller_sid or "").strip())
    for w in arr:
        if not isinstance(w, dict):
            continue
        try:
            if int(w.get("id")) != wid:
                continue
        except (TypeError, ValueError):
            continue
        name = str(w.get("name") or "").strip()
        if not name:
            name = f"仓库 {wid}"
        return name, None
    return None, "所选仓库不在本地缓存中，请先在发布流程中「同步仓库」后再筛选。"


def _wbweb_deep_merge_dict(base: dict, over: dict) -> dict:
    """嵌套 dict 递归合并；list / 标量由 over 整段覆盖。"""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _wbweb_deep_merge_dict(out[k], v)
        else:
            out[k] = copy.deepcopy(v) if isinstance(v, (dict, list)) else v
    return out


def _wbweb_seerfar_wb_search_body_default() -> dict[str, Any]:
    """与 seerfar.cn 热卖搜索 POST body 结构对齐（未填筛选项多为 null / 空数组）。"""
    return {
        "reviewCount": {"min": None, "max": None},
        "reviewRating": {"min": None, "max": None},
        "questionsAndAnswers": {"min": None, "max": None},
        "price": {"min": None, "max": None},
        "monthlyRevenue": {"min": None, "max": None},
        "monthlySales": {"min": None, "max": None},
        "monthlySalesRate": {"min": None, "max": None},
        "sellers": {"min": None, "max": None},
        "weight": {"min": None, "max": None},
        "volume": {"min": None, "max": None},
        "ratingsRate": {"min": None, "max": None},
        "grossMargin": {"min": None, "max": None},
        "variants": {"min": None, "max": None},
        "creationDate": None,
        "categoryIds": None,
        "fulfillment": [],
        "titleKeywords": [],
        "excludeTitleKeywords": [],
        "skus": [],
        "sellerName": [],
        "brand": {"type": 0, "brandName": []},
        "variationsMerge": 0,
        "searchDate": "",
        "sellerType": 0,
        "filterRemoveProduct": True,
        "page": {
            "pageNumber": 1,
            "pageSize": 20,
            "orders": [{"field": "revenue", "direction": "DESC"}],
        },
    }


class CollectProductsHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_ROOT, **kwargs)

    def handle_one_request(self):
        """兜底捕获请求期异常，避免直接断开导致浏览器显示 RemoteDisconnected。"""
        try:
            return super().handle_one_request()
        except Exception as e:
            try:
                _wbweb_log_line(f"[request-exception] {e!r}")
                _wbweb_log_line(traceback.format_exc())
            except Exception:
                pass
            try:
                self.send_error(500, f"internal error: {e}")
            except Exception:
                pass

    def log_message(self, format, *args):
        combined = format % args
        mode = _wb_web_access_log_mode()
        if mode == "off":
            return
        if mode == "errors":
            code, _ = _wb_web_http_log_status_and_line(combined)
            if code is None or code < 400:
                return
            if _wb_web_http_skip_error_log(combined, code):
                return
        line = "%s - - [%s] %s\n" % (
            self.address_string(),
            self.log_date_time_string(),
            combined,
        )
        err = getattr(sys, "stderr", None)
        if err is not None and hasattr(err, "write"):
            try:
                err.write(line)
                return
            except Exception:
                pass
        _wbweb_log_line("[http] " + line.strip())

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Session-Token, Authorization")
        # 避免 WebView/浏览器长期缓存旧版 collected-products 页面与 JS（曾出现改了源码仍显示「发布过程日志」）
        req_path = (getattr(self, "path", "") or "").split("?", 1)[0]
        req_l = req_path.lower()
        # API JSON 若被 WebView/浏览器缓存，会出现「删除成功但列表仍显示旧任务」等现象
        if req_l.startswith("/api/"):
            self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        elif req_l.endswith((".html", ".js", ".css")):
            self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def _send_json(self, obj: dict, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False, default=_json_default).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            # 客户端已关闭连接（刷新/跳转/超时），忽略即可
            pass

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        *,
        status: int = 200,
        filename: str | None = None,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if filename:
            import urllib.parse

            q = urllib.parse.quote(filename)
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{filename}"; filename*=UTF-8\'\'{q}',
            )
        if extra_headers:
            for hk, hv in extra_headers:
                self.send_header(hk, hv)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            o = json.loads(raw.decode("utf-8"))
            return o if isinstance(o, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _session_token_from_request(self) -> str:
        t = (self.headers.get("X-Session-Token") or "").strip()
        if t:
            return t
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        # SSE/EventSource 无法自定义请求头，允许从 query 透传 session_token
        try:
            parsed = urllib.parse.urlparse(self.path or "")
            qs = urllib.parse.parse_qs(parsed.query or "")
            qtok = (qs.get("session_token") or [""])[0].strip()
            if qtok:
                return qtok
        except Exception:
            pass
        return ""

    def _impersonate_uid_from_request(self) -> int:
        """
        超管 impersonate 目标 uid：从请求头 X-Impersonate-User-Id / 查询参数 impersonate_uid 读取。
        非整数或 <=0 视为不切换。
        """
        raw = (self.headers.get("X-Impersonate-User-Id") or "").strip()
        if not raw:
            try:
                parsed = urllib.parse.urlparse(self.path or "")
                qs = urllib.parse.parse_qs(parsed.query or "")
                raw = (qs.get("impersonate_uid") or [""])[0].strip()
            except Exception:
                raw = ""
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return 0
        return n if n > 0 else 0

    def _is_super_admin_name(self, username: str | None) -> bool:
        name = str(username or "").strip().lower()
        if not name:
            return False
        raw = os.environ.get("WB_SUPER_ADMIN_USERS", "admin")
        allow = {x.strip().lower() for x in str(raw or "").split(",") if x.strip()}
        return name in allow

    def _get_auth_user(self):
        """
        返回当前会话用户 dict 或 None。
        当 DB 不可达时同样返回 None，但会在 self._last_auth_db_error 标记一下；
        配合下方的 _unauthorized() 中心化分流：DB 抖动 → 503（不清 session），真正未登录 → 401。
        好处：77 个 handler 的 `if not u: self._unauthorized(); return` 无需逐个修改。

        超管 impersonate：若会话真正用户是超管，且请求带 X-Impersonate-User-Id，
        则返回被 impersonate 的那个用户 dict（含 `_impersonated_by` 标记原始超管 uid），
        使所有 handler 的 `u["id"]` / 下游 `auth_user_id=uid` 自动作用于目标用户范围，
        实现无侵入的"以该用户身份查看 / 操作"。
        """
        import wb_auth_db

        self._last_auth_db_error = False
        result = wb_auth_db.get_user_by_session_safe(self._session_token_from_request())
        if result is wb_auth_db.DB_ERROR:
            self._last_auth_db_error = True
            return None
        if not isinstance(result, dict):
            return result  # None

        target_uid = self._impersonate_uid_from_request()
        if target_uid <= 0 or int(result.get("id") or 0) == target_uid:
            return result
        if not self._is_super_admin_name(result.get("username")):
            # 非超管带了 impersonate 头 → 安全起见忽略（不降级为报错，避免把正常请求挡掉）
            return result
        tgt = wb_auth_db.get_user_by_id_safe(target_uid)
        if tgt is wb_auth_db.DB_ERROR:
            self._last_auth_db_error = True
            return None
        if not isinstance(tgt, dict):
            return result  # 目标用户不存在 → 仍按超管自身
        tgt = dict(tgt)
        tgt["_impersonated_by"] = int(result.get("id") or 0)
        tgt["_impersonated_by_username"] = str(result.get("username") or "")
        return tgt

    def _ensure_login(self) -> bool:
        """
        未登录则发 401 并返回 False。
        DB 暂时不可用时发 503（不清 session），避免因数据库抖动把已登录用户踢到登录页。
        """
        import wb_auth_db
        result = wb_auth_db.get_user_by_session_safe(self._session_token_from_request())
        if result is wb_auth_db.DB_ERROR:
            self._send_json({"ok": False, "error": "数据库暂时不可用，请稍后重试"}, 503)
            return False
        if result is None:
            self._send_json({"ok": False, "error": "请先登录"}, 401)
            return False
        return True

    def _json_ok(self, **payload) -> None:
        d = {"ok": True}
        d.update(payload)
        self._send_json(d)

    def _json_err(self, status: int, msg: str, **payload) -> None:
        d = {"ok": False, "error": str(msg or "")}
        d.update(payload)
        self._send_json(d, int(status))

    def _bad_request(self, msg: str, **payload) -> None:
        self._json_err(400, msg, **payload)

    def _unauthorized(self, msg: str = "请先登录", **payload) -> None:
        # 若本次请求的认证失败是因为 DB 不可达（由 _get_auth_user 打标），转为 503；
        # 这样 handler 里原有 `if not u: self._unauthorized(); return` 在 DB 抖动时不再误把已登录用户踢到登录页。
        if getattr(self, "_last_auth_db_error", False):
            self._json_err(503, "数据库暂时不可用，请稍后重试", **payload)
            return
        self._json_err(401, msg, **payload)

    def _forbidden(self, msg: str, **payload) -> None:
        self._json_err(403, msg, **payload)

    def _server_error(self, msg: str, **payload) -> None:
        self._json_err(500, msg, **payload)

    def _require_str_field(self, p: dict, key: str, *, label: str | None = None) -> str | None:
        v = (p.get(key) if isinstance(p, dict) else None)
        s = str(v or "").strip()
        if not s:
            self._bad_request(f"缺少 {label or key}")
            return None
        return s

    def _wb_content_token(self) -> str:
        """用户店铺 Token 优先，否则 config 的 api_token。"""
        u = self._get_auth_user()
        token = ""
        try:
            import wb_auth_db

            if u:
                token = (wb_auth_db.get_any_wb_api_token(int(u["id"])) or "").strip()
        except Exception as e:
            print(f"[api_server] 取 Content Token: {e}", flush=True)
        if not token:
            try:
                from config import get_api_token

                token = (get_api_token() or "").strip()
            except ImportError:
                try:
                    from wb.config import get_api_token

                    token = (get_api_token() or "").strip()
                except ImportError:
                    pass
        return token

    def _handle_wb_content_object_all(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/content/object-all?parent_id= 懒加载类目子节点（级联）。"""
        if not self._ensure_login():
            return
        token = self._wb_content_token()
        if not token:
            self._send_json(
                {
                    "ok": False,
                    "error": "未配置 WB Content API Token（请绑定店铺或 wb_config.json 的 api_token）",
                },
                403,
            )
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        raw = (qs.get("parent_id") or [None])[0]
        parent_id = None
        if raw is not None and str(raw).strip() != "":
            try:
                parent_id = int(raw)
            except ValueError:
                self._send_json({"ok": False, "error": "parent_id 无效"}, 400)
                return
        import wb_api

        r = wb_api.content_object_all(token, parent_id=parent_id)
        if not r.get("success"):
            self._send_json({"ok": False, "error": r.get("error") or "object/all 请求失败"}, 502)
            return
        zh_map = _load_subject_id_zh_map()
        items_out: list[dict] = []
        for it in r.get("data") or []:
            if not isinstance(it, dict):
                continue
            sid, name = _norm_object_all_item(it)
            if sid is None:
                continue
            name_ru = name or str(sid)
            zh = zh_map.get(str(sid))
            display = (zh.strip() if isinstance(zh, str) and zh.strip() else None) or name_ru
            items_out.append({"id": sid, "name": display, "name_ru": name_ru})
        self._send_json({"ok": True, "items": items_out})

    def _handle_wb_subject_charcs_get(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/subject-charcs?subject_id=&locale= 拉取类目 charcs（服务端默认 locale=zh，可 query 覆盖）。"""
        if not self._ensure_login():
            return
        token = self._wb_content_token()
        if not token:
            self._send_json(
                {
                    "ok": False,
                    "error": "未配置 WB Content API Token（请绑定店铺或 wb_config.json 的 api_token）",
                },
                403,
            )
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        raw = (qs.get("subject_id") or [None])[0]
        if raw is None or str(raw).strip() == "":
            self._send_json({"ok": False, "error": "缺少 subject_id"}, 400)
            return
        try:
            sid = int(raw)
        except ValueError:
            self._send_json({"ok": False, "error": "subject_id 无效"}, 400)
            return
        loc_override: str | None = None
        if "locale" in qs:
            lv = (qs.get("locale") or [""])[0]
            if lv is not None and str(lv).strip():
                loc_override = str(lv).strip()
        import wb_api

        r = wb_api.get_subject_charcs(token, sid, locale=loc_override)
        if not r.get("success"):
            print(
                f"[api_server] WB charcs 失败 subject_id={sid}: {r.get('error')}",
                flush=True,
            )
            self._send_json({"ok": False, "error": r.get("error") or "charcs 请求失败"}, 502)
            return
        eff_loc = loc_override if loc_override is not None else wb_api.get_content_api_locale()
        self._send_json({"ok": True, "charcs": r.get("data"), "locale": eff_loc})

    def _handle_wb_content_brands_translate_post(self):
        """POST /api/wb/content-brands/translate JSON { names: [...] } → 简中+俄展示（库命中则不调 AI）。"""
        if not self._ensure_login():
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw_names = p.get("names")
        if not isinstance(raw_names, list):
            self._send_json({"ok": False, "error": "缺少 names 数组"}, 400)
            return
        names: list[str] = []
        seen: set[str] = set()
        for x in raw_names:
            s = str(x).strip()[:500] if x is not None else ""
            if s and s not in seen:
                seen.add(s)
                names.append(s)
        if len(names) > 120:
            self._send_json({"ok": False, "error": "单次最多 120 条品牌名"}, 400)
            return
        import os

        import wb_charc_translate
        import wb_db

        def _display_line(source: str, zh: str, ru: str) -> str:
            s = (source or "").strip()
            z = (zh or "").strip()
            r = (ru or "").strip() or s
            if z and r and z != r:
                return f"{z} | {r}"
            if z:
                return z
            return s

        cached = wb_db.charc_label_zh_batch_get_zh_ru(names)
        skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        missing = [n for n in names if not (cached.get(n) or {}).get("zh")]
        if missing and not skip_api:
            chunk_size = 30
            for i in range(0, len(missing), chunk_size):
                chunk = missing[i : i + chunk_size]
                part = wb_charc_translate.translate_wb_brand_names_via_deepseek(chunk)
                rows = [(k, v[0], v[1]) for k, v in part.items()]
                if rows:
                    wb_db.charc_label_zh_upsert_zh_ru_rows(rows)
                for k, v in part.items():
                    cached[k] = {"zh": v[0], "ru": v[1]}
        items: list[dict] = []
        for n in names:
            row = cached.get(n) or {}
            zh = (row.get("zh") or "").strip()
            ru = (row.get("ru") or "").strip()
            items.append(
                {
                    "source": n,
                    "label_zh": zh or None,
                    "label_ru": ru or None,
                    "display": _display_line(n, zh, ru),
                }
            )
        self._send_json({"ok": True, "items": items})

    def _handle_wb_content_brands_get(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/content-brands?seller_sid=&subject_id=&next= 按类目拉品牌（店铺 Content Token）。"""
        if not self._ensure_login():
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        seller_sid = str((qs.get("seller_sid") or [""])[0] or "").strip()
        if not seller_sid:
            self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
            return
        raw_sub = (qs.get("subject_id") or [None])[0]
        if raw_sub is None or str(raw_sub).strip() == "":
            self._send_json({"ok": False, "error": "缺少 subject_id"}, 400)
            return
        try:
            subj = int(raw_sub)
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "subject_id 无效"}, 400)
            return
        next_raw = str((qs.get("next") or [""])[0] or "").strip()
        next_cursor: int | None = None
        if next_raw:
            try:
                next_cursor = int(next_raw)
            except (TypeError, ValueError):
                next_cursor = None
        tc, terr, token = self._resolve_user_shop_token(seller_sid)
        if tc:
            self._send_json({"ok": False, "error": terr or "店铺 Token 不可用"}, 400 if tc == 400 else 403)
            return
        import wb_api

        r = wb_api.content_api_brands_list(token, subj, next_cursor=next_cursor)
        if not r.get("success"):
            self._send_json(
                {"ok": False, "error": r.get("error") or "brands 请求失败"},
                502,
            )
            return
        self._send_json(
            {
                "ok": True,
                "brands": r.get("brands") or [],
                "next": r.get("next"),
                "total": r.get("total"),
            }
        )

    def _handle_wb_content_directory_get(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/content/directory?type=colors|countries|... 参考字典（颜色等）。"""
        if not self._ensure_login():
            return
        token = self._wb_content_token()
        if not token:
            self._send_json(
                {
                    "ok": False,
                    "error": "未配置 WB Content API Token（请绑定店铺或 wb_config.json 的 api_token）",
                },
                403,
            )
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        kind = (qs.get("type") or qs.get("kind") or [""])[0]
        if not str(kind or "").strip():
            self._send_json({"ok": False, "error": "缺少 type（如 colors）"}, 400)
            return
        loc_override: str | None = None
        if "locale" in qs:
            lv = (qs.get("locale") or [""])[0]
            if lv is not None and str(lv).strip():
                loc_override = str(lv).strip()
        refresh = str((qs.get("refresh") or ["0"])[0] or "").lower() in (
            "1",
            "true",
            "yes",
        )
        import wb_api
        import wb_db

        wb_db.ensure_content_directory_cache_ready()
        eff_loc = loc_override if loc_override is not None else wb_api.get_content_api_locale()
        loc_key = eff_loc if eff_loc else ""
        k = str(kind).strip().lower()
        if not refresh:
            cached = wb_db.get_content_directory_cache(k, loc_key)
            if cached is not None:
                self._send_json({"ok": True, "items": cached, "cached": True})
                return

        r = wb_api.get_content_directory(token, k, locale=loc_override)
        if not r.get("success"):
            stale = wb_db.get_content_directory_cache_ignore_ttl(k, loc_key)
            if stale is not None:
                self._send_json(
                    {
                        "ok": True,
                        "items": stale,
                        "cached": True,
                        "stale": True,
                        "warning": r.get("error") or "directory 请求失败，已返回过期缓存",
                    },
                )
                return
            print(
                f"[api_server] WB directory 失败 type={k}: {r.get('error')}",
                flush=True,
            )
            self._send_json({"ok": False, "error": r.get("error") or "directory 请求失败"}, 502)
            return
        items = r.get("items") or []
        wb_db.save_content_directory_cache(k, loc_key, items)
        self._send_json({"ok": True, "items": items, "cached": False})

    def _handle_wb_subject_path(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/subject-path?subject_id= 依本地 catalog 的 parent_id 反链根→叶。"""
        if not self._ensure_login():
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        raw = (qs.get("subject_id") or [None])[0]
        if raw is None or str(raw).strip() == "":
            self._send_json({"ok": False, "error": "缺少 subject_id", "path_ids": []}, 400)
            return
        try:
            leaf = int(raw)
        except ValueError:
            self._send_json({"ok": False, "error": "subject_id 无效", "path_ids": []}, 400)
            return
        nodes = _load_wb_catalog_nodes_dict()
        if not nodes:
            self._send_json(
                {
                    "ok": False,
                    "error": "类目数据不可用：请确认 MySQL 表 wb_subject_nodes 已导入",
                    "path_ids": [],
                },
                503,
            )
            return
        path_ids: list[int] = []
        cur: int | None = leaf
        seen: set[int] = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            path_ids.insert(0, cur)
            n = nodes.get(cur)
            if not n:
                break
            pid = n.get("parent_id")
            if pid is None:
                break
            try:
                cur = int(pid)
            except (TypeError, ValueError):
                break
        want_names = (qs.get("with_names") or [""])[0].strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if not want_names:
            self._send_json({"ok": True, "path_ids": path_ids})
            return
        zh_map = _load_subject_id_zh_map()
        path_items: list[dict] = []
        for pid in path_ids:
            n = nodes.get(pid)
            if n:
                nz = (n.get("name_zh") or "").strip()
                nr = (n.get("name_ru") or "").strip()
                if not nz:
                    nz = (zh_map.get(str(pid)) or "").strip()
                nm = nz or nr or str(pid)
            else:
                nz = (zh_map.get(str(pid)) or "").strip()
                nm = nz or str(pid)
            path_items.append({"id": pid, "name": nm})
        self._send_json({"ok": True, "path_ids": path_ids, "path": path_items})

    def _handle_wb_subject_catalog_leaves_under(self, parsed: urllib.parse.ParseResult):
        """GET /api/wb/subject-catalog/leaves-under?parent_id= 返回该节点下全部叶子 subject id。"""
        if not self._ensure_login():
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        raw = (qs.get("parent_id") or [None])[0]
        if raw is None or str(raw).strip() == "":
            self._send_json({"ok": False, "error": "缺少 parent_id", "leaf_ids": []}, 400)
            return
        try:
            pid = int(raw)
        except ValueError:
            self._send_json({"ok": False, "error": "parent_id 无效", "leaf_ids": []}, 400)
            return
        nodes = _load_wb_catalog_nodes_dict()
        if not nodes:
            self._send_json(
                {
                    "ok": False,
                    "error": "类目数据不可用：请确认 MySQL 表 wb_subject_nodes 已导入",
                    "leaf_ids": [],
                },
                503,
            )
            return
        try:
            import wb_db

            leaf_ids = wb_db.wb_subject_leaf_ids_under(nodes, pid)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e), "leaf_ids": []}, 500)
            return
        self._send_json({"ok": True, "parent_id": pid, "leaf_ids": leaf_ids})

    def _handle_wb_subject_catalog_search(self, parsed: urllib.parse.ParseResult):
        """
        GET /api/wb/subject-catalog/search?q=中文&limit=100
        基于本地 MySQL catalog（wb_subject_nodes.name_zh）做模糊搜索，返回匹配节点列表。
        """
        if not self._ensure_login():
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        qraw = (qs.get("q") or [""])[0]
        q = str(qraw or "").strip()
        if not q:
            self._send_json({"ok": True, "q": "", "items": []})
            return
        try:
            limit = int((qs.get("limit") or ["100"])[0])
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 300))

        nodes = _load_wb_catalog_nodes_dict()
        if not nodes:
            self._send_json(
                {
                    "ok": False,
                    "source": "mysql",
                    "error": "类目数据不可用：请确认 MySQL 表 wb_subject_nodes 已导入",
                    "items": [],
                },
                503,
            )
            return
        zh_map = _load_subject_id_zh_map()

        node_ids = set(nodes.keys())
        children_by_parent: dict[int, list[dict]] = {}
        for n in nodes.values():
            pid = n.get("parent_id")
            if pid is None:
                continue
            try:
                p = int(pid)
            except (TypeError, ValueError):
                continue
            children_by_parent.setdefault(p, []).append(n)

        ql = q.lower()
        hits: list[dict] = []
        for n in nodes.values():
            oid = int(n["id"])
            nz = (n.get("name_zh") or "").strip()
            nr = (n.get("name_ru") or "").strip()
            if not nz:
                nz = (zh_map.get(str(oid)) or "").strip()
            name = nz or nr or str(oid)
            # 仅中文搜索：优先 name_zh/映射命中；无中文名时不命中
            if not nz:
                continue
            if ql not in str(nz).lower():
                continue
            pid = n.get("parent_id")
            try:
                pid_int = int(pid) if pid is not None else None
            except (TypeError, ValueError):
                pid_int = None
            has_sub = oid in children_by_parent and len(children_by_parent[oid]) > 0
            hits.append(
                {
                    "id": oid,
                    "parent_id": pid_int,
                    "name": name,
                    "name_zh": nz,
                    "has_children": has_sub,
                    "is_folder": bool(pid_int is not None and pid_int not in node_ids),
                }
            )
            if len(hits) >= limit:
                break

        hits.sort(key=lambda x: (x.get("name_zh") or x.get("name") or ""))
        self._send_json({"ok": True, "source": "mysql", "q": q, "items": hits[:limit]})

    def _handle_wb_subject_catalog_local_branches(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_wb_subject_catalog_local_branches

        return handle_wb_subject_catalog_local_branches(self, parsed)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path or "")
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        routes: dict[str, Any] = {
            "/api/wb/seller-info": self._handle_seller_info_post,
            "/api/auth/register": self._handle_auth_register,
            "/api/auth/login": self._handle_auth_login,
            "/api/auth/logout": self._handle_auth_logout,
            "/api/auth/profile": self._handle_auth_profile_merge,
            "/api/user/shops": self._handle_user_shops_post,
            "/api/user/bookmarks": self._handle_user_bookmarks_post,
            "/api/user/bookmarks/update": self._handle_user_bookmarks_update,
            "/api/user/bookmarks/delete": self._handle_user_bookmarks_delete,
            "/api/user/shops/warehouses-sync": self._handle_user_shops_warehouses_sync,
            "/api/user/shops/warehouses-fetch-test": self._handle_user_shops_warehouses_fetch_test_post,
            "/api/user/shops/offices-fetch-test": self._handle_user_shops_offices_fetch_test_post,
            "/api/collected-products/claim": self._handle_collected_products_claim,
            "/api/collected-products/publish": self._handle_collected_products_publish,
            "/api/collected-products/mark-publish-failed": self._handle_collected_products_mark_publish_failed,
            "/api/collected-products/delete": self._handle_collected_products_delete,
            "/api/collected-products/clear-draft-collection": self._handle_collected_products_clear_draft_collection,
            "/api/collected-products/batch-draft-title-affix": self._handle_collected_products_batch_draft_title_affix,
            "/api/admin/collected-products/delete": self._handle_admin_collected_products_delete,
            "/api/collected-products/batch-price-stock": self._handle_collected_products_batch_price_stock,
            "/api/collected-products/export-lingerie-excel": self._handle_collected_products_export_lingerie_excel,
            "/api/collected-products/export-bulk-xlsx": self._handle_collected_products_export_bulk_xlsx,
            "/api/excel-tasks/create": self._handle_excel_tasks_create,
            "/api/excel-tasks/delete": self._handle_excel_tasks_delete,
            "/api/excel-tasks/publish": self._handle_excel_tasks_publish,
            "/api/excel-tasks/publish-prep": self._handle_excel_tasks_publish_prep,
            "/api/excel-tasks/publish-assemble": self._handle_excel_tasks_publish_assemble,
            "/api/excel-tasks/publish-finish": self._handle_excel_tasks_publish_finish,
            "/api/excel-tasks/items": self._handle_excel_tasks_items,
            "/api/excel-tasks/items/sync-missing": self._handle_excel_tasks_items_sync_missing,
            "/api/excel-tasks/remark": self._handle_excel_tasks_remark,
            "/api/collected-products/batch-estimate-package-dims": self._handle_collected_products_batch_estimate_package_dims,
            "/api/collected-products/merge-seller-cards": self._handle_collected_products_merge_seller_cards,
            "/api/collected-products/batch-import-from-market": self._handle_collected_products_batch_import_from_market,
            "/api/collected-products/publish-price": self._handle_collected_products_publish_price,
            "/api/wb/seller-card-update": self._handle_wb_seller_card_update,
            "/api/analytics/funnel": self._handle_analytics_funnel_post,
            "/api/analytics/trash-delete": self._handle_analytics_trash_delete_post,
            "/api/dashboard/register": self._handle_dashboard_register_post,
            "/api/dashboard/refresh": self._handle_dashboard_refresh_post,
            "/api/collected-product/save": self._handle_collected_product_save,
            "/api/wb/estimate-package-dims": self._handle_wb_estimate_package_dims,
            "/api/wb/stock-mgmt/update-stocks": self._handle_wb_stock_mgmt_update_stocks,
            "/api/wb/all-products/sync": self._handle_wb_all_products_sync,
            "/api/wb/all-products/sync-search": self._handle_wb_all_products_sync_search,
            "/api/wb/all-products/stock-sync": self._handle_wb_all_products_stock_sync,
            "/api/wb/all-products/price-sync": self._handle_wb_all_products_price_sync,
            "/api/wb/all-products/delete": self._handle_wb_all_products_delete_post,
            "/api/wb/all-products/inline-price": self._handle_wb_all_products_inline_price,
            "/api/wb/all-products/batch-edit": self._handle_wb_all_products_batch_edit,
            "/api/wb/all-products/clone-to-collect": self._handle_wb_all_products_clone_to_collect_post,
            "/api/wb/all-products/tag-create": self._handle_wb_all_products_tag_create_post,
            "/api/wb/all-products/tag-link": self._handle_wb_all_products_tag_link_post,
            "/api/wb/all-products/tag-unlink": self._handle_wb_all_products_tag_unlink_post,
            "/api/wb/all-products/tag-clear": self._handle_wb_all_products_tag_clear_post,
            "/api/wb/all-products/tag-update": self._handle_wb_all_products_tag_update_post,
            "/api/wb/all-products/tag-delete": self._handle_wb_all_products_tag_delete_post,
            "/api/wb/all-products/tags-reconcile": self._handle_wb_all_products_tags_reconcile_post,
            "/api/wb/content-brands/translate": self._handle_wb_content_brands_translate_post,
            "/api/wb/fbs/orders/sync-new": self._handle_wb_fbs_orders_sync_new,
            "/api/wb/fbs/orders/sync-range": self._handle_wb_fbs_orders_sync_range,
            "/api/wb/fbs/orders/status-refresh": self._handle_wb_fbs_orders_status_refresh,
            "/api/wb/fbs/orders/cancel": self._handle_wb_fbs_orders_cancel,
            "/api/wb/fbs/orders/stickers": self._handle_wb_fbs_orders_stickers,
            "/api/wb/fbs/orders/stickers-cross-border": self._handle_wb_fbs_orders_stickers_cross_border,
            "/api/wb/fbs/orders/meta": self._handle_wb_fbs_orders_meta,
            "/api/wb/fbs/supplies/sync": self._handle_wb_fbs_supplies_sync,
            "/api/wb/fbs/supplies/create": self._handle_wb_fbs_supplies_create,
            "/api/wb/fbs/supplies/add-orders": self._handle_wb_fbs_supplies_add_orders,
            "/api/wb/fbs/supplies/deliver": self._handle_wb_fbs_supplies_deliver,
            "/api/wb/fbs/supplies/trbx/add": self._handle_wb_fbs_supplies_trbx_add,
            "/api/wb/fbs/supplies/trbx/delete": self._handle_wb_fbs_supplies_trbx_delete,
            "/api/wb/fbs/supplies/trbx/stickers": self._handle_wb_fbs_supplies_trbx_stickers,
            "/api/product-video-upload": self._handle_product_video_upload,
            "/api/product-image-upload": self._handle_product_image_upload,
            "/api/chajian/collect-card": self._handle_chajian_collect_card,
            "/api/seerfar/wb/search": self._handle_seerfar_wb_search,
            "/api/seerfar/login": self._handle_seerfar_login,
            "/api/seerfar/credentials": self._handle_seerfar_credentials_post,
            "/api/collect-nm-queue/submit": self._handle_collect_nm_queue_submit_post,
            "/api/collect-nm-queue/ack": self._handle_collect_nm_queue_ack_post,
            "/api/config/wb-cookie": self._handle_config_wb_cookie_post,
            "/api/wb-collect/enqueue": self._handle_wb_collect_enqueue_post,
            "/api/wb-collect/start": self._handle_wb_collect_start_post,
            "/api/wb-collect/pause": self._handle_wb_collect_pause_post,
            "/api/wb-collect/resume": self._handle_wb_collect_resume_post,
            "/api/wb-collect/clear": self._handle_wb_collect_clear_post,
            "/api/wb-collect/cancel": self._handle_wb_collect_cancel_post,
            "/api/wb-collect/log/clear": self._handle_wb_collect_log_clear_post,
            "/api/wb-collect/list-only": self._handle_wb_collect_list_only_post,
            "/api/wb-collect/log/append": self._handle_wb_collect_log_append_post,
            "/api/translate/zh-ru": self._handle_translate_zh_ru_post,
            # ---- 客户沟通 POST/PATCH/DELETE(代理到 feedbacks-api) ----
            "/api/wb/comm/feedbacks/answer": self._handle_comm_feedback_answer,
            "/api/wb/comm/feedbacks/answer-edit": self._handle_comm_feedback_answer_edit,
            "/api/wb/comm/feedbacks/complaint": self._handle_comm_feedback_complaint,
            "/api/wb/comm/questions/patch": self._handle_comm_question_patch,
            "/api/wb/comm/chats/message": self._handle_comm_chats_message,
            "/api/wb/comm/templates/create": self._handle_comm_templates_create,
            "/api/wb/comm/templates/update": self._handle_comm_templates_update,
            "/api/wb/comm/templates/delete": self._handle_comm_templates_delete,
            # ---- FBW POST ----
            "/api/wb/fbw/acceptance/options": self._handle_fbw_acceptance_options,
            # ---- Promotion POST ----
            "/api/wb/promo/adv/adverts": self._handle_promo_adv_adverts,
            "/api/wb/promo/adv/rename": self._handle_promo_adv_rename,
            "/api/wb/promo/adv/cpm": self._handle_promo_adv_cpm_change,
            "/api/wb/promo/adv/create-auto": self._handle_promo_adv_create_auto,
            "/api/wb/promo/adv/create-seacat": self._handle_promo_adv_create_seacat,
            "/api/wb/promo/adv/nms": self._handle_promo_adv_nms_by_subject,
            "/api/wb/promo/budget/deposit": self._handle_promo_budget_deposit,
            "/api/wb/promo/stats/fullstats": self._handle_promo_fullstats,
            "/api/wb/promo/calendar/upload": self._handle_promo_calendar_upload,
            "/api/wb/promo/prices/upload": self._handle_promo_prices_upload,
            "/api/wb/promo/prices/club-upload": self._handle_promo_prices_club_upload,
            "/api/wb/promo/search/set-plus": self._handle_promo_search_set_plus,
            "/api/wb/promo/search/set-excluded": self._handle_promo_search_set_excluded,
            "/api/wb/promo/auto/set-excluded": self._handle_promo_auto_set_excluded,
        }
        fn = routes.get(path)
        if fn:
            fn()
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path or "")
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        routes_no_args: dict[str, Any] = {
            "/api/collected-counts": self._handle_collected_counts,
            "/api/auth/me": self._handle_auth_me,
            "/api/user/shops": self._handle_user_shops_get,
            "/api/user/bookmarks": self._handle_user_bookmarks_get,
            "/api/chajian/ping": self._handle_chajian_ping,
            "/api/seerfar/meta": self._handle_seerfar_meta,
            "/api/seerfar/credentials": self._handle_seerfar_credentials_get,
            "/api/collect-nm-queue/pending": self._handle_collect_nm_queue_pending_get,
            "/api/config/wb-cookie": self._handle_config_wb_cookie_get,
            "/api/wb-collect/queue": self._handle_wb_collect_queue_get,
            "/api/wb-collect/log": self._handle_wb_collect_log_get,
            "/api/admin/whoami": self._handle_admin_whoami,
            "/api/admin/users": self._handle_admin_users_list,
            "/api/admin/shops": self._handle_admin_shops_list,
        }
        fn0 = routes_no_args.get(path)
        if fn0:
            fn0()
            return

        routes_with_parsed: dict[str, Any] = {
            "/api/collected-products/warehouse-catalog-names": self._handle_collected_products_warehouse_catalog_names,
            "/api/collected-products": self._handle_collected_products,
            "/api/publish-progress-log": self._handle_publish_progress_log_get,
            "/api/analytics/trash": self._handle_analytics_trash_get,
            "/api/dashboard/orders": self._handle_dashboard_orders_get,
            "/api/dashboard/sales": self._handle_dashboard_sales_get,
            "/api/dashboard/stocks": self._handle_dashboard_stocks_get,
            "/api/dashboard/summary": self._handle_dashboard_summary_get,
            "/api/dashboard/daily-rollup": self._handle_dashboard_daily_rollup_get,
            "/api/dashboard/sync-status": self._handle_dashboard_sync_status_get,
            "/api/dashboard/global-status": self._handle_dashboard_global_status_get,
            "/api/chajian/wb-token": self._handle_chajian_wb_token_get,
            "/api/user/shops/warehouses": self._handle_user_shops_warehouses_get,
            "/api/wb/all-products/db/warehouses": self._handle_wb_all_products_db_warehouses,
            "/api/wb/all-products/db/prices": self._handle_wb_all_products_db_prices,
            "/api/wb/all-products/tags": self._handle_wb_all_products_tags_get,
            "/api/wb/all-products/tags-local": self._handle_wb_all_products_tags_local_get,
            "/api/wb/all-products/db": self._handle_wb_all_products_db,
            "/api/wb/all-products/sync-status": self._handle_wb_all_products_sync_status,
            "/api/wb/all-products/stock-sync-status": self._handle_wb_all_products_stock_sync_status,
            "/api/wb/all-products/price-sync-status": self._handle_wb_all_products_price_sync_status,
            "/api/excel-tasks/list": self._handle_excel_tasks_list,
            "/api/excel-tasks/items/stream": self._handle_excel_tasks_items_stream,
            "/api/wb/fbs/orders/db": self._handle_wb_fbs_orders_db,
            "/api/wb/fbs/sync-status": self._handle_wb_fbs_sync_status,
            "/api/wb/fbs/supplies/db": self._handle_wb_fbs_supplies_db,
            "/api/wb/fbs/supplies/detail": self._handle_wb_fbs_supplies_detail,
            "/api/wb/fbs/supplies/trbx": self._handle_wb_fbs_supplies_trbx_get,
            "/api/wb/fbs/supplies/barcode": self._handle_wb_fbs_supplies_barcode,
            "/api/wb/fbs/reshipment": self._handle_wb_fbs_reshipment,
            "/api/wb/content/object-all": self._handle_wb_content_object_all,
            "/api/wb/subject-charcs": self._handle_wb_subject_charcs_get,
            "/api/wb/content-brands": self._handle_wb_content_brands_get,
            "/api/wb/content/directory": self._handle_wb_content_directory_get,
            "/api/wb/subject-path": self._handle_wb_subject_path,
            "/api/wb/subject-catalog/local-branches": self._handle_wb_subject_catalog_local_branches,
            "/api/wb/subject-catalog/leaves-under": self._handle_wb_subject_catalog_leaves_under,
            "/api/wb/subject-catalog/search": self._handle_wb_subject_catalog_search,
            "/api/wb/seller-card-for-edit": self._handle_wb_seller_card_for_edit,
            "/api/collected-product": self._handle_collected_product_get,
            "/api/product-video-file": self._handle_product_video_file,
            "/api/product-image-file": self._handle_product_image_file,
            # ---- 客户沟通(Questions / Feedbacks / Chats / Templates / Reports) ----
            "/api/wb/comm/new-counts": self._handle_comm_new_counts,
            "/api/wb/comm/feedbacks/count-unanswered": self._handle_comm_feedbacks_count_unanswered,
            "/api/wb/comm/feedbacks/list": self._handle_comm_feedbacks_list,
            "/api/wb/comm/feedback": self._handle_comm_feedback_detail,
            "/api/wb/comm/supplier-valuations": self._handle_comm_supplier_valuations,
            "/api/wb/comm/questions/count-unanswered": self._handle_comm_questions_count_unanswered,
            "/api/wb/comm/questions/list": self._handle_comm_questions_list,
            "/api/wb/comm/question": self._handle_comm_question_detail,
            "/api/wb/comm/chats/list": self._handle_comm_chats_list,
            "/api/wb/comm/chats/events": self._handle_comm_chats_events,
            "/api/wb/comm/templates": self._handle_comm_templates_list,
            "/api/wb/comm/questions/report": self._handle_comm_questions_report,
            "/api/wb/comm/feedbacks/report": self._handle_comm_feedbacks_report,
            # ---- FBW 供应(Information for Forming Supplies + Supplies) ----
            "/api/wb/fbw/acceptance/coefficients": self._handle_fbw_acceptance_coefficients,
            "/api/wb/fbw/warehouses": self._handle_fbw_warehouses,
            "/api/wb/fbw/supplies/list": self._handle_fbw_supplies_list,
            "/api/wb/fbw/supplies/detail": self._handle_fbw_supply_detail,
            # ---- Promotion(广告 / 财务 / 统计 / 促销日历 / 价格) ----
            "/api/wb/promo/adv/count": self._handle_promo_adv_count,
            "/api/wb/promo/adv/start": self._handle_promo_adv_control,
            "/api/wb/promo/adv/pause": self._handle_promo_adv_control,
            "/api/wb/promo/adv/stop": self._handle_promo_adv_control,
            "/api/wb/promo/adv/delete": self._handle_promo_adv_control,
            "/api/wb/promo/adv/config": self._handle_promo_adv_config,
            "/api/wb/promo/adv/subjects": self._handle_promo_adv_subjects,
            "/api/wb/promo/adv/auto/update-nm": self._handle_promo_adv_auto_update_nm,
            "/api/wb/promo/balance": self._handle_promo_balance,
            "/api/wb/promo/budget": self._handle_promo_budget,
            "/api/wb/promo/payments": self._handle_promo_payments,
            "/api/wb/promo/upd": self._handle_promo_upd,
            "/api/wb/promo/stats/auto-stat": self._handle_promo_auto_stat,
            "/api/wb/promo/stats/auto-stat-words": self._handle_promo_auto_stat_words,
            "/api/wb/promo/stats/stat-words": self._handle_promo_stat_words,
            "/api/wb/promo/stats/keywords": self._handle_promo_keywords_daily,
            "/api/wb/promo/calendar/list": self._handle_promo_calendar_list,
            "/api/wb/promo/calendar/details": self._handle_promo_calendar_details,
            "/api/wb/promo/calendar/nomenclatures": self._handle_promo_calendar_nomenclatures,
            "/api/wb/promo/prices/list": self._handle_promo_prices_list,
            "/api/wb/promo/prices/quarantine": self._handle_promo_prices_quarantine,
            "/api/wb/promo/search/set-fixed": self._handle_promo_search_set_fixed,
        }
        fn = routes_with_parsed.get(path)
        if fn:
            fn(parsed)
            return
        # Vue SPA（Vite 构建到 wbweb/app/）：/app/* 无对应文件时回退 index.html，供 History 路由刷新
        if path == "/app" or path.startswith("/app/"):
            import os

            qs = ("?" + parsed.query) if parsed.query else ""
            rel = path[5:].lstrip("/") if path.startswith("/app/") else ""
            if path == "/app" or not rel or rel.endswith("/"):
                rel_candidate = "index.html"
            else:
                rel_candidate = rel
            spa_abs = os.path.join(WEB_ROOT, "app", rel_candidate)
            if os.path.isfile(spa_abs):
                self.path = "/app/" + rel_candidate + qs
            else:
                self.path = "/app/index.html" + qs
            return super().do_GET()
        return super().do_GET()

    def _handle_auth_register(self):
        import wb_auth_db

        p = self._read_json_body()
        ok, msg, uid = wb_auth_db.register_user(
            p.get("username"),
            p.get("password") or "",
            p.get("email"),
            p.get("display_name"),
        )
        if ok:
            self._json_ok(message=msg, user_id=uid)
        else:
            self._bad_request(msg)

    def _handle_auth_login(self):
        import wb_auth_db

        p = self._read_json_body()
        ok, msg, user, token = wb_auth_db.login_user(p.get("username"), p.get("password") or "")
        if ok and user and token:
            self._json_ok(message=msg, token=token, user=user)
        else:
            self._unauthorized(msg)

    def _handle_auth_logout(self):
        import wb_auth_db

        p = self._read_json_body()
        tok = (p.get("token") or self._session_token_from_request() or "").strip()
        wb_auth_db.logout_session(tok)
        self._json_ok()

    def _handle_auth_profile_merge(self):
        """POST /api/auth/profile：请求体为 JSON 对象，浅层合并到当前用户 wb_users.profile_json。"""
        if not self._ensure_login():
            return
        import wb_auth_db

        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized("未登录或会话已过期")
            return
        uid = int(u["id"])
        ok, msg = wb_auth_db.merge_user_profile_json(uid, p)
        if ok:
            self._json_ok(message=msg)
        else:
            self._send_json({"ok": False, "error": msg}, 400)

    def _handle_auth_me(self):
        u = self._get_auth_user()
        if not u:
            self._unauthorized("未登录或会话已过期")
            return
        self._json_ok(user=u)

    def _handle_user_shops_post(self):
        import wb_api
        import wb_auth_db

        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        tok = (p.get("token") or p.get("wb_api_token") or "").strip()
        seller = p.get("seller")
        if not isinstance(seller, dict):
            seller = None
        seller_users = p.get("seller_users")
        if seller_users is not None and not isinstance(seller_users, dict):
            seller_users = None
        if not tok:
            self._bad_request("缺少 WB Token")
            return
        if seller is None:
            r = wb_api.get_seller_info(tok)
            if not r.get("success"):
                self._bad_request(r.get("error") or "Token 无效")
                return
            seller = r.get("data") if isinstance(r.get("data"), dict) else {}
        ok, msg, sid = wb_auth_db.add_user_shop(int(u["id"]), tok, seller, seller_users=seller_users)
        if ok:
            self._json_ok(message=msg, shop_id=sid)
        else:
            self._bad_request(msg)

    def _handle_user_shops_get(self):
        if not self._ensure_login():
            return
        import wb_auth_db

        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        shops = wb_auth_db.list_user_shops(int(u["id"]))
        self._json_ok(shops=shops)

    # ---- 桌面浏览器收藏夹（按账号同步）----
    def _handle_user_bookmarks_get(self):
        from wbweb.wb_bookmarks_handlers import handle_bookmarks_get
        handle_bookmarks_get(self)

    def _handle_user_bookmarks_post(self):
        from wbweb.wb_bookmarks_handlers import handle_bookmarks_post
        handle_bookmarks_post(self)

    def _handle_user_bookmarks_delete(self):
        from wbweb.wb_bookmarks_handlers import handle_bookmarks_delete
        handle_bookmarks_delete(self)

    def _handle_user_bookmarks_update(self):
        from wbweb.wb_bookmarks_handlers import handle_bookmarks_update
        handle_bookmarks_update(self)

    def _handle_seller_info_post(self):
        if not self._ensure_login():
            return
        p = self._read_json_body()
        token = (p.get("token") or p.get("api_key") or "").strip()
        if not token:
            self._bad_request("请填写 WB API Token（Key）")
            return
        try:
            import wb_api
        except ImportError as e:
            self._server_error(f"无法加载 wb_api: {e}")
            return
        r = wb_api.get_seller_info(token)
        if r.get("success"):
            self._json_ok(seller=r.get("data") if isinstance(r.get("data"), dict) else {})
        else:
            self._json_err(200, r.get("error") or "WB 接口返回失败", seller=None)

    def _handle_collected_products_warehouse_catalog_names(
        self, parsed: urllib.parse.ParseResult
    ):
        from wbweb.wb_aux_handlers import handle_collected_products_warehouse_catalog_names

        return handle_collected_products_warehouse_catalog_names(self, parsed)

    def _handle_collected_products(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_collected_products

        return handle_collected_products(self, parsed)

    def _handle_collected_counts(self):
        import time as _time_cc

        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._server_error(str(e))
            return
        _cc_t0 = _time_cc.perf_counter()
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query or "")
        qs_ex = (qs.get("exclude_published_seller_sid") or [""])[0] or ""
        exclude_published_seller_sid = qs_ex.strip()[:128] if qs_ex.strip() else None
        qs_pub = (qs.get("seller_sid") or [""])[0] or ""
        published_filter_seller_sid = qs_pub.strip()[:128] if qs_pub.strip() else None
        subj_blocks = qs.get("subject_ids") or []
        subject_leaf_ids: list[int] = []
        seen_subj: set[int] = set()
        for block in subj_blocks:
            for part in str(block or "").split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    xi = int(part)
                except ValueError:
                    continue
                if xi > 0 and xi not in seen_subj:
                    seen_subj.add(xi)
                    subject_leaf_ids.append(xi)
                    if len(subject_leaf_ids) >= 800:
                        break
            if len(subject_leaf_ids) >= 800:
                break
        subj_kw = subject_leaf_ids if subject_leaf_ids else None
        u = self._get_auth_user()
        uid = int(u["id"])
        stats = wb_db.count_collected_by_status(
            auth_user_id=uid,
            exclude_published_seller_sid=exclude_published_seller_sid,
            subject_leaf_ids=subj_kw,
            published_filter_seller_sid=published_filter_seller_sid,
        )
        _cc_t1 = _time_cc.perf_counter()
        draft_n = int(stats.get("draft", stats.get("collecting", 0)))
        edited_n = int(stats.get("edited", stats.get("unclaimed", 0)))
        if _wb_web_verbose():
            print(
                f"[wbweb][collected-counts] uid={uid} ex_pub={'y' if exclude_published_seller_sid else 'n'} "
                f"count_db_ms={(_cc_t1 - _cc_t0) * 1000.0:.1f} "
                f"total_ms={(_cc_t1 - _cc_t0) * 1000.0:.1f}",
                flush=True,
            )
        self._json_ok(
            draft=draft_n,
            edited=edited_n,
            collecting=draft_n,
            unclaimed=edited_n,
            claimed=int(stats.get("claimed", 0)),
            published=int(stats.get("published", 0)),
            failed=int(stats.get("failed", 0)),
        )

    def _handle_publish_progress_log_get(self, parsed: urllib.parse.ParseResult) -> None:
        from wbweb.wb_aux_handlers import handle_publish_progress_log_get

        return handle_publish_progress_log_get(self, parsed)

    def _resolve_user_shop_token(self, seller_sid: str) -> tuple[int, str, str]:
        """
        返回 (http_code, error, token)；http_code=0 表示成功。
        """
        import wb_auth_db

        sid = (seller_sid or "").strip()
        if not sid:
            return 400, "缺少 seller_sid", ""
        u = self._get_auth_user()
        uid = int(u["id"])
        if not wb_auth_db.user_has_shop_sid(uid, sid):
            return 403, "该店铺未绑定到当前账号", ""
        token = wb_auth_db.get_wb_api_token_for_shop(uid, sid)
        if not token:
            return 400, "该店铺未配置 API Token", ""
        return 0, "", token

    def _resolve_user_shop_token_viewonly(self, seller_sid: str) -> tuple[int, str, str]:
        """
        看板/分析等 **只读** 场景用。超管绕过归属校验，任取一份有效 Token。
        非超管行为与 _resolve_user_shop_token 一致。
        """
        sid = (seller_sid or "").strip()
        if not sid:
            return 400, "缺少 seller_sid", ""
        # 真实登录用户（忽略 impersonation）是否为超管
        real_user = self._get_session_real_user()
        if isinstance(real_user, dict) and self._is_super_admin_user(real_user):
            try:
                import wb_dashboard_db as _ddb

                _uid, token = _ddb.get_any_token_for_sid(sid)
                if token:
                    return 0, "", token
            except Exception:
                pass
            # 超管但这个 sid 没有任何账号配置 Token → 直接给错误
            return 400, "该店铺没有任何账号配置 API Token", ""
        return self._resolve_user_shop_token(sid)

    def _get_published_row_for_wb_update(
        self, uid: int, nm_id: int, seller_sid: str, seller_nm_id: int
    ) -> tuple[dict | None, str, int]:
        """已发布 Tab 编辑：校验采集 nm、店铺 seller_sid、卖家 nm 与本地发布记录一致。返回 (row, error, http_code)；成功时 error 为空且 code 为 0。"""
        import wb_db

        row = wb_db.get_collected_product(nm_id, auth_user_id=int(uid))
        if not row:
            return None, "商品不存在", 404
        if int(row.get("claim_status") or 0) != 2:
            return None, "仅已发布商品可同步到 Wildberries（claim_status=2）", 400
        cs = str(row.get("claimed_seller_sid") or "").strip()
        sid_arg = str(seller_sid or "").strip()
        if cs:
            if cs != sid_arg:
                return None, "绑定店铺 seller_sid 与请求不一致", 400
        else:
            pubs_chk = wb_db._published_shops_list_from_raw(row.get("published_shops_json"))
            if not any(str(it.get("seller_sid") or "").strip() == sid_arg for it in pubs_chk):
                return (
                    None,
                    "seller_sid 与本地发布记录不一致（未填绑定店铺列时须为 published_shops 中的店铺）",
                    400,
                )
        try:
            expect = int(seller_nm_id)
        except (TypeError, ValueError):
            expect = 0
        if expect <= 0:
            return None, "seller_nm_id 无效", 400

        pnm = row.get("publish_seller_nm_id")
        try:
            ps = int(pnm) if pnm is not None and str(pnm).strip() != "" else 0
        except (TypeError, ValueError):
            ps = 0

        nm_ok = ps == expect
        if not nm_ok:
            sid_key = str(seller_sid or "").strip()
            for it in wb_db._published_shops_list_from_raw(row.get("published_shops_json")):
                if str(it.get("seller_sid") or "").strip() != sid_key:
                    continue
                raw_snm = it.get("seller_nm_id")
                try:
                    entry_nm = (
                        int(raw_snm)
                        if raw_snm is not None and str(raw_snm).strip() != ""
                        else 0
                    )
                except (TypeError, ValueError):
                    entry_nm = 0
                if entry_nm == expect:
                    nm_ok = True
                    break

        if not nm_ok:
            return (
                None,
                "seller_nm_id 与本地发布记录不一致（请从「已发布」列表重新点编辑，或核对合并/多店记录）",
                400,
            )
        return row, "", 0

    def _wb_sync_published_fields_then_local(
        self, uid: int, nm_id: int, fields_delta: dict[str, Any]
    ) -> tuple[bool, str]:
        """
        已发布批量「发布」：先 Wildberries（content cards/update + 可选 Marketplace 库存），
        全部成功后再写入本地采集库（与单条 POST /api/wb/seller-card-update 语义一致）。
        """
        import wb_api
        import wb_auth_db
        import wb_db
        import wb_publish_service as wps

        if not fields_delta:
            return False, "无有效字段变更"
        row0 = wb_db.get_collected_product(nm_id, auth_user_id=int(uid))
        if not row0:
            return False, "商品不存在"
        resolved_sid, seller_nm_id = _resolve_published_wb_identity_for_row(row0)
        if not resolved_sid or seller_nm_id <= 0:
            return (
                False,
                "无法解析发布店铺与卖家 nmID（需 publish_seller_nm_id 或 published_shops_json 中有 seller_sid + seller_nm_id）",
            )

        row, err, _code = self._get_published_row_for_wb_update(
            uid, nm_id, resolved_sid, seller_nm_id
        )
        if not row:
            return False, err or "校验失败"

        if "sizes_json" in fields_delta:
            try:
                import wb_sizes_json_publish_save as wsp_save
            except ImportError:
                from wb import wb_sizes_json_publish_save as wsp_save
            try:
                from config import get_cny_rub_rate
            except ImportError:
                from wb.config import get_cny_rub_rate
            rate_sv = float(get_cny_rub_rate())
            if rate_sv <= 0:
                rate_sv = 11.5
            new_sz, sz_err = wsp_save.normalize_sizes_json_for_collected_save(
                fields_delta["sizes_json"], row.get("sizes_json"), rate_sv
            )
            if sz_err:
                return False, sz_err
            fields_delta["sizes_json"] = new_sz

        row_wb = copy.deepcopy(row)
        row_wb.update(fields_delta)

        touch_vendor = any(
            k in fields_delta
            for k in (
                "pending_stock_amount",
                "claimed_warehouse_id",
                "claimed_warehouse_name",
                "price_basic",
                "price_product",
                "sizes_json",
            )
        )
        if touch_vendor:
            csid = str(row_wb.get("claimed_seller_sid") or "").strip() or resolved_sid
            if not csid:
                return False, "保存价/仓需卖家店铺，但记录中无店铺标识"
            shop_db_id = wb_auth_db.get_shop_db_id_for_user_sid(int(uid), csid)
            if not shop_db_id:
                return False, "无法解析店铺数据库 id，请确认全局设置已绑定该店铺"
            existing_vc = str(row_wb.get("vendor_code") or "").strip()
            if not (existing_vc and not wb_db.is_platform_vendor_code(existing_vc, nm_id)):
                new_vc = wb_db.vendor_code_for_collect_product_row(
                    int(shop_db_id), row_wb, nm_id
                )
                if new_vc:
                    row_wb["vendor_code"] = new_vc

        vc_final = str(row_wb.get("vendor_code") or "").strip()
        if not vc_final:
            return False, "无法确定卖家货号 vendor_code"

        tc, terr, token = self._resolve_user_shop_token(resolved_sid)
        if tc:
            return False, terr or "店铺 Token 不可用"

        r = wb_api.content_cards_update_from_collected_row(
            token, seller_nm_id, row_wb, vc_final
        )
        if not r.get("success"):
            return False, str(r.get("error") or "Wildberries 商品卡更新失败")

        try:
            ps_raw = row_wb.get("pending_stock_amount")
            wh_raw = row_wb.get("claimed_warehouse_id")
            pi = (
                int(ps_raw)
                if ps_raw is not None and str(ps_raw).strip() != ""
                else 0
            )
            wi = (
                int(wh_raw)
                if wh_raw is not None and str(wh_raw).strip() != ""
                else 0
            )
        except (TypeError, ValueError):
            pi, wi = 0, 0
        if pi >= 1 and wi > 0:
            ok_s, log_s = wps.push_marketplace_stock_for_seller_nm(
                token, seller_nm_id, wi, pi
            )
            if not ok_s:
                return False, log_s

        persist: dict = dict(fields_delta)
        vc_rw = str(row_wb.get("vendor_code") or "").strip()
        if vc_rw:
            persist["vendor_code"] = vc_rw
        ok_p, msg_p = wb_db.update_collected_product_local(
            nm_id, persist, auth_user_id=int(uid)
        )
        if not ok_p:
            return False, f"WB 已接受但本地落库失败: {msg_p}"
        return True, ""

    def _handle_analytics_funnel_post(self):
        from wbweb.wb_aux_handlers import handle_analytics_funnel_post

        return handle_analytics_funnel_post(self)

    def _handle_analytics_trash_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_analytics_trash_get

        return handle_analytics_trash_get(self, parsed)

    def _handle_analytics_trash_delete_post(self):
        from wbweb.wb_aux_handlers import handle_analytics_trash_delete_post

        return handle_analytics_trash_delete_post(self)

    def _handle_dashboard_orders_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_orders_get

        return handle_dashboard_orders_get(self, parsed)

    def _handle_dashboard_sales_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_sales_get

        return handle_dashboard_sales_get(self, parsed)

    def _handle_dashboard_stocks_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_stocks_get

        return handle_dashboard_stocks_get(self, parsed)

    def _handle_dashboard_summary_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_summary_get

        return handle_dashboard_summary_get(self, parsed)

    def _handle_dashboard_daily_rollup_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_daily_rollup_get

        return handle_dashboard_daily_rollup_get(self, parsed)

    def _handle_dashboard_sync_status_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_sync_status_get

        return handle_dashboard_sync_status_get(self, parsed)

    def _handle_dashboard_register_post(self):
        from wbweb.wb_aux_handlers import handle_dashboard_register_post

        return handle_dashboard_register_post(self)

    def _handle_dashboard_refresh_post(self):
        from wbweb.wb_aux_handlers import handle_dashboard_refresh_post

        return handle_dashboard_refresh_post(self)

    def _handle_dashboard_global_status_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_aux_handlers import handle_dashboard_global_status_get

        return handle_dashboard_global_status_get(self, parsed)

    def _handle_user_shops_warehouses_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_user_shop_handlers import handle_user_shops_warehouses_get

        return handle_user_shops_warehouses_get(self, parsed)

    def _handle_user_shops_warehouses_sync(self):
        from wbweb.wb_user_shop_handlers import handle_user_shops_warehouses_sync

        return handle_user_shops_warehouses_sync(self)

    def _handle_user_shops_warehouses_fetch_test_post(self):
        from wbweb.wb_user_shop_handlers import handle_user_shops_warehouses_fetch_test_post

        return handle_user_shops_warehouses_fetch_test_post(self)

    def _handle_user_shops_offices_fetch_test_post(self):
        from wbweb.wb_user_shop_handlers import handle_user_shops_offices_fetch_test_post

        return handle_user_shops_offices_fetch_test_post(self)

    def _handle_wb_all_products_db(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_db

        return handle_wb_all_products_db(self, parsed)
    def _handle_wb_all_products_db_warehouses(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_db_warehouses

        return handle_wb_all_products_db_warehouses(self, parsed)
    def _handle_wb_all_products_db_prices(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_db_prices

        return handle_wb_all_products_db_prices(self, parsed)
    def _handle_wb_all_products_inline_price(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_inline_price

        return handle_wb_all_products_inline_price(self)

    def _handle_wb_all_products_batch_edit(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_batch_edit

        return handle_wb_all_products_batch_edit(self)

    def _handle_wb_all_products_clone_to_collect_post(self):
        from wbweb.wb_shop_products_handlers import handle_all_products_clone_to_collect

        return handle_all_products_clone_to_collect(self)
    def _handle_wb_all_products_inline_price_impl(self, wb_api, wb_auth_db, wb_db):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_inline_price_impl

        return handle_wb_all_products_inline_price_impl(self, wb_api, wb_auth_db, wb_db)
    def _handle_wb_all_products_sync(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_sync

        return handle_wb_all_products_sync(self)

    def _handle_wb_all_products_sync_search(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_sync_search

        return handle_wb_all_products_sync_search(self)

    def _handle_wb_all_products_sync_status(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_sync_status

        return handle_wb_all_products_sync_status(self, parsed)

    def _handle_wb_all_products_stock_sync(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_stock_sync

        return handle_wb_all_products_stock_sync(self)

    def _handle_wb_all_products_price_sync(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_price_sync

        return handle_wb_all_products_price_sync(self)

    def _handle_wb_all_products_delete_post(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_delete_post

        return handle_wb_all_products_delete_post(self)

    def _handle_wb_all_products_tags_get(self, parsed: urllib.parse.ParseResult):
        """
        GET /api/wb/all-products/tags?seller_sid= — Content 卖家标签列表；并在同一请求内按官方目录修剪本地 raw_json.tags（避免二次 POST 失败）。
        响应字段：tags、pruned_rows、reconcile_ok、reconcile_error（修剪失败时仍有 tags，便于下拉可用）。
        """
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e), "tags": []}, 500)
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        seller_sid = (qs.get("seller_sid") or [""])[0].strip()
        code, err, token = self._resolve_user_shop_token(seller_sid)
        if code:
            self._send_json({"ok": False, "error": err, "tags": []}, code)
            return
        r = wb_api.content_api_tags_list(token)
        if not r.get("success"):
            self._send_json(
                {"ok": False, "error": r.get("error") or "获取标签失败", "tags": []},
                400,
            )
            return
        tags_out = r.get("tags") or []
        pruned = 0
        reconcile_ok = True
        reconcile_error = ""
        try:
            u = self._get_auth_user()
            uid = int(u["id"])
            shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
            if shop_id is not None:
                official_ids = set()
                for t in tags_out:
                    if not isinstance(t, dict) or t.get("id") is None:
                        continue
                    try:
                        official_ids.add(int(t["id"]))
                    except (TypeError, ValueError):
                        continue
                pruned, dberr = wb_db.shop_products_prune_tags_to_official_ids(uid, int(shop_id), official_ids)
                if dberr:
                    reconcile_ok = False
                    reconcile_error = dberr
        except Exception as ex:
            reconcile_ok = False
            reconcile_error = str(ex)
        payload: dict = {
            "ok": True,
            "tags": tags_out,
            "pruned_rows": pruned if reconcile_ok else 0,
            "reconcile_ok": reconcile_ok,
        }
        if reconcile_error:
            payload["reconcile_error"] = reconcile_error
        self._send_json(payload)

    def _handle_wb_all_products_tags_local_get(self, parsed: urllib.parse.ParseResult):
        """
        GET /api/wb/all-products/tags-local?seller_sid=
        主数据源为 WB 官方目录（GET /content/v2/tags，含本店所有已创建但尚未挂到商品的标签）；
        WB 不可达或返回错误时，回退到本地 wb_shop_products.raw_json.tags 聚合，保证下拉始终可用。
        WB 结果 60s 进程级缓存（见 wb_db._WB_OFFICIAL_TAGS_CACHE），create/update/delete 接口主动失效。
        """
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e), "tags": []}, 500)
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        seller_sid = (qs.get("seller_sid") or [""])[0].strip()
        if not seller_sid:
            self._send_json({"ok": False, "error": "缺少 seller_sid", "tags": []}, 400)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is None:
            self._send_json({"ok": False, "error": "无法定位店铺记录", "tags": []}, 400)
            return
        code, token_err, token = self._resolve_user_shop_token(seller_sid)
        wb_tags: list[dict] | None = None
        wb_err: str = ""
        if code == 0 and token:
            cached = wb_db.wb_official_tags_cache_get(uid, int(shop_id))
            if cached is not None:
                wb_tags = cached
            else:
                r = wb_api.content_api_tags_list(token)
                if r.get("success"):
                    wb_tags = []
                    for t in r.get("tags") or []:
                        if not isinstance(t, dict) or t.get("id") is None:
                            continue
                        try:
                            tid_i = int(t["id"])
                        except (TypeError, ValueError):
                            continue
                        if tid_i < 1:
                            continue
                        wb_tags.append(
                            {
                                "id": tid_i,
                                "name": str(t.get("name") or "").strip()[:128],
                                "color": str(t.get("color") or "").strip()[:32],
                            }
                        )
                    wb_db.wb_official_tags_cache_put(uid, int(shop_id), wb_tags)
                else:
                    wb_err = str(r.get("error") or "")
        else:
            wb_err = token_err
        if wb_tags is not None:
            tags_sorted = sorted(
                wb_tags,
                key=lambda x: ((x.get("name") or "").lower() or ("id" + str(x["id"])), x["id"]),
            )
            payload = {"ok": True, "tags": tags_sorted, "source": "wb_api"}
            if wb_err:
                payload["wb_warning"] = wb_err
            self._send_json(payload)
            return
        tags, err = wb_db.shop_products_distinct_tags_from_snapshots(uid, int(shop_id))
        if err:
            self._send_json({"ok": False, "error": (wb_err or err), "tags": []}, 500)
            return
        payload = {"ok": True, "tags": tags, "source": "local_snapshots"}
        if wb_err:
            payload["wb_warning"] = wb_err
        self._send_json(payload)

    def _handle_wb_all_products_tags_reconcile_post(self):
        """
        POST /api/wb/all-products/tags-reconcile JSON { seller_sid }
        拉取 WB 当前卖家标签目录，将本地 wb_shop_products.raw_json.tags 中不在目录内的 id 全部移除。
        """
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = (p.get("seller_sid") or "").strip()
        code, err, token = self._resolve_user_shop_token(seller_sid)
        if code:
            self._send_json({"ok": False, "error": err}, code)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is None:
            self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
            return
        r = wb_api.content_api_tags_list(token)
        if not r.get("success"):
            self._send_json(
                {"ok": False, "error": r.get("error") or "无法获取官方标签列表"},
                400,
            )
            return
        official_ids = set()
        for t in r.get("tags") or []:
            if not isinstance(t, dict) or t.get("id") is None:
                continue
            try:
                official_ids.add(int(t["id"]))
            except (TypeError, ValueError):
                continue
        pruned, dberr = wb_db.shop_products_prune_tags_to_official_ids(uid, int(shop_id), official_ids)
        if dberr:
            self._send_json({"ok": False, "error": dberr, "pruned_rows": pruned}, 500)
            return
        self._send_json(
            {
                "ok": True,
                "pruned_rows": pruned,
                "official_tag_count": len(official_ids),
            }
        )

    def _handle_wb_all_products_tag_create_post(self):
        """POST /api/wb/all-products/tag-create JSON { seller_sid, name [, color] }。"""
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = (p.get("seller_sid") or "").strip()
        code, err, token = self._resolve_user_shop_token(seller_sid)
        if code:
            self._send_json({"ok": False, "error": err}, code)
            return
        name = (p.get("name") or "").strip()
        color = (p.get("color") or "").strip() or None
        r = wb_api.content_api_tag_create(token, name, color)
        if not r.get("success"):
            self._send_json({"ok": False, "error": r.get("error") or "创建失败"}, 400)
            return
        tid = r.get("tag_id")
        tag_obj: dict | None = None
        if tid is not None:
            try:
                tid_i = int(tid)
                tag_obj = {"id": tid_i, "name": name[:128], "color": (color or "D1CFD7")[:32]}
            except (TypeError, ValueError):
                tag_obj = None
        if tag_obj is None:
            lst = wb_api.content_api_tags_list(token)
            if lst.get("success"):
                for t in lst.get("tags") or []:
                    if str(t.get("name") or "").strip() == name.strip():
                        tag_obj = t
                        break
        if tag_obj is None:
            self._send_json({"ok": False, "error": "已创建但未解析到标签 id，请刷新标签列表"}, 500)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is not None:
            wb_db.wb_official_tags_cache_invalidate(uid, int(shop_id))
        self._send_json({"ok": True, "tag": tag_obj})

    def _handle_wb_all_products_tag_link_post(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_tag_link_post

        return handle_wb_all_products_tag_link_post(self)
    def _handle_wb_all_products_tag_unlink_post(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_tag_unlink_post

        return handle_wb_all_products_tag_unlink_post(self)
    def _handle_wb_all_products_tag_clear_post(self):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_tag_clear_post

        return handle_wb_all_products_tag_clear_post(self)
    def _handle_wb_all_products_tag_update_post(self):
        """POST /api/wb/all-products/tag-update JSON { seller_sid, tag_id, name [, color] }。"""
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = (p.get("seller_sid") or "").strip()
        code, err, token = self._resolve_user_shop_token(seller_sid)
        if code:
            self._send_json({"ok": False, "error": err}, code)
            return
        try:
            tid = int(p.get("tag_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "tag_id 须为整数"}, 400)
            return
        if tid < 1:
            self._send_json({"ok": False, "error": "tag_id 须为正整数"}, 400)
            return
        name = (p.get("name") or "").strip()
        if not name:
            self._send_json({"ok": False, "error": "名称不能为空"}, 400)
            return
        lst = wb_api.content_api_tags_list(token)
        if not lst.get("success"):
            self._send_json({"ok": False, "error": lst.get("error") or "无法获取标签列表"}, 400)
            return
        cur: dict | None = None
        for t in lst.get("tags") or []:
            if isinstance(t, dict) and t.get("id") is not None:
                try:
                    if int(t["id"]) == tid:
                        cur = t
                        break
                except (TypeError, ValueError):
                    continue
        if cur is None:
            self._send_json({"ok": False, "error": "找不到该标签或已被删除"}, 400)
            return
        color_in = (p.get("color") or "").strip()
        color_use = color_in if color_in else str(cur.get("color") or "").strip() or "D1CFD7"
        r = wb_api.content_api_tag_update(token, tid, name, color_use)
        if not r.get("success"):
            self._send_json({"ok": False, "error": r.get("error") or "改名失败"}, 400)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is not None:
            wb_db.wb_official_tags_cache_invalidate(uid, int(shop_id))
        self._send_json(
            {
                "ok": True,
                "tag": {
                    "id": tid,
                    "name": name[:15],
                    "color": color_use[:32],
                },
            }
        )

    def _handle_wb_all_products_tag_delete_post(self):
        """POST /api/wb/all-products/tag-delete JSON { seller_sid, tag_id }。"""
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = (p.get("seller_sid") or "").strip()
        code, err, token = self._resolve_user_shop_token(seller_sid)
        if code:
            self._send_json({"ok": False, "error": err}, code)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is None:
            self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
            return
        try:
            tid = int(p.get("tag_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "tag_id 须为整数"}, 400)
            return
        if tid < 1:
            self._send_json({"ok": False, "error": "tag_id 须为正整数"}, 400)
            return
        r = wb_api.content_api_tag_delete(token, tid)
        if not r.get("success"):
            self._send_json({"ok": False, "error": r.get("error") or "删除标签失败"}, 400)
            return
        wb_db.wb_official_tags_cache_invalidate(uid, int(shop_id))
        stripped, dberr = wb_db.shop_products_remove_tag_from_all_raw_json(uid, int(shop_id), tid)
        if dberr:
            self._send_json(
                {
                    "ok": False,
                    "error": "WB 已删除标签，但本地库批量移除该标签失败：" + dberr,
                    "tag_id": tid,
                },
                500,
            )
            return
        self._send_json({"ok": True, "tag_id": tid, "local_snapshots_updated": stripped})

    def _handle_wb_all_products_stock_sync_status(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_stock_sync_status

        return handle_wb_all_products_stock_sync_status(self, parsed)

    def _handle_wb_all_products_price_sync_status(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_all_products_price_sync_status

        return handle_wb_all_products_price_sync_status(self, parsed)

    def _handle_wb_fbs_orders_db(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_db

        return handle_wb_fbs_orders_db(self, parsed)

    def _handle_wb_fbs_sync_status(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_sync_status

        return handle_wb_fbs_sync_status(self, parsed)

    def _handle_wb_fbs_orders_sync_new(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_sync_new

        return handle_wb_fbs_orders_sync_new(self)

    def _handle_wb_fbs_orders_sync_range(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_sync_range

        return handle_wb_fbs_orders_sync_range(self)

    def _handle_wb_fbs_orders_status_refresh(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_status_refresh

        return handle_wb_fbs_orders_status_refresh(self)

    def _handle_wb_fbs_orders_cancel(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_cancel

        return handle_wb_fbs_orders_cancel(self)

    def _handle_wb_fbs_orders_stickers(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_stickers

        return handle_wb_fbs_orders_stickers(self)

    def _handle_wb_fbs_orders_stickers_cross_border(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_stickers_cross_border

        return handle_wb_fbs_orders_stickers_cross_border(self)

    def _handle_wb_fbs_orders_meta(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_orders_meta

        return handle_wb_fbs_orders_meta(self)

    def _handle_wb_fbs_supplies_db(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_db

        return handle_wb_fbs_supplies_db(self, parsed)

    def _handle_wb_fbs_supplies_sync(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_sync

        return handle_wb_fbs_supplies_sync(self)

    def _handle_wb_fbs_supplies_create(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_create

        return handle_wb_fbs_supplies_create(self)

    def _handle_wb_fbs_supplies_add_orders(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_add_orders

        return handle_wb_fbs_supplies_add_orders(self)

    def _handle_wb_fbs_supplies_deliver(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_deliver

        return handle_wb_fbs_supplies_deliver(self)

    def _handle_wb_fbs_supplies_detail(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_detail

        return handle_wb_fbs_supplies_detail(self, parsed)

    def _handle_wb_fbs_supplies_trbx_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_trbx_get

        return handle_wb_fbs_supplies_trbx_get(self, parsed)

    def _handle_wb_fbs_supplies_trbx_add(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_trbx_add

        return handle_wb_fbs_supplies_trbx_add(self)

    def _handle_wb_fbs_supplies_trbx_delete(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_trbx_delete

        return handle_wb_fbs_supplies_trbx_delete(self)

    def _handle_wb_fbs_supplies_trbx_stickers(self):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_trbx_stickers

        return handle_wb_fbs_supplies_trbx_stickers(self)

    def _handle_wb_fbs_supplies_barcode(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_supplies_barcode

        return handle_wb_fbs_supplies_barcode(self, parsed)

    def _handle_wb_fbs_reshipment(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_fbs_handlers import handle_wb_fbs_reshipment

        return handle_wb_fbs_reshipment(self, parsed)

    # ============================================================
    #                  客户沟通 (Comm) 代理
    # ============================================================
    def _handle_comm_new_counts(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedbacks_new_count
        return handle_feedbacks_new_count(self, parsed)

    def _handle_comm_feedbacks_count_unanswered(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedbacks_count_unanswered
        return handle_feedbacks_count_unanswered(self, parsed)

    def _handle_comm_feedbacks_list(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedbacks_list
        return handle_feedbacks_list(self, parsed)

    def _handle_comm_feedback_detail(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedback_detail
        return handle_feedback_detail(self, parsed)

    def _handle_comm_supplier_valuations(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedback_supplier_valuations
        return handle_feedback_supplier_valuations(self, parsed)

    def _handle_comm_feedback_answer(self):
        from wbweb.wb_communications_handlers import handle_feedback_answer
        return handle_feedback_answer(self)

    def _handle_comm_feedback_answer_edit(self):
        from wbweb.wb_communications_handlers import handle_feedback_answer_edit
        return handle_feedback_answer_edit(self)

    def _handle_comm_feedback_complaint(self):
        from wbweb.wb_communications_handlers import handle_feedback_complaint
        return handle_feedback_complaint(self)

    def _handle_comm_questions_count_unanswered(self, parsed):
        from wbweb.wb_communications_handlers import handle_questions_count_unanswered
        return handle_questions_count_unanswered(self, parsed)

    def _handle_comm_questions_list(self, parsed):
        from wbweb.wb_communications_handlers import handle_questions_list
        return handle_questions_list(self, parsed)

    def _handle_comm_question_detail(self, parsed):
        from wbweb.wb_communications_handlers import handle_question_detail
        return handle_question_detail(self, parsed)

    def _handle_comm_question_patch(self):
        from wbweb.wb_communications_handlers import handle_question_patch
        return handle_question_patch(self)

    def _handle_comm_chats_list(self, parsed):
        from wbweb.wb_communications_handlers import handle_chats_list
        return handle_chats_list(self, parsed)

    def _handle_comm_chats_events(self, parsed):
        from wbweb.wb_communications_handlers import handle_chats_events
        return handle_chats_events(self, parsed)

    def _handle_comm_chats_message(self):
        from wbweb.wb_communications_handlers import handle_chats_message
        return handle_chats_message(self)

    def _handle_comm_templates_list(self, parsed):
        from wbweb.wb_communications_handlers import handle_templates_list
        return handle_templates_list(self, parsed)

    def _handle_comm_templates_create(self):
        from wbweb.wb_communications_handlers import handle_templates_create
        return handle_templates_create(self)

    def _handle_comm_templates_update(self):
        from wbweb.wb_communications_handlers import handle_templates_update
        return handle_templates_update(self)

    def _handle_comm_templates_delete(self):
        from wbweb.wb_communications_handlers import handle_templates_delete
        return handle_templates_delete(self)

    def _handle_comm_questions_report(self, parsed):
        from wbweb.wb_communications_handlers import handle_questions_report
        return handle_questions_report(self, parsed)

    def _handle_comm_feedbacks_report(self, parsed):
        from wbweb.wb_communications_handlers import handle_feedbacks_report
        return handle_feedbacks_report(self, parsed)

    # ============================================================
    #                     FBW 供应代理
    # ============================================================
    def _handle_fbw_acceptance_coefficients(self, parsed):
        from wbweb.wb_fbw_handlers import handle_fbw_acceptance_coefficients
        return handle_fbw_acceptance_coefficients(self, parsed)

    def _handle_fbw_acceptance_options(self):
        from wbweb.wb_fbw_handlers import handle_fbw_acceptance_options
        return handle_fbw_acceptance_options(self)

    def _handle_fbw_warehouses(self, parsed):
        from wbweb.wb_fbw_handlers import handle_fbw_warehouses
        return handle_fbw_warehouses(self, parsed)

    def _handle_fbw_supplies_list(self, parsed):
        from wbweb.wb_fbw_handlers import handle_fbw_supplies_list
        return handle_fbw_supplies_list(self, parsed)

    def _handle_fbw_supply_detail(self, parsed):
        from wbweb.wb_fbw_handlers import handle_fbw_supply_detail
        return handle_fbw_supply_detail(self, parsed)

    # ============================================================
    #                     Promotion 代理
    # ============================================================
    def _handle_promo_adv_count(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_promotion_count
        return handle_adv_promotion_count(self, parsed)

    def _handle_promo_adv_adverts(self):
        from wbweb.wb_promotion_handlers import handle_adv_promotion_adverts
        return handle_adv_promotion_adverts(self)

    def _handle_promo_adv_control(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_control
        return handle_adv_control(self, parsed)

    def _handle_promo_adv_rename(self):
        from wbweb.wb_promotion_handlers import handle_adv_rename
        return handle_adv_rename(self)

    def _handle_promo_adv_cpm_change(self):
        from wbweb.wb_promotion_handlers import handle_adv_cpm_change
        return handle_adv_cpm_change(self)

    def _handle_promo_adv_config(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_config
        return handle_adv_config(self, parsed)

    def _handle_promo_adv_create_auto(self):
        from wbweb.wb_promotion_handlers import handle_adv_create_auto
        return handle_adv_create_auto(self)

    def _handle_promo_adv_create_seacat(self):
        from wbweb.wb_promotion_handlers import handle_adv_create_seacat
        return handle_adv_create_seacat(self)

    def _handle_promo_adv_subjects(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_subjects
        return handle_adv_subjects(self, parsed)

    def _handle_promo_adv_nms_by_subject(self):
        from wbweb.wb_promotion_handlers import handle_adv_nms_by_subject
        return handle_adv_nms_by_subject(self)

    def _handle_promo_adv_auto_update_nm(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_auto_update_nm
        return handle_adv_auto_update_nm(self, parsed)

    def _handle_promo_balance(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_balance
        return handle_adv_balance(self, parsed)

    def _handle_promo_budget(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_budget
        return handle_adv_budget(self, parsed)

    def _handle_promo_budget_deposit(self):
        from wbweb.wb_promotion_handlers import handle_adv_budget_deposit
        return handle_adv_budget_deposit(self)

    def _handle_promo_payments(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_payments
        return handle_adv_payments(self, parsed)

    def _handle_promo_upd(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_upd
        return handle_adv_upd(self, parsed)

    def _handle_promo_fullstats(self):
        from wbweb.wb_promotion_handlers import handle_adv_fullstats
        return handle_adv_fullstats(self)

    def _handle_promo_auto_stat(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_auto_stat
        return handle_adv_auto_stat(self, parsed)

    def _handle_promo_auto_stat_words(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_auto_stat_words
        return handle_adv_auto_stat_words(self, parsed)

    def _handle_promo_stat_words(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_stat_words
        return handle_adv_stat_words(self, parsed)

    def _handle_promo_keywords_daily(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_keywords_daily
        return handle_adv_keywords_daily(self, parsed)

    def _handle_promo_calendar_list(self, parsed):
        from wbweb.wb_promotion_handlers import handle_promo_calendar_list
        return handle_promo_calendar_list(self, parsed)

    def _handle_promo_calendar_details(self, parsed):
        from wbweb.wb_promotion_handlers import handle_promo_calendar_details
        return handle_promo_calendar_details(self, parsed)

    def _handle_promo_calendar_nomenclatures(self, parsed):
        from wbweb.wb_promotion_handlers import handle_promo_calendar_nomenclatures
        return handle_promo_calendar_nomenclatures(self, parsed)

    def _handle_promo_calendar_upload(self):
        from wbweb.wb_promotion_handlers import handle_promo_calendar_upload
        return handle_promo_calendar_upload(self)

    def _handle_promo_prices_list(self, parsed):
        from wbweb.wb_promotion_handlers import handle_prices_list
        return handle_prices_list(self, parsed)

    def _handle_promo_prices_upload(self):
        from wbweb.wb_promotion_handlers import handle_prices_upload
        return handle_prices_upload(self)

    def _handle_promo_prices_club_upload(self):
        from wbweb.wb_promotion_handlers import handle_prices_club_upload
        return handle_prices_club_upload(self)

    def _handle_promo_prices_quarantine(self, parsed):
        from wbweb.wb_promotion_handlers import handle_prices_quarantine
        return handle_prices_quarantine(self, parsed)

    def _handle_promo_search_set_plus(self):
        from wbweb.wb_promotion_handlers import handle_adv_search_set_plus
        return handle_adv_search_set_plus(self)

    def _handle_promo_search_set_fixed(self, parsed):
        from wbweb.wb_promotion_handlers import handle_adv_search_set_fixed
        return handle_adv_search_set_fixed(self, parsed)

    def _handle_promo_search_set_excluded(self):
        from wbweb.wb_promotion_handlers import handle_adv_search_set_excluded
        return handle_adv_search_set_excluded(self)

    def _handle_promo_auto_set_excluded(self):
        from wbweb.wb_promotion_handlers import handle_adv_auto_set_excluded
        return handle_adv_auto_set_excluded(self)

    def _handle_wb_stock_mgmt_update_stocks(self):
        """POST /api/wb/stock-mgmt/update-stocks JSON { seller_sid, warehouse_id, stocks: [{sku?, chrtId?, amount}] }"""
        if not self._ensure_login():
            return
        import wb_api
        import wb_auth_db

        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = (p.get("seller_sid") or "").strip()
        stocks = p.get("stocks")
        if not isinstance(stocks, list) or not stocks:
            self._send_json({"ok": False, "error": "缺少 stocks 数组"}, 400)
            return
        try:
            warehouse_id = int(p.get("warehouse_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
            return
        if not seller_sid:
            self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
            self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
            return
        token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
        if not token:
            self._send_json({"ok": False, "error": "该店铺未配置 API Token"}, 400)
            return
        nm_id_patch: int | None = None
        raw_nm = p.get("nm_id")
        if raw_nm is not None and str(raw_nm).strip() != "":
            try:
                nm_id_patch = int(raw_nm)
            except (TypeError, ValueError):
                nm_id_patch = None
            if nm_id_patch is not None and nm_id_patch < 1:
                nm_id_patch = None
        first_amt: int | None = None
        for _it in stocks:
            if isinstance(_it, dict) and "amount" in _it:
                try:
                    first_amt = int(_it.get("amount"))
                    break
                except (TypeError, ValueError):
                    continue
        r = wb_api.put_marketplace_stocks(token, warehouse_id, stocks)
        if not r.get("success"):
            self._send_json(
                {
                    "ok": False,
                    "error": r.get("error") or "更新库存失败",
                    "http_status": r.get("http_status"),
                },
                400,
            )
            return
        resp_stock_text: str | None = None
        if nm_id_patch is not None and first_amt is not None:
            import wb_db

            shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
            if shop_id is not None:
                wname = _wb_seller_warehouse_display_name(token, warehouse_id)
                if wname:
                    prev_cell, _gerr = wb_db.get_shop_product_stock_warehouses_json(
                        uid, int(shop_id), int(nm_id_patch)
                    )
                    new_js = _wb_merge_stock_snapshot_warehouse_line(prev_cell, wname, int(first_amt))
                    upd, uerr = wb_db.apply_shop_product_stock_snapshots(
                        uid, int(shop_id), [(int(nm_id_patch), new_js)]
                    )
                    try:
                        _wbweb_log_line(
                            "[update-stocks] patched local snapshot "
                            f"nm_id={nm_id_patch} warehouse_id={warehouse_id} wname={wname!r} "
                            f"amt={first_amt} rows_updated={upd} err={uerr!s}"
                        )
                    except Exception:
                        pass
                    try:
                        o = json.loads(new_js)
                        if isinstance(o, dict):
                            t = o.get("text")
                            if t is not None and str(t).strip():
                                resp_stock_text = str(t).strip()
                    except (json.JSONDecodeError, TypeError, ValueError):
                        pass
        out_body: dict[str, Any] = {
            "ok": True,
            "message": "已提交库存更新",
            "http_status": r.get("http_status"),
        }
        if resp_stock_text:
            out_body["stock_warehouses_text"] = resp_stock_text
        self._send_json(out_body)

    def _handle_collected_products_claim(self):
        if not self._ensure_login():
            return
        import wb_auth_db
        import wb_db

        u = self._get_auth_user()
        p = self._read_json_body()
        seller_sid = (p.get("seller_sid") or "").strip()
        nm_ids = p.get("nm_ids")
        if not isinstance(nm_ids, list):
            nm_ids = []
        wid_raw = p.get("warehouse_id")
        warehouse_id = None
        if wid_raw is not None and str(wid_raw).strip() != "":
            try:
                warehouse_id = int(wid_raw)
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
                return
        wn = p.get("warehouse_name")
        warehouse_name = (str(wn).strip()[:512] if wn is not None else "") or None
        if warehouse_id is None:
            warehouse_name = None
        if not seller_sid:
            self._send_json({"ok": False, "error": "请先在顶部下拉中选择店铺"}, 400)
            return
        if not wb_auth_db.user_has_shop_sid(int(u["id"]), seller_sid):
            self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
            return
        ok, msg, n = wb_db.claim_collected_products(
            nm_ids,
            seller_sid,
            warehouse_id=warehouse_id,
            warehouse_name=warehouse_name,
            auth_user_id=int(u["id"]),
        )
        if not ok:
            self._send_json({"ok": False, "error": msg}, 400)
            return
        self._send_json({"ok": True, "message": f"已为 {n} 条关联所选店铺", "updated": n})

    def _handle_collected_products_batch_import_from_market(self):
        """POST /api/collected-products/batch-import-from-market JSON { nm_ids } — 选品市场批量认领：从总表复制到当前用户采集箱（已存在则跳过）。"""
        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        p = self._read_json_body()
        raw = p.get("nm_ids") if isinstance(p, dict) else []
        if not isinstance(raw, list):
            raw = []
        ok, msg, stats = wb_db.batch_import_master_to_user_items(raw, auth_user_id=int(u["id"]))
        if not ok:
            self._send_json({"ok": False, "error": msg, "stats": stats}, 400)
            return
        self._send_json({"ok": True, "message": msg, "stats": stats})

    def _handle_seerfar_meta(self):
        """GET /api/seerfar/meta — 免登录；用于确认当前进程已加载 Seerfar 代理路由（排查旧进程占 8765 导致 404）。"""
        self._send_json(
            {
                "ok": True,
                "seerfar_proxy": True,
                "endpoints": {
                    "meta": "GET /api/seerfar/meta",
                    "login": "POST /api/seerfar/login",
                    "wb_search": "POST /api/seerfar/wb/search",
                    "credentials_get": "GET /api/seerfar/credentials",
                    "credentials_post": "POST /api/seerfar/credentials",
                },
            }
        )

    def _handle_seerfar_wb_search(self):
        """POST /api/seerfar/wb/search — 已登录用户代理请求 Seerfar WB 热卖搜索（凭据由前端传入，不落库）。"""
        import ssl

        if not self._ensure_login():
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        bearer = str(p.get("seerfar_bearer") or "").strip()
        if not bearer:
            self._bad_request(
                "缺少 seerfar_bearer：请在浏览器登录 seerfar.cn 后，从 Network 里任意 API 请求复制 Authorization 中的 Bearer Token"
            )
            return
        if bearer.lower().startswith("bearer "):
            bearer = bearer[7:].strip()
        visitor_id = str(p.get("seerfar_visitor_id") or "").strip()
        override = p.get("search_body")
        if override is not None and not isinstance(override, dict):
            self._bad_request("search_body 须为 JSON 对象")
            return
        body = _wbweb_deep_merge_dict(_wbweb_seerfar_wb_search_body_default(), override or {})
        url = "https://www.seerfar.cn/product-report/product/wb/search"
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")
        req.add_header("Authorization", f"Bearer {bearer}")
        req.add_header("Accept", "application/json, text/javascript, */*; q=0.01")
        req.add_header("Client-Language", "zh-CN")
        req.add_header("Origin", "https://seerfar.cn")
        req.add_header("Referer", "https://seerfar.cn/")
        req.add_header(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        if visitor_id:
            req.add_header("visitorId", visitor_id)
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=90, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            self._send_json(
                {
                    "ok": False,
                    "error": f"Seerfar 返回 HTTP {e.code}",
                    "detail": err_body[:800] if err_body else "",
                },
                502,
            )
            return
        except Exception as e:
            self._send_json({"ok": False, "error": f"请求 Seerfar 失败: {e}"}, 502)
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json({"ok": False, "error": "Seerfar 响应非 JSON"}, 502)
            return
        self._send_json({"ok": True, "data": data})

    def _handle_seerfar_login(self):
        """POST /api/seerfar/login — 代理 Seerfar 密码登录，返回 token（与官网 sign-in 页 /user-center/login/v2 一致）。"""
        import ssl

        if not self._ensure_login():
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        login_name = str(p.get("login_name") or p.get("email") or "").strip()
        password = str(p.get("password") or "").strip()
        if not login_name or not password:
            self._bad_request("缺少 login_name（邮箱）或 password")
            return
        body: dict[str, Any] = {
            "loginName": login_name,
            "password": password,
            "type": 0,
            "clientType": "BROWSER",
        }
        captcha_vo = p.get("captcha_vo")
        if isinstance(captcha_vo, dict):
            body["captchaVO"] = captcha_vo
        fp = p.get("fingerprint")
        if isinstance(fp, dict):
            body["fingerprint"] = fp

        url = "https://www.seerfar.cn/user-center/login/v2"
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("Client-Language", "zh-CN")
        req.add_header("Origin", "https://seerfar.cn")
        req.add_header("Referer", "https://www.seerfar.cn/admin/sign-in.html")
        req.add_header(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            self._send_json(
                {
                    "ok": False,
                    "error": f"Seerfar 登录 HTTP {e.code}",
                    "detail": err_body[:800] if err_body else "",
                },
                502,
            )
            return
        except Exception as e:
            self._send_json({"ok": False, "error": f"请求 Seerfar 登录失败: {e}"}, 502)
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json({"ok": False, "error": "Seerfar 登录响应非 JSON"}, 502)
            return
        if not isinstance(data, dict):
            self._send_json({"ok": False, "error": "Seerfar 响应格式异常"}, 502)
            return
        code = data.get("code")
        if code != 200:
            msg = str(data.get("msg") or "登录失败")
            self._send_json(
                {
                    "ok": False,
                    "error": msg,
                    "seerfar_code": code,
                    "seerfar_msg": msg,
                    "need_captcha": code == 4042,
                },
                400,
            )
            return
        inner = data.get("data")
        if not isinstance(inner, dict):
            self._send_json({"ok": False, "error": "登录成功但缺少 data"}, 502)
            return
        token = str(inner.get("token") or "").strip()
        if not token:
            self._send_json({"ok": False, "error": "登录成功但未返回 token"}, 502)
            return
        self._send_json(
            {
                "ok": True,
                "token": token,
                "user_id": inner.get("userId"),
                "user_name": inner.get("userName"),
            }
        )

    def _handle_seerfar_credentials_get(self):
        """GET /api/seerfar/credentials — 当前登录用户已保存的 Seerfar 账号/密码/Token（明文，勿打日志）。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        try:
            import wb_auth_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        row = wb_auth_db.get_seerfar_credentials(int(u["id"]))
        if row is None:
            self._send_json({"ok": False, "error": "读取失败"}, 500)
            return
        self._send_json(
            {
                "ok": True,
                "login_name": row.get("login_name") or "",
                "password": row.get("password_plain") or "",
                "bearer_token": row.get("bearer_token") or "",
                "visitor_id": row.get("visitor_id") or "",
            }
        )

    def _handle_seerfar_credentials_post(self):
        """POST /api/seerfar/credentials — 保存 Seerfar 凭据到库（按采集台登录用户一行）。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        try:
            import wb_auth_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        login_name = str(p.get("login_name") or "").strip()
        password = p.get("password")
        if password is not None and not isinstance(password, str):
            password = str(password)
        if password is None:
            password = ""
        bearer = str(p.get("bearer_token") or "").strip()
        visitor = str(p.get("visitor_id") or "").strip()
        ok, err = wb_auth_db.upsert_seerfar_credentials(
            int(u["id"]),
            login_name,
            password,
            bearer,
            visitor,
        )
        if not ok:
            self._send_json({"ok": False, "error": err or "保存失败"}, 500)
            return
        self._send_json({"ok": True})

    def _handle_collect_nm_queue_pending_get(self):
        """GET /api/collect-nm-queue/pending — 桌面「刷新列队」拉取待合并的 nm 批次。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        tasks = wb_db.collect_nm_queue_list_pending(int(u["id"]), limit=80)
        self._send_json({"ok": True, "tasks": tasks})

    def _handle_collect_nm_queue_submit_post(self):
        """POST /api/collect-nm-queue/submit JSON { nm_ids: [...] } — 网页第三方选品加入批次。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        raw = p.get("nm_ids")
        if not isinstance(raw, list):
            self._bad_request("缺少 nm_ids 数组")
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        src = str(p.get("source") or "seerfar_web").strip()[:64] or "seerfar_web"
        tid, err = wb_db.collect_nm_queue_task_insert(int(u["id"]), raw, source=src)
        if tid is None:
            self._send_json({"ok": False, "error": err or "写入失败"}, 400)
            return
        self._send_json({"ok": True, "task_id": tid})

    def _handle_collect_nm_queue_ack_post(self):
        """POST /api/collect-nm-queue/ack JSON { task_ids: [...] } — 桌面已成功并入本地列队后回写。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        raw = p.get("task_ids")
        if not isinstance(raw, list):
            self._bad_request("缺少 task_ids 数组")
            return
        ids: list[int] = []
        for x in raw:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                continue
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        err = wb_db.collect_nm_queue_mark_pulled(int(u["id"]), ids)
        if err:
            self._send_json({"ok": False, "error": err}, 500)
            return
        self._send_json({"ok": True})

    def _handle_collected_products_publish_price(self):
        """POST /api/collected-products/publish-price JSON { nm_id, price_cny } — 列表锚定行新最终价（¥），各尺码同额平移并同步划线价。"""
        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        try:
            nmid = int(p.get("nm_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
            return
        pr = p.get("price_cny")
        try:
            cny = float(pr)
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "price_cny 须为有效人民币金额"}, 400)
            return
        ok, msg = wb_db.update_user_item_publish_price_cny(
            nmid, cny, auth_user_id=int(u["id"])
        )
        if not ok:
            self._send_json({"ok": False, "error": msg}, 400)
            return
        self._send_json({"ok": True, "message": msg})

    def _handle_collected_products_delete(self):
        """POST /api/collected-products/delete JSON { nm_ids } — 仅删除当前账号采集箱记录（不删选品市场总表）。"""
        if not self._ensure_login():
            return
        import wb_db

        u = self._get_auth_user()
        p = self._read_json_body()
        nm_ids = p.get("nm_ids")
        if not isinstance(nm_ids, list):
            nm_ids = []
        ids: list[int] = []
        for x in nm_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                continue
        ids = list(dict.fromkeys(ids))
        if not ids:
            self._bad_request("请选择要删除的商品")
            return
        allowed: set[str] = set()
        ok, msg, n, missing = wb_db.delete_collected_claimed_products(
            ids, allowed, auth_user_id=int(u["id"])
        )
        if not ok:
            self._bad_request(msg)
            return
        if n <= 0:
            err_detail = (
                "采集箱数据库中无对应记录（nm_id: "
                + ", ".join(str(x) for x in missing)
                + "）。发布失败列表会合并浏览器会话里缓存的失败提示：若该条从未成功写入库或已删除，就会出现「看得见却删不到库」的情况。"
            )
            self._send_json(
                {
                    "ok": False,
                    "error": err_detail if missing else "未删除任何记录（非当前账号数据或数据异常）",
                    "missing_nm_ids": missing,
                    "hint_session_only": bool(missing),
                },
                400,
            )
            return
        print(
            f"[wbweb][delete-collected] user_id={u.get('id')} deleted={n} nm_ids={ids} missing={missing}",
            flush=True,
        )
        out_ok: dict = {"ok": True, "deleted": n, "message": f"已删除 {n} 条采集记录"}
        if missing:
            out_ok["skipped_nm_ids"] = missing
            out_ok["message"] = (
                f"已删除 {n} 条；另有 nm 在库中不存在已跳过：{', '.join(str(x) for x in missing)}"
            )
        # 剥离认领语义：从批量列队发布任务列队中同步移除，避免“任务里还看得到但已不属于采集箱”
        try:
            _excel_tasks_remove_nm_ids_everywhere(ids)
        except Exception:
            pass
        self._send_json(out_ok)

    def _handle_collected_products_clear_draft_collection(self):
        """POST /api/collected-products/clear-draft-collection — 清空当前账号「我的采集」草稿（不删总表）。"""
        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        ok, msg, n = wb_db.clear_user_draft_collected_items(auth_user_id=int(u["id"]))
        if not ok:
            self._send_json({"ok": False, "error": msg}, 400)
            return
        print(
            f"[wbweb][clear-draft-collection] user_id={u.get('id')} deleted_rows={n}",
            flush=True,
        )
        self._send_json(
            {
                "ok": True,
                "deleted": n,
                "message": f"已清除 {n} 条草稿采集记录（未动选品市场总表）",
            }
        )

    def _handle_collected_products_batch_draft_title_affix(self):
        """POST JSON { nm_ids, prefix?, suffix? } — 我的采集草稿标题前后缀拼接。"""
        if not self._ensure_login():
            return
        import wb_db

        u = self._get_auth_user()
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw = p.get("nm_ids")
        if not isinstance(raw, list):
            raw = []
        nm_ids: list[int] = []
        for x in raw:
            try:
                nm_ids.append(int(x))
            except (TypeError, ValueError):
                continue
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._bad_request("请选择商品 nm_ids")
            return
        prefix = str(p.get("prefix") or "").strip()
        suffix = str(p.get("suffix") or "").strip()
        ok, msg, n_up = wb_db.batch_draft_title_affix(
            nm_ids,
            int(u["id"]),
            prefix=prefix,
            suffix=suffix,
        )
        if not ok:
            self._send_json({"ok": False, "error": msg}, 400)
            return
        self._send_json({"ok": True, "message": msg, "updated": n_up})

    def _is_super_admin_user(self, user: dict | None) -> bool:
        u = user if isinstance(user, dict) else {}
        name = str(u.get("username") or "").strip().lower()
        if not name:
            return False
        raw = os.environ.get("WB_SUPER_ADMIN_USERS", "admin")
        allow = {x.strip().lower() for x in str(raw or "").split(",") if x.strip()}
        return name in allow

    def _get_session_real_user(self):
        """
        不受 impersonation 影响，直接读当前会话的真实登录用户。
        用于"必须校验是否超管"的场景（此时 impersonation 里的 target 是普通用户，不能拿它判权限）。
        """
        import wb_auth_db
        self._last_auth_db_error = False
        result = wb_auth_db.get_user_by_session_safe(self._session_token_from_request())
        if result is wb_auth_db.DB_ERROR:
            self._last_auth_db_error = True
            return None
        return result if isinstance(result, dict) else None

    def _require_super_admin(self) -> dict | None:
        """校验当前会话真实用户是超管，若否写 401/403 并返回 None。"""
        real = self._get_session_real_user()
        if real is None:
            if getattr(self, "_last_auth_db_error", False):
                self._send_json({"ok": False, "error": "数据库暂时不可用，请稍后重试"}, 503)
            else:
                self._send_json({"ok": False, "error": "请先登录"}, 401)
            return None
        if not self._is_super_admin_user(real):
            self._send_json({"ok": False, "error": "仅超级管理员可执行"}, 403)
            return None
        return real

    def _handle_admin_users_list(self):
        """GET /api/admin/users：返回所有用户（仅超管可见）。"""
        real = self._require_super_admin()
        if real is None:
            return
        import wb_auth_db
        users = wb_auth_db.list_all_users()
        self._send_json({"ok": True, "users": users, "admin_uid": int(real.get("id") or 0),
                         "admin_username": str(real.get("username") or "")})

    def _handle_admin_shops_list(self):
        """GET /api/admin/shops：跨用户返回所有店铺（仅超管可见）。"""
        real = self._require_super_admin()
        if real is None:
            return
        import wb_auth_db
        shops = wb_auth_db.list_all_shops()
        self._send_json({"ok": True, "shops": shops})

    def _handle_admin_whoami(self):
        """GET /api/admin/whoami：返回当前登录用户与 impersonate 目标信息，供前端判断是否显示超管 UI。
        不要求一定是超管调用 —— 普通用户也能调，返回 admin=false。"""
        import wb_auth_db
        real = self._get_session_real_user()
        if real is None:
            if getattr(self, "_last_auth_db_error", False):
                self._send_json({"ok": False, "error": "数据库暂时不可用"}, 503)
            else:
                self._send_json({"ok": False, "error": "请先登录"}, 401)
            return
        is_admin = self._is_super_admin_user(real)
        target_uid = self._impersonate_uid_from_request()
        target_user: dict | None = None
        if is_admin and target_uid > 0 and target_uid != int(real.get("id") or 0):
            t = wb_auth_db.get_user_by_id_safe(target_uid)
            if isinstance(t, dict):
                target_user = {
                    "id": int(t.get("id") or 0),
                    "username": str(t.get("username") or ""),
                    "display_name": str(t.get("display_name") or ""),
                }
        self._send_json(
            {
                "ok": True,
                "admin": bool(is_admin),
                "session_user": {
                    "id": int(real.get("id") or 0),
                    "username": str(real.get("username") or ""),
                    "display_name": str(real.get("display_name") or ""),
                },
                "impersonating": target_user,
            }
        )

    def _handle_admin_collected_products_delete(self):
        """POST /api/admin/collected-products/delete JSON { nm_ids } 超管物理删除总表。"""
        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        if not self._is_super_admin_user(u):
            self._send_json({"ok": False, "error": "仅超级管理员可执行"}, 403)
            return
        p = self._read_json_body()
        raw = p.get("nm_ids") if isinstance(p, dict) else []
        if not isinstance(raw, list):
            raw = []
        ids: list[int] = []
        for x in raw:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                continue
        ids = list(dict.fromkeys(ids))
        ok, msg, n = wb_db.admin_delete_collected_products(ids)
        if not ok:
            self._send_json({"ok": False, "error": msg}, 400)
            return
        self._send_json({"ok": True, "deleted": n, "message": f"总表已物理删除 {n} 条"})

    def _handle_collected_products_batch_price_stock(self):
        from wbweb.collected_heavy_handlers import handle_collected_products_batch_price_stock

        return handle_collected_products_batch_price_stock(self)

    def _handle_collected_products_export_lingerie_excel(self):
        """
        POST JSON { "nm_ids": [int,...] } → 内衣类目批量表 xlsx（application/vnd...）。
        需登录；仅导出当前用户采集箱内存在的 nm_id。
        """
        if not self._ensure_login():
            return
        try:
            import wb_db
            import wb_lingerie_xlsx_export as lingerie_xlsx
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        try:
            from config import get_cny_rub_rate
        except ImportError:
            from wb.config import get_cny_rub_rate

        u = self._get_auth_user()
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw = p.get("nm_ids")
        if not isinstance(raw, list):
            raw = []
        nm_ids: list[int] = []
        for x in raw:
            try:
                nm_ids.append(int(x))
            except (TypeError, ValueError):
                continue
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._send_json({"ok": False, "error": "请选择 nm_ids"}, 400)
            return

        uid = int(u["id"])
        rows_by_id = wb_db.get_collected_products_by_nm_ids(nm_ids, auth_user_id=uid)
        missing = [n for n in nm_ids if n not in rows_by_id]
        if missing:
            self._send_json(
                {"ok": False, "error": f"以下 nm_id 不存在或无权限：{missing[:20]}"},
                400,
            )
            return

        rate = get_cny_rub_rate()
        try:
            rate_f = float(rate)
        except (TypeError, ValueError):
            rate_f = 11.5
        if rate_f <= 0:
            rate_f = 11.5

        ordered = [rows_by_id[n] for n in nm_ids]
        try:
            blob = lingerie_xlsx.build_lingerie_xlsx_bytes(ordered, rate_f)
        except RuntimeError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        except Exception as e:
            self._send_json({"ok": False, "error": f"生成 Excel 失败: {e}"}, 500)
            return

        fname = f"wb_lingerie_{len(nm_ids)}sku.xlsx"
        extra: list[tuple[str, str]] = []
        save_path = _linger_ie_export_disk_path(len(nm_ids))
        try:
            with open(save_path, "wb") as f:
                f.write(blob)
            b64 = base64.b64encode(os.path.abspath(save_path).encode("utf-8")).decode(
                "ascii"
            )
            extra.append(("X-WB-Export-Saved-Path-B64", b64))
            print(f"[wbweb] 内衣 Excel 已写入本机: {save_path}", flush=True)
            _open_local_export_file(save_path)
        except OSError as e:
            print(f"[wbweb] 内衣 Excel 本机另存失败（仍返回下载流）: {e}", flush=True)

        self._send_bytes(
            blob,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=fname,
            extra_headers=extra or None,
        )

    def _handle_collected_products_export_bulk_xlsx(self):
        """
        POST JSON {
          nm_ids: [int,...],
          # 以下字段与批量编辑弹窗 /api/collected-products/batch-price-stock 同源语义,
          # 但仅在内存里对导出行应用,不落库:
          apply_price?: bool, price_percent?, price_fixed_add?, publish_discount_pct?,
          publish_final_price_cny?, apply_brand?: bool,
          brand_mode?: "clear"|"set", brand_name?, wb_brand_id?,
        }
        → 通用 WB 批量建卡 xlsx(跨类目)。权威映射：charcs_schema_json(locale=zh) +
        build_characteristics_for_upload；DeepSeek 展示名不参与。
        """
        if not self._ensure_login():
            return
        try:
            import wb_db
            import wb_bulk_xlsx_export as bulk_xlsx
            import wb_collected_batch_price as batch_price
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        try:
            from config import get_cny_rub_rate
        except ImportError:
            from wb.config import get_cny_rub_rate

        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw = p.get("nm_ids")
        if not isinstance(raw, list):
            raw = []
        nm_ids: list[int] = []
        for x in raw:
            try:
                n = int(x)
                if n > 0:
                    nm_ids.append(n)
            except (TypeError, ValueError):
                continue
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._send_json({"ok": False, "error": "请选择 nm_ids"}, 400)
            return

        # 价格覆盖参数解析（与 batch-price-stock 口径一致,但仅作用于内存行,不入库）
        apply_price = bool(p.get("apply_price"))
        final_cny_override: float | None = None
        raw_final = p.get("publish_final_price_cny")
        if raw_final is not None and str(raw_final).strip() != "":
            try:
                v = float(raw_final)
                if v > 0:
                    final_cny_override = v
            except (TypeError, ValueError):
                pass
        price_percent: float | None = None
        if p.get("price_percent") is not None:
            try:
                price_percent = float(p.get("price_percent"))
            except (TypeError, ValueError):
                pass
        price_fixed_add: float | None = None
        if p.get("price_fixed_add") is not None:
            try:
                price_fixed_add = float(p.get("price_fixed_add"))
            except (TypeError, ValueError):
                pass
        discount_override: int | None = None
        raw_disc = p.get("publish_discount_pct")
        if raw_disc is not None and str(raw_disc).strip() != "":
            try:
                di = int(raw_disc)
                if 0 <= di <= 99:
                    discount_override = di
            except (TypeError, ValueError):
                pass
        apply_brand = bool(p.get("apply_brand"))
        brand_mode = str(p.get("brand_mode") or "").strip().lower()
        brand_name = str(p.get("brand_name") or "").strip()[:200]

        try:
            rate_f = float(get_cny_rub_rate() or 11.5)
        except (TypeError, ValueError):
            rate_f = 11.5
        if rate_f <= 0:
            rate_f = 11.5

        uid = int(u["id"])
        rows_by_id = wb_db.get_collected_products_by_nm_ids(nm_ids, auth_user_id=uid)
        ordered_rows: list[dict] = []
        for nm in nm_ids:
            row = rows_by_id.get(nm)
            if not isinstance(row, dict):
                continue
            # 深拷贝避免污染缓存
            import copy as _copy
            row = _copy.deepcopy(row)
            # 让导出器拿到 user_id 去分配 vendor_code 前缀(task_id 当日递增号)
            row["_export_user_id"] = uid

            # 应用价格覆盖
            if apply_price:
                if final_cny_override is not None:
                    new_sizes, _patched, err = batch_price.apply_publish_final_cny_to_sizes_json(
                        row.get("sizes_json"),
                        final_cny_override,
                        discount_override=discount_override,
                    )
                elif price_percent is not None or price_fixed_add is not None or discount_override is not None:
                    new_sizes, _patched, err = batch_price.apply_price_adjust_combo_to_sizes_json(
                        row.get("sizes_json"),
                        rate_f,
                        percent=price_percent,
                        fixed_add=price_fixed_add,
                        discount_override=discount_override,
                    )
                else:
                    new_sizes, err = row.get("sizes_json"), None
                if not err and new_sizes is not None:
                    row["sizes_json"] = new_sizes
                    fp = batch_price.first_price_from_sizes_json(
                        new_sizes if isinstance(new_sizes, list) else [], rate=rate_f
                    )
                    if fp:
                        if fp.get("product") is not None:
                            row["price_product"] = fp["product"]
                        if fp.get("basic") is not None:
                            row["price_basic"] = fp["basic"]

            # 应用品牌覆盖
            if apply_brand:
                if brand_mode == "clear":
                    row["brand"] = ""
                    row["brand_id"] = None
                elif brand_mode == "set" and brand_name:
                    row["brand"] = brand_name
                    wb_bid = p.get("wb_brand_id")
                    try:
                        row["brand_id"] = int(wb_bid) if wb_bid is not None else None
                    except (TypeError, ValueError):
                        row["brand_id"] = None

            ordered_rows.append(row)

        if not ordered_rows:
            self._send_json(
                {"ok": False, "error": "所选 nm_id 没有可用数据(未归集到本账号或已被删除)"},
                400,
            )
            return

        try:
            blob, fname, summary = bulk_xlsx.build_bulk_xlsx_multi_category(
                ordered_rows, cny_rub_rate=rate_f,
            )
        except RuntimeError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        except Exception as e:
            import traceback
            print(f"[wbweb] bulk xlsx 生成失败: {e}\n{traceback.format_exc()}", flush=True)
            self._send_json({"ok": False, "error": f"生成 Excel 失败: {e}"}, 500)
            return

        # 打印导出汇总,方便排查
        print("[wbweb] bulk xlsx 导出汇总:", flush=True)
        for it in summary:
            print(
                f"  类目={it.get('subject')!r}  条数={it.get('n_rows')}  "
                f"模板={it.get('template_path')!r}  警告={it.get('warning')!r}",
                flush=True,
            )

        if not blob:
            self._send_json(
                {"ok": False, "error": "未生成任何 Excel 文件(模板可能全都未匹配)", "summary": summary},
                400,
            )
            return

        # 判断是单文件还是 zip(多类目)
        is_zip = fname.lower().endswith(".zip")
        ctype = (
            "application/zip" if is_zip
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        self._send_bytes(blob, ctype, filename=fname)

    # ─────────── 采集wb（网页列队 + 服务端 worker）─────────────
    def _handle_wb_collect_enqueue_post(self):
        from wb_collect_handlers import handle_wb_collect_enqueue
        handle_wb_collect_enqueue(self)

    def _handle_wb_collect_queue_get(self):
        from wb_collect_handlers import handle_wb_collect_list
        handle_wb_collect_list(self)

    def _handle_wb_collect_start_post(self):
        from wb_collect_handlers import handle_wb_collect_start
        handle_wb_collect_start(self)

    def _handle_wb_collect_pause_post(self):
        from wb_collect_handlers import handle_wb_collect_pause
        handle_wb_collect_pause(self)

    def _handle_wb_collect_resume_post(self):
        from wb_collect_handlers import handle_wb_collect_resume
        handle_wb_collect_resume(self)

    def _handle_wb_collect_clear_post(self):
        from wb_collect_handlers import handle_wb_collect_clear
        handle_wb_collect_clear(self)

    def _handle_wb_collect_cancel_post(self):
        from wb_collect_handlers import handle_wb_collect_cancel
        handle_wb_collect_cancel(self)

    def _handle_wb_collect_log_get(self):
        from wb_collect_handlers import handle_wb_collect_log
        handle_wb_collect_log(self)

    def _handle_wb_collect_log_clear_post(self):
        from wb_collect_handlers import handle_wb_collect_log_clear
        handle_wb_collect_log_clear(self)

    def _handle_wb_collect_list_only_post(self):
        from wb_collect_handlers import handle_wb_collect_list_only
        handle_wb_collect_list_only(self)

    def _handle_wb_collect_log_append_post(self):
        from wb_collect_handlers import handle_wb_collect_log_append
        handle_wb_collect_log_append(self)

    def _handle_translate_zh_ru_post(self):
        from wb_collect_handlers import handle_translate_zh_ru
        handle_translate_zh_ru(self)

    def _handle_config_wb_cookie_post(self):
        """POST /api/config/wb-cookie JSON { cookie, source? }
        将当前登录用户的 WB www 域 Cookie 存入 wb_user_cookies。
        来源 source 默认 desktop_push（桌面同步），可填 manual。
        """
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        cookie = p.get("cookie")
        if cookie is not None and not isinstance(cookie, str):
            self._bad_request("cookie 须为字符串")
            return
        ck = (cookie or "").strip()
        if len(ck) > 64 * 1024:
            self._bad_request("cookie 过长")
            return
        src = (p.get("source") or "desktop_push")
        if not isinstance(src, str):
            src = "desktop_push"
        try:
            import wb_auth_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        ok, err = wb_auth_db.upsert_user_wb_cookie(int(u["id"]), ck, source=src)
        if not ok:
            self._send_json({"ok": False, "error": err or "写入失败"}, 500)
            return
        meta = wb_auth_db.get_user_wb_cookie_meta(int(u["id"]))
        self._send_json({"ok": True, "meta": meta})

    def _handle_config_wb_cookie_get(self):
        """GET /api/config/wb-cookie — 当前登录用户 Cookie 元信息（不返回明文）。"""
        if not self._ensure_login():
            return
        u = self._get_auth_user()
        if not u:
            self._unauthorized()
            return
        try:
            import wb_auth_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        meta = wb_auth_db.get_user_wb_cookie_meta(int(u["id"]))
        self._send_json({"ok": True, "meta": meta})

    def _handle_excel_tasks_create(self):
        """POST /api/excel-tasks/create JSON { nm_ids, title? } -> 写入批量列队发布任务队列（占位版）。"""
        if not self._ensure_login():
            return
        import wb_db
        u = self._get_auth_user()
        uid = int(u["id"])
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw = p.get("nm_ids")
        if not isinstance(raw, list):
            raw = []
        nm_ids: list[int] = []
        for x in raw:
            try:
                n = int(x)
                if n > 0:
                    nm_ids.append(n)
            except (TypeError, ValueError):
                continue
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._send_json({"ok": False, "error": "请选择 nm_ids"}, 400)
            return
        title = str(p.get("title") or "").strip()
        if not title:
            title = f"{len(nm_ids)}条商品补图"
        if len(title) > 120:
            title = title[:120]

        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            tid, terr = wb_db.excel_task_allocate_id(uid)
            if terr:
                self._send_json({"ok": False, "error": f"分配任务号失败: {terr}"}, 500)
                return
            task = {
                "task_id": tid,
                "created_at": now_s,
                "created_by": uid,
                "status": "created",
                "title": title,
                "total": int(len(nm_ids)),
                "nm_ids": nm_ids,
            }
            ok, err = wb_db.excel_task_upsert(task)
            if not ok:
                self._send_json({"ok": False, "error": f"写入任务失败: {err}"}, 500)
                return
            try:
                wb_db.user_items_set_collect_stage(
                    uid, nm_ids, wb_db.COLLECT_STAGE_QUEUE
                )
            except Exception as e:
                print(
                    f"[wbweb] excel create: user_items_set_collect_stage: {e}",
                    flush=True,
                )
            _excel_tasks_nm_id_set_cache_clear()
        except Exception as e:
            self._send_json({"ok": False, "error": f"写入任务失败: {e}"}, 500)
            return
        self._send_json({"ok": True, "task_id": tid, "message": "已加入批量列队发布"})

    def _handle_excel_tasks_publish(self):
        from wbweb.excel_task_handlers import handle_excel_tasks_publish

        return handle_excel_tasks_publish(self)

    def _handle_excel_tasks_publish_prep(self):
        from wbweb.excel_task_handlers import handle_excel_tasks_publish_prep

        return handle_excel_tasks_publish_prep(self)

    def _handle_excel_tasks_publish_assemble(self):
        from wbweb.excel_task_handlers import handle_excel_tasks_publish_assemble

        return handle_excel_tasks_publish_assemble(self)

    def _handle_excel_tasks_publish_finish(self):
        from wbweb.excel_task_handlers import handle_excel_tasks_publish_finish

        return handle_excel_tasks_publish_finish(self)

    def _handle_excel_tasks_delete(self):
        """POST /api/excel-tasks/delete JSON { task_id } -> 删除批量列队发布任务（占位版）。"""
        if not self._ensure_login():
            return
        import wb_db
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        tid = str(p.get("task_id") or "").strip()
        if not tid:
            self._send_json({"ok": False, "error": "缺少 task_id"}, 400)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        ok, err, aff = wb_db.excel_task_delete(uid, tid)
        if not ok:
            self._send_json({"ok": False, "error": err or "删除失败"}, 500)
            return
        if aff <= 0:
            self._send_json({"ok": False, "error": "任务不存在或无权删除"}, 404)
            return
        _excel_tasks_nm_id_set_cache_clear()
        try:
            import wb_db

            wb_db.excel_task_remark_delete_for_user(uid, tid)
        except Exception:
            pass
        self._send_json(
            {"ok": True, "message": f"已删除任务 {tid}", "removed": 1}
        )

    def _handle_excel_tasks_remark(self):
        """POST /api/excel-tasks/remark JSON { task_id, manual_remark } -> 手动备注写入 MySQL。"""
        if not self._ensure_login():
            return
        import wb_db

        u = self._get_auth_user()
        uid = int(u["id"])
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        tid = str(p.get("task_id") or "").strip()
        if not tid:
            self._send_json({"ok": False, "error": "缺少 task_id"}, 400)
            return
        tasks = _excel_tasks_read_all_for_user(uid)
        hit: dict | None = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == tid:
                hit = t
                break
        if not hit:
            self._send_json({"ok": False, "error": "任务不存在"}, 404)
            return
        if int(hit.get("created_by") or 0) != uid:
            self._send_json({"ok": False, "error": "无权操作该任务"}, 403)
            return
        remark_raw = p.get("manual_remark")
        remark_s = "" if remark_raw is None else str(remark_raw)
        ok, err = wb_db.excel_task_remark_upsert(uid, tid, remark_s)
        if not ok:
            self._send_json({"ok": False, "error": err or "保存失败"}, 500)
            return
        self._send_json({"ok": True, "message": "备注已保存"})

    def _handle_excel_tasks_list(self, parsed: urllib.parse.ParseResult):
        """GET /api/excel-tasks/list -> 批量列队发布任务队列（轻量列表）。"""
        if not self._ensure_login():
            return
        import wb_auth_db
        import wb_db

        u = self._get_auth_user()
        uid = int(u["id"])
        qs = urllib.parse.parse_qs(parsed.query or "")
        list_sel_sid = (qs.get("seller_sid") or [""])[0].strip()
        if list_sel_sid and not wb_auth_db.user_has_shop_sid(uid, list_sel_sid):
            list_sel_sid = ""
        slice_out = _excel_tasks_read_all_for_user(uid)[:500]
        # 自愈：若历史版本/异常导致任务已完成但 status 仍为 publishing，则按汇总字段回填状态，
        # 避免前端长期显示「发布中」。
        # 关键：每条 healing 都要新建/归还 1 次 DB 连接 + 1 次 INSERT；任务多 + 远端 RDS 时
        # 在请求线程内串行做完会让 /api/excel-tasks/list 长时间无响应（用户看到「一直加载」）。
        # 因此：a) 仅在内存里就地修正 status（让本次返回的列表立即正确）；
        #       b) 把真正的 DB 回写丢到后台 daemon 线程异步执行，请求立刻返回。
        heal_pending: list[dict] = []
        for t in slice_out:
            if not isinstance(t, dict):
                continue
            st = str(t.get("status") or "").strip().lower()
            if st != "publishing":
                continue
            finished_at = str(t.get("finished_at") or "").strip()
            if not finished_at:
                continue
            try:
                tot = int(t.get("total") or 0)
            except (TypeError, ValueError):
                tot = 0
            try:
                succ = int(t.get("success_count") or 0)
            except (TypeError, ValueError):
                succ = 0
            if tot <= 0:
                continue
            if succ <= 0:
                new_st = "failed"
            elif succ >= tot:
                new_st = "success"
            else:
                new_st = "partial_success"
            if new_st == st:
                continue
            t["status"] = new_st  # 内存里立刻改，本次响应就用新状态
            heal_pending.append(dict(t))  # 拷贝一份给后台写库
        if heal_pending:
            def _bg_heal(tasks_to_persist):
                for tt in tasks_to_persist:
                    try:
                        wb_db.excel_task_upsert(tt)
                    except Exception as _e:
                        try:
                            _wbweb_log_line(f"[excel-tasks/list] bg heal upsert failed: {_e}")
                        except Exception:
                            pass
            try:
                threading.Thread(
                    target=_bg_heal, args=(heal_pending,),
                    name="wbweb-excel-tasks-heal", daemon=True,
                ).start()
            except Exception as _e_th:
                try:
                    _wbweb_log_line(f"[excel-tasks/list] bg heal thread spawn failed: {_e_th}")
                except Exception:
                    pass
        tids = [str(t.get("task_id") or "").strip() for t in slice_out if str(t.get("task_id") or "").strip()]
        rm_map, rerr = wb_db.excel_task_remarks_map_for_user(uid, tids)
        if rerr:
            try:
                _wbweb_log_line(f"[excel-tasks/list] remarks: {rerr}")
            except Exception:
                pass
        merged: list[dict] = []
        for t in slice_out:
            tid = str(t.get("task_id") or "").strip()
            nm_ids_raw = t.get("nm_ids")
            nm_count = len(nm_ids_raw) if isinstance(nm_ids_raw, list) else 0
            try:
                tot0 = int(t.get("total") or 0)
            except (TypeError, ValueError):
                tot0 = 0
            if tot0 > 0:
                nm_count = max(nm_count, tot0)
            # 列表仅返回必要字段，避免把 nm_ids / publish_history / publish_snapshot 等大字段一起下发导致前端卡顿。
            row: dict[str, Any] = {
                "task_id": tid,
                "nm_count": int(nm_count),
                "status": t.get("status"),
                "title": t.get("title"),
                "created_at": t.get("created_at"),
                "uploaded_at": t.get("uploaded_at"),
                "publishing_at": t.get("publishing_at"),
                "finished_at": t.get("finished_at"),
                "total": t.get("total"),
                "success_count": t.get("success_count"),
                "fail_count": t.get("fail_count"),
                "inventory_fail_count": t.get("inventory_fail_count") or 0,
                "last_message": t.get("last_message"),
                "published_seller_sid": t.get("published_seller_sid"),
                "manual_remark": rm_map.get(tid, "") if not rerr else "",
            }
            # 兼容旧任务：success 但库存未写入时，以 inventory_fail_count 为准回显部分成功（不扫描快照）。
            try:
                inv_i = int(row.get("inventory_fail_count") or 0)
            except (TypeError, ValueError):
                inv_i = 0
            row["inventory_fail_count"] = int(max(0, inv_i))
            st_list = str(row.get("status") or "").strip().lower()
            if st_list == "success" and inv_i > 0:
                row["status"] = "partial_success"
            if list_sel_sid:
                _excel_task_list_row_overlay_shop_view(row, list_sel_sid)
            merged.append(row)
        self._send_json({"ok": True, "tasks": merged})

    def _handle_excel_tasks_items(self):
        """POST /api/excel-tasks/items JSON { task_id } -> 返回该任务对应的采集商品列表（用于展开显示）。"""
        if not self._ensure_login():
            return
        import wb_db

        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        tid = str(p.get("task_id") or "").strip()
        if not tid:
            self._send_json({"ok": False, "error": "缺少 task_id"}, 400)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        hit, _t_lookup_err = wb_db.excel_task_get_for_user(tid, uid)
        if not hit:
            self._send_json({"ok": False, "error": "任务不存在"}, 404)
            return
        nm_ids_raw = hit.get("nm_ids") if isinstance(hit, dict) else None
        nm_ids: list[int] = []
        if isinstance(nm_ids_raw, list):
            for x in nm_ids_raw:
                try:
                    n = int(x)
                    if n > 0:
                        nm_ids.append(n)
                except (TypeError, ValueError):
                    continue
        nm_ids = list(dict.fromkeys(nm_ids))[:500]
        if not nm_ids:
            self._send_json({"ok": True, "items": []})
            return
        st = str(hit.get("status") or "").strip().lower()
        # 发布成功 / 部分成功 / 已标记上传：展开优先读本地店铺商品列表（wb_shop_products）。
        # 若本地缺少，可由前端单次触发异步补齐（/api/excel-tasks/items/sync-missing），补齐后再次调用本接口读库即可。
        if st in ("success", "partial_success", "uploaded"):
            import wb_auth_db

            sid_body = str(p.get("seller_sid") or "").strip()
            sid_task = str(hit.get("published_seller_sid") or "").strip()
            seller_sid = sid_body or sid_task
            if not seller_sid:
                self._send_json({"ok": False, "error": "缺少 seller_sid（请在左侧栏选择店铺后重试展开）"}, 400)
                return
            if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
                self._send_json({"ok": False, "error": "无权使用该店铺"}, 403)
                return
            shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
            if shop_id is None:
                self._send_json({"ok": False, "error": "无法定位店铺记录，请先重新绑定店铺"}, 400)
                return

            # 发布成功/已上传：展示与「商品管理」同源（wb_shop_products），不拉采集箱 JOIN 总表整行。
            # 本店 nm 以当前店铺分桶快照为准；仅快照缺行时读工作表单列 publish_seller_nm_id（轻量）。
            snap = _excel_task_publish_snapshot_for_seller_sid(hit, seller_sid)
            if snap is not None and not isinstance(snap, list):
                snap = None
            finished_at = str(hit.get("finished_at") or hit.get("uploaded_at") or "").strip() or None

            by_nm: dict[int, dict[str, Any]] = {}
            if isinstance(snap, list):
                for row in snap:
                    if not isinstance(row, dict):
                        continue
                    try:
                        nmid = int(row.get("nm_id") or 0)
                    except (TypeError, ValueError):
                        continue
                    if nmid > 0:
                        by_nm[nmid] = row
            def _snap_ent_has_seller_nm(ent: Any) -> bool:
                if not isinstance(ent, dict):
                    return False
                snm = ent.get("seller_nm_id")
                try:
                    v = int(snm) if snm is not None and str(snm).strip() != "" else 0
                except (TypeError, ValueError):
                    v = 0
                return v > 0

            need_nm = [n for n in nm_ids if n > 0 and n not in by_nm]
            need_snm_fix = [
                n for n in nm_ids if n > 0 and n in by_nm and not _snap_ent_has_seller_nm(by_nm[n])
            ]
            light_nm_ids = list(dict.fromkeys(need_nm + need_snm_fix))
            pn_only: dict[int, int] = {}
            if light_nm_ids:
                pn_only = wb_db.get_user_item_publish_seller_nm_ids_only(uid, light_nm_ids)
            for nmid in need_nm:
                ps_i = int(pn_only.get(int(nmid)) or 0)
                by_nm[nmid] = {
                    "nm_id": nmid,
                    "seller_nm_id": ps_i if ps_i > 0 else None,
                    "vendor_code": "",
                    "row_ok": ps_i > 0,
                    "row_error": "" if ps_i > 0 else "无 publish_seller_nm_id",
                }
            for nmid in need_snm_fix:
                ps_i = int(pn_only.get(int(nmid)) or 0)
                if ps_i <= 0:
                    continue
                ent = by_nm.get(nmid)
                if not isinstance(ent, dict):
                    continue
                ent["seller_nm_id"] = ps_i
                ent["row_ok"] = True
                ent["row_error"] = ""

            def _seller_nm_id_of(local_nm_id: int) -> int | None:
                ent = by_nm.get(int(local_nm_id)) or {}
                snm = ent.get("seller_nm_id")
                try:
                    snm_i = int(snm) if snm is not None and str(snm).strip() != "" else None
                except (TypeError, ValueError):
                    snm_i = None
                if snm_i is not None and snm_i <= 0:
                    snm_i = None
                return snm_i

            seller_nm_ids: list[int] = []
            for nmid in nm_ids:
                snm_i = _seller_nm_id_of(nmid)
                if snm_i:
                    seller_nm_ids.append(int(snm_i))
            seller_nm_ids = list(dict.fromkeys(seller_nm_ids))

            cards_by_seller_nm, price_by_seller, shop_batch_err = wb_db.shop_product_cards_and_price_fields_batch(
                uid, int(shop_id), seller_nm_ids
            )
            if shop_batch_err:
                self._send_json(
                    {"ok": False, "error": f"读取本地店铺商品列表失败: {shop_batch_err}"},
                    400,
                )
                return

            items: list[dict[str, Any]] = []
            missing: list[int] = []
            for nmid in nm_ids:
                snm_i = _seller_nm_id_of(nmid)
                ent = by_nm.get(int(nmid)) or {}
                row_err = str(ent.get("row_error") or "").strip()
                card = cards_by_seller_nm.get(int(snm_i)) if snm_i else None
                if snm_i and not isinstance(card, dict):
                    missing.append(int(snm_i))
                it = _wb_seller_card_to_excel_expand_item(
                    local_nm_id=int(nmid),
                    seller_nm_id=int(snm_i) if snm_i else None,
                    seller_sid=str(seller_sid),
                    card=(card if isinstance(card, dict) else None),
                    fetch_err=(row_err or ("本地未同步到店铺商品列表" if snm_i else "无卖家 nmID")),
                    finished_at=finished_at,
                )
                if snm_i:
                    pb = price_by_seller.get(int(snm_i))
                    if isinstance(pb, dict) and pb:
                        it.update(pb)
                items.append(it)

            _merge_excel_publish_snapshot_into_items(items, snap)

            plan_map = wb_db.get_user_item_plan_stock_by_nm_ids(uid, nm_ids)
            for it in items:
                try:
                    ln = int(it.get("nm_id") or 0)
                except (TypeError, ValueError):
                    continue
                if ln < 1:
                    continue
                pl = plan_map.get(ln)
                if not isinstance(pl, dict):
                    continue
                wid_p = pl.get("claimed_warehouse_id")
                wname_p = pl.get("claimed_warehouse_name")
                amt_p = pl.get("pending_stock_amount")
                try:
                    wi = int(wid_p) if wid_p is not None and str(wid_p).strip() != "" else 0
                except (TypeError, ValueError):
                    wi = 0
                try:
                    ai = (
                        int(amt_p)
                        if amt_p is not None and str(amt_p).strip() != ""
                        else None
                    )
                except (TypeError, ValueError):
                    ai = None
                wn = (str(wname_p).strip() if wname_p is not None else "") or ""
                if wi > 0:
                    it["claimed_warehouse_id"] = wi
                if wn:
                    it["claimed_warehouse_name"] = wn
                if ai is not None and ai >= 0:
                    it["pending_stock_amount"] = ai
                stxt = str(it.get("stock_warehouses_text") or "").strip()
                # 计划仓+数量仅作本地重试默认值；快照已标明库存未写入 WB 时不得拼成「某仓已有数量」式文案
                if not stxt and wn and ai is not None and ai >= 0:
                    if it.get("excel_publish_stock_ok") is not False:
                        it["stock_warehouses_text"] = f"{wn} {int(ai)}"

            list_cny_rub = _wb_resolve_cny_rub_rate_for_list_api()
            self._send_json(
                {
                    "ok": True,
                    "items": items,
                    "missing_seller_nm_ids": list(dict.fromkeys(missing))[:500],
                    "cny_rub_rate": float(list_cny_rub),
                }
            )
            return

        rows_by_id = wb_db.get_collected_products_by_nm_ids(nm_ids, auth_user_id=uid)
        raw_rows: list[dict] = []
        for nmid in nm_ids:
            row = rows_by_id.get(nmid)
            if isinstance(row, dict):
                raw_rows.append(row)
        # 复用“已编辑”列表同一套字段拼装逻辑，确保 thumb/采集价/最终价/发布记录等一致
        try:
            items = wb_db._collected_page_rows_to_items(raw_rows, "edited", viewer_user_id=uid)
        except Exception as e:
            self._send_json({"ok": False, "error": f"生成列表项失败: {e}"}, 500)
            return
        sid_body2 = str(p.get("seller_sid") or "").strip()
        sid_task2 = str(hit.get("published_seller_sid") or "").strip()
        snap2 = _excel_task_publish_snapshot_for_seller_sid(hit, sid_body2 or sid_task2)
        _merge_excel_publish_snapshot_into_items(items, snap2)
        self._send_json({"ok": True, "items": items})

    def _handle_excel_tasks_items_stream(self, parsed: urllib.parse.ParseResult):
        """
        GET /api/excel-tasks/items/stream?task_id=...&seller_sid=...&session_token=...
        SSE：边拉取/读本地店铺商品卡片边推送展开行；同时将拉取到的 WB cards/list 卡片 upsert 到本地店铺商品列表。
        """
        # EventSource 无法自定义请求头，本项目允许从 query 透传 session_token（见 _session_token_from_request）
        if not self._ensure_login():
            return
        import wb_api
        import wb_auth_db
        import wb_db

        qs = urllib.parse.parse_qs(parsed.query or "")
        tid = (qs.get("task_id") or [""])[0].strip()
        if not tid:
            self._bad_request("缺少 task_id")
            return
        sid_body = (qs.get("seller_sid") or [""])[0].strip()

        u = self._get_auth_user()
        uid = int(u["id"])
        tasks = _excel_tasks_read_all_for_user(uid)
        hit = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == tid:
                hit = t
                break
        if not hit:
            self._json_err(404, "任务不存在")
            return

        st = str(hit.get("status") or "").strip().lower()
        if st not in ("success", "partial_success", "uploaded"):
            # 非成功/非部分成功任务：仍可快速推一次性本地采集行（避免前端要分支）
            nm_ids_raw = hit.get("nm_ids") if isinstance(hit, dict) else None
            nm_ids_local: list[int] = []
            if isinstance(nm_ids_raw, list):
                for x in nm_ids_raw:
                    try:
                        n = int(x)
                        if n > 0:
                            nm_ids_local.append(n)
                    except (TypeError, ValueError):
                        continue
            nm_ids_local = list(dict.fromkeys(nm_ids_local))[:500]
            rows_by_id = wb_db.get_collected_products_by_nm_ids(nm_ids_local, auth_user_id=uid)
            raw_rows: list[dict] = []
            for nmid in nm_ids_local:
                row = rows_by_id.get(nmid)
                if isinstance(row, dict):
                    raw_rows.append(row)
            try:
                items = wb_db._collected_page_rows_to_items(raw_rows, "edited", viewer_user_id=uid)
            except Exception as e:
                self._server_error(f"生成列表项失败: {e}")
                return

            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                payload = json.dumps({"ok": True, "task_id": tid, "total": len(items)}, ensure_ascii=False)
                self.wfile.write(("event: meta\ndata: " + payload + "\n\n").encode("utf-8"))
                for it in items:
                    self.wfile.write(
                        ("event: item\ndata: " + json.dumps({"item": it}, ensure_ascii=False) + "\n\n").encode("utf-8")
                    )
                    self.wfile.flush()
                self.wfile.write(("event: done\ndata: " + json.dumps({"ok": True}, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                pass
            return

        # 成功/已上传：SSE 边拉 WB 卡片边写入本地店铺商品列表
        nm_ids_raw = hit.get("nm_ids") if isinstance(hit, dict) else None
        nm_ids: list[int] = []
        if isinstance(nm_ids_raw, list):
            for x in nm_ids_raw:
                try:
                    n = int(x)
                    if n > 0:
                        nm_ids.append(n)
                except (TypeError, ValueError):
                    continue
        nm_ids = list(dict.fromkeys(nm_ids))[:500]
        if not nm_ids:
            self._json_ok(ok=True, items=[])
            return

        u = self._get_auth_user()
        uid = int(u["id"])
        sid_task = str(hit.get("published_seller_sid") or "").strip()
        seller_sid = sid_body or sid_task
        if not seller_sid:
            self._bad_request("缺少 seller_sid（请在左侧栏选择店铺后重试展开）")
            return
        if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
            self._forbidden("无权使用该店铺")
            return
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is None:
            self._bad_request("无法定位店铺记录，请先重新绑定店铺")
            return
        token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
        if not token:
            self._bad_request("该店铺未配置 API Token，无法拉取店铺商品数据")
            return

        snap = _excel_task_publish_snapshot_for_seller_sid(hit, seller_sid)
        if snap is not None and not isinstance(snap, list):
            snap = None
        finished_at = str(hit.get("finished_at") or hit.get("uploaded_at") or "").strip() or None

        # 建立 local_nm_id -> seller_nm_id 映射
        by_nm: dict[int, dict[str, Any]] = {}
        if isinstance(snap, list):
            for row in snap:
                if not isinstance(row, dict):
                    continue
                try:
                    nmid = int(row.get("nm_id") or 0)
                except (TypeError, ValueError):
                    continue
                if nmid > 0:
                    by_nm[nmid] = row
        # 旧任务无 snapshot：从采集表读取 publish_seller_nm_id
        need_nm = [n for n in nm_ids if n > 0 and n not in by_nm]
        if need_nm:
            rows_m = wb_db.get_collected_products_by_nm_ids(need_nm, auth_user_id=uid)
            for nmid in need_nm:
                r = rows_m.get(nmid)
                ps = r.get("publish_seller_nm_id") if isinstance(r, dict) else None
                try:
                    ps_i = int(ps) if ps is not None and str(ps).strip() != "" else 0
                except (TypeError, ValueError):
                    ps_i = 0
                by_nm[nmid] = {"nm_id": nmid, "seller_nm_id": ps_i if ps_i > 0 else None, "row_error": "" if ps_i > 0 else "无 publish_seller_nm_id"}

        def _seller_nm_id_of(local_nm_id: int) -> int | None:
            ent = by_nm.get(int(local_nm_id)) or {}
            snm = ent.get("seller_nm_id")
            try:
                snm_i = int(snm) if snm is not None and str(snm).strip() != "" else None
            except (TypeError, ValueError):
                snm_i = None
            if snm_i is not None and snm_i <= 0:
                snm_i = None
            return snm_i

        # 优先从本地店铺商品列表读取卡片（减少 WB 调用）
        seller_nm_ids: list[int] = []
        local_to_seller: dict[int, int] = {}
        for nmid in nm_ids:
            snm_i = _seller_nm_id_of(nmid)
            if snm_i:
                local_to_seller[nmid] = int(snm_i)
                seller_nm_ids.append(int(snm_i))
        seller_nm_ids = list(dict.fromkeys(seller_nm_ids))
        local_cards_by_seller_nm, local_err = wb_db.shop_product_cards_snapshot_batch(uid, int(shop_id), seller_nm_ids)
        if local_err:
            self._bad_request(f"读取本地店铺商品列表失败: {local_err}")
            return

        max_pages = 5
        try:
            max_pages = int((os.environ.get("WB_EXCEL_EXPAND_FIND_CARD_MAX_PAGES") or "5").strip() or "5")
        except ValueError:
            max_pages = 5
        max_pages = max(1, min(max_pages, 30))
        try:
            inter_gap = float((os.environ.get("WB_EXCEL_EXPAND_INTER_REQUEST_SLEEP_SEC") or "0.25").strip() or "0.25")
        except ValueError:
            inter_gap = 0.25
        inter_gap = max(0.0, min(inter_gap, 5.0))

        def _is_rate_limited_err(err_s: str) -> bool:
            t = (err_s or "").lower()
            return "429" in (err_s or "") or "too many" in t or "limiter" in t or "461" in (err_s or "")

        def _fetch_one(snm_i: int) -> tuple[dict | None, str]:
            max_429 = 6
            last_err = ""
            for att in range(max_429):
                card, err = wb_api._find_seller_card_by_nm(token, int(snm_i), max_pages=max_pages)
                if isinstance(card, dict):
                    return card, ""
                last_err = str(err or "")
                if _is_rate_limited_err(last_err) and att + 1 < max_429:
                    time.sleep(min(8.0, 0.8 * (2**att)))
                continue
                break
            return None, last_err or "拉取店铺卡片失败"

        def _sse_write(event: str, data_obj: Any) -> bool:
            try:
                payload = json.dumps(data_obj, ensure_ascii=False)
                self.wfile.write((f"event: {event}\ndata: {payload}\n\n").encode("utf-8"))
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                return False

        # SSE headers
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        if not _sse_write("meta", {"ok": True, "task_id": tid, "total": len(nm_ids)}):
            return

        sent = 0
        ok_n = 0
        fail_n = 0
        for idx, local_nm in enumerate(nm_ids):
            snm_i = _seller_nm_id_of(local_nm)
            ent = by_nm.get(int(local_nm)) or {}
            row_err = str(ent.get("row_error") or "").strip()
            if not snm_i:
                it = _wb_seller_card_to_excel_expand_item(
                    local_nm_id=int(local_nm),
                    seller_nm_id=None,
                    seller_sid=str(seller_sid),
                    card=None,
                    fetch_err=row_err or "无卖家 nmID",
                    finished_at=finished_at,
                )
                if not _sse_write("item", {"index": idx, "item": it}):
                    return
                sent += 1
                fail_n += 1
                continue

            card = local_cards_by_seller_nm.get(int(snm_i))
            fetch_err = ""
            if not isinstance(card, dict):
                card, fetch_err = _fetch_one(int(snm_i))
                if isinstance(card, dict):
                    # 写入本地店铺商品列表，供下次直接读取
                    uok, ufail, uerr = wb_db.upsert_shop_products_from_cards(
                        uid, int(shop_id), str(seller_sid), [card], sync_run_id=None
                    )
                    if uerr:
                        _sse_write(
                            "err",
                            {
                                "ok": False,
                                "error": f"写入店铺商品列表失败: {uerr}",
                                "nm_id": int(local_nm),
                                "seller_nm_id": int(snm_i),
                                "upsert_ok": int(uok),
                                "upsert_fail": int(ufail),
                            },
                        )
                        return
                    # 写回内存，后续相同 seller_nm_id 不再打 WB
                    local_cards_by_seller_nm[int(snm_i)] = card

            it = _wb_seller_card_to_excel_expand_item(
                local_nm_id=int(local_nm),
                seller_nm_id=int(snm_i),
                seller_sid=str(seller_sid),
                card=(card if isinstance(card, dict) else None),
                fetch_err=(fetch_err or row_err),
                finished_at=finished_at,
            )
            if isinstance(card, dict):
                ok_n += 1
            else:
                fail_n += 1
            if not _sse_write("item", {"index": idx, "item": it}):
                return
            sent += 1
            if idx + 1 < len(nm_ids) and inter_gap > 0:
                time.sleep(inter_gap)

        _sse_write("done", {"ok": True, "sent": sent, "ok_count": ok_n, "fail_count": fail_n})

    def _handle_excel_tasks_items_sync_missing(self):
        """
        POST /api/excel-tasks/items/sync-missing JSON { task_id, seller_sid? }
        用于“成功/已上传任务展开”：若本地 wb_shop_products 缺少部分 seller_nm_id 卡片，
        则后台逐个补拉并写库，完成后前端再次调用 /api/excel-tasks/items 读库即可。
        """
        if not self._ensure_login():
            return
        import wb_api
        import wb_auth_db
        import wb_db

        p = self._read_json_body()
        if not isinstance(p, dict):
            self._bad_request("请求体须为 JSON 对象")
            return
        tid = str(p.get("task_id") or "").strip()
        if not tid:
            self._bad_request("缺少 task_id")
            return
        sid_body = str(p.get("seller_sid") or "").strip()

        u = self._get_auth_user()
        uid = int(u["id"])
        tasks = _excel_tasks_read_all_for_user(uid)
        hit = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == tid:
                hit = t
                break
        if not hit:
            self._json_err(404, "任务不存在")
            return

        st = str(hit.get("status") or "").strip().lower()
        if st not in ("success", "partial_success", "uploaded"):
            self._bad_request("仅 success/partial_success/uploaded 任务支持补齐同步")
            return

        u = self._get_auth_user()
        uid = int(u["id"])

        sid_task = str(hit.get("published_seller_sid") or "").strip()
        seller_sid = sid_body or sid_task
        if not seller_sid:
            self._bad_request("缺少 seller_sid（请在左侧栏选择店铺后重试）")
            return
        if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
            self._forbidden("无权使用该店铺")
            return
        shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
        if shop_id is None:
            self._bad_request("无法定位店铺记录，请先重新绑定店铺")
            return
        token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
        if not token:
            self._bad_request("该店铺未配置 API Token")
            return

        nm_ids_raw = hit.get("nm_ids") if isinstance(hit, dict) else None
        nm_ids: list[int] = []
        if isinstance(nm_ids_raw, list):
            for x in nm_ids_raw:
                try:
                    n = int(x)
                    if n > 0:
                        nm_ids.append(n)
                except (TypeError, ValueError):
                    continue
        nm_ids = list(dict.fromkeys(nm_ids))[:500]
        if not nm_ids:
            self._json_ok(**{"async": False, "message": "任务无商品", "run_id": None, "missing": []})
            return

        snap = _excel_task_publish_snapshot_for_seller_sid(hit, seller_sid)
        if snap is not None and not isinstance(snap, list):
            snap = None

        by_nm: dict[int, dict[str, Any]] = {}
        if isinstance(snap, list):
            for row in snap:
                if not isinstance(row, dict):
                    continue
                try:
                    nmid = int(row.get("nm_id") or 0)
                except (TypeError, ValueError):
                    continue
                if nmid > 0:
                    by_nm[nmid] = row

        # 旧任务无 snapshot：从采集表读取 publish_seller_nm_id
        need_nm = [n for n in nm_ids if n > 0 and n not in by_nm]
        if need_nm:
            rows_m = wb_db.get_collected_products_by_nm_ids(need_nm, auth_user_id=uid)
            for nmid in need_nm:
                r = rows_m.get(nmid)
                ps = r.get("publish_seller_nm_id") if isinstance(r, dict) else None
                try:
                    ps_i = int(ps) if ps is not None and str(ps).strip() != "" else 0
                except (TypeError, ValueError):
                    ps_i = 0
                by_nm[nmid] = {"nm_id": nmid, "seller_nm_id": ps_i if ps_i > 0 else None}

        seller_nm_ids: list[int] = []
        for nmid in nm_ids:
            ent = by_nm.get(int(nmid)) or {}
            snm = ent.get("seller_nm_id")
            try:
                snm_i = int(snm) if snm is not None and str(snm).strip() != "" else None
            except (TypeError, ValueError):
                snm_i = None
            if snm_i is not None and snm_i > 0:
                seller_nm_ids.append(int(snm_i))
        seller_nm_ids = list(dict.fromkeys(seller_nm_ids))

        cards_by_seller_nm, local_err = wb_db.shop_product_cards_snapshot_batch(uid, int(shop_id), seller_nm_ids)
        if local_err:
            self._bad_request(f"读取本地店铺商品列表失败: {local_err}")
            return
        missing: list[int] = [n for n in seller_nm_ids if not isinstance(cards_by_seller_nm.get(int(n)), dict)]
        missing = list(dict.fromkeys(missing))[:500]
        if not missing:
            self._json_ok(**{"async": False, "message": "本地已齐，无需补齐", "run_id": None, "missing": []})
            return

        existing = _sync_peek_active_run_id(uid, seller_sid)
        if existing is not None:
            self._json_ok(
                **{
                    "async": True,
                    "run_id": int(existing),
                    "already_running": True,
                    "message": "该店铺已有同步正在进行，请查看进度",
                    "missing": missing[:200],
                    "missing_count": len(missing),
                }
            )
            return

        run_id, run_err = wb_db.create_shop_product_sync_run(uid, int(shop_id), seller_sid, None)
        if run_id is None:
            self._server_error("创建同步批次失败: " + (run_err or "未知错误"))
            return
        rid = int(run_id)
        _sync_progress_init(rid, uid, int(shop_id), seller_sid)
        _sync_progress_upsert(rid, note=f"补齐同步：缺少 {len(missing)} 条，正在逐个拉取并写入本地…")
        _sync_register_shop_run(uid, seller_sid, rid)

        def _is_rate_limited_err(err_s: str) -> bool:
            t = (err_s or "").lower()
            return "429" in (err_s or "") or "too many" in t or "limiter" in t or "461" in (err_s or "")

        def _worker():
            t0 = time.time()
            total = len(missing)
            fetched = 0
            upserted = 0
            failed = 0
            status = "done"
            note = ""
            try:
                max_pages = 5
                try:
                    max_pages = int((os.environ.get("WB_EXCEL_EXPAND_FIND_CARD_MAX_PAGES") or "5").strip() or "5")
                except ValueError:
                    max_pages = 5
                max_pages = max(1, min(max_pages, 30))

                try:
                    inter_gap = float((os.environ.get("WB_EXCEL_EXPAND_INTER_REQUEST_SLEEP_SEC") or "0.25").strip() or "0.25")
                except ValueError:
                    inter_gap = 0.25
                inter_gap = max(0.0, min(inter_gap, 5.0))

                for i, snm_id in enumerate(missing):
                    _sync_progress_upsert(
                        rid,
                        page=i + 1,
                        total_fetched=fetched,
                        total_upsert=upserted,
                        total_failed=failed,
                        note=f"补齐同步 {i+1}/{total}：拉取 nmID={snm_id}…",
                        elapsed_sec=round(time.time() - t0, 1),
                    )
                    # 429 退避重试
                    max_429 = 6
                    card = None
                    last_err = ""
                    for att in range(max_429):
                        c, err = wb_api._find_seller_card_by_nm(token, int(snm_id), max_pages=max_pages)
                        if isinstance(c, dict):
                            card = c
                            break
                        last_err = str(err or "")
                        if _is_rate_limited_err(last_err) and att + 1 < max_429:
                            time.sleep(min(8.0, 0.8 * (2**att)))
                            continue
                        break
                    if isinstance(card, dict):
                        fetched += 1
                        ok_n, fail_n, db_err = wb_db.upsert_shop_products_from_cards(
                            user_id=uid,
                            shop_id=int(shop_id),
                            seller_sid=seller_sid,
                            cards=[card],
                            sync_run_id=rid,
                        )
                        upserted += int(ok_n)
                        failed += int(fail_n)
                        if db_err:
                            status = "failed"
                            note = "写库失败: " + (db_err or "")[:500]
                            break
                    else:
                        failed += 1
                    if i + 1 < total and inter_gap > 0:
                        time.sleep(inter_gap)
                if status == "done" and not note:
                    note = f"补齐完成：写入 {upserted} 条，失败 {failed} 条"
            except Exception as e:
                status = "failed"
                note = str(e)
            finally:
                try:
                    wb_db.finish_shop_product_sync_run(
                        run_id=rid,
                        fetched_count=fetched,
                        upsert_count=upserted,
                        failed_count=failed,
                        status=status,
                        note=note[:2000] if note else "",
                    )
                except Exception:
                    pass
                phase = "done" if status == "done" else "failed"
                _sync_progress_upsert(
                    rid,
                    phase=phase,
                    page=total,
                    total_fetched=fetched,
                    total_upsert=upserted,
                    total_failed=failed,
                    note=note or ("完成" if status == "done" else "失败"),
                    status=status,
                    elapsed_sec=round(time.time() - t0, 1),
                )
                _sync_clear_shop_run(uid, seller_sid, rid)

        th = threading.Thread(target=_worker, daemon=True, name=f"wb_sync_missing_{rid}")
        th.start()

        self._json_ok(
            **{
                "async": True,
                "run_id": rid,
                "already_running": False,
                "message": f"已开始补齐同步：缺少 {len(missing)} 条",
                "missing": missing[:200],
                "missing_count": len(missing),
            }
        )

    def _handle_collected_products_merge_seller_cards(self):
        """
        POST JSON：事后将多张卖家卡并入同一目标卡（Wildberries POST /content/v2/cards/moveNm）。
        {
          "seller_sid": str,
          "target_seller_nm_id": int,
          "source_seller_nm_ids": [int, ...]
        }
        请求体按 OpenAPI 发送为数组：[{"nmID": 源, "targetNmID": 目标}, ...]。
        """
        if not self._ensure_login():
            return
        try:
            import wb_api
            import wb_auth_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        uid = int(u["id"])
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        seller_sid = str(p.get("seller_sid") or "").strip()
        if not seller_sid:
            self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
            return
        if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
            self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
            return
        token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
        if not token:
            self._send_json({"ok": False, "error": "该店铺未配置 API Token"}, 400)
            return
        try:
            target = int(p.get("target_seller_nm_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "target_seller_nm_id 无效"}, 400)
            return
        if target <= 0:
            self._send_json({"ok": False, "error": "target_seller_nm_id 须为正整数"}, 400)
            return
        src_raw = p.get("source_seller_nm_ids")
        if not isinstance(src_raw, list):
            src_raw = []
        sources: list[int] = []
        for x in src_raw:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0 and n != target:
                sources.append(n)
        sources = list(dict.fromkeys(sources))
        if not sources:
            self._send_json(
                {"ok": False, "error": "source_seller_nm_ids 至少 1 个有效 nm，且不能与目标相同"},
                400,
            )
            return
        payload = [{"nmID": s, "targetNmID": target} for s in sources]
        r = wb_api.content_cards_move_nm(token, payload)
        if not r.get("success"):
            self._send_json(
                {
                    "ok": False,
                    "error": r.get("error") or "moveNm 请求失败",
                    "wb_body": r.get("data"),
                },
                400,
            )
            return
        data = r.get("data")
        if isinstance(data, dict) and data.get("error") is True:
            self._send_json(
                {
                    "ok": False,
                    "error": str(data.get("errorText") or data.get("message") or data)[:2000],
                    "wb_body": data,
                },
                400,
            )
            return
        print(
            f"[wbweb][merge-seller-cards] user_id={uid} seller_sid={seller_sid!r} "
            f"target_nm={target} source_nms={sources}",
            flush=True,
        )
        self._send_json(
            {
                "ok": True,
                "message": (
                    f"已向 WB 提交 moveNm：{len(sources)} 个 nm 并入目标 {target}（结果以卖家后台与接口为准）"
                ),
                "wb_body": data,
            }
        )

    def _handle_wb_seller_card_for_edit(self, parsed: urllib.parse.ParseResult):
        from wbweb.wb_shop_products_handlers import handle_wb_seller_card_for_edit

        return handle_wb_seller_card_for_edit(self, parsed)

    def _handle_wb_seller_card_update(self):
        from wbweb.wb_shop_products_handlers import handle_wb_seller_card_update

        return handle_wb_seller_card_update(self)

    def _handle_collected_products_batch_estimate_package_dims(self):
        from wbweb.wb_shop_products_handlers import handle_collected_products_batch_estimate_package_dims

        return handle_collected_products_batch_estimate_package_dims(self)

    def _handle_chajian_ping(self):
        from wbweb.chajian_handlers import handle_chajian_ping

        return handle_chajian_ping(self)

    def _handle_chajian_collect_card(self):
        from wbweb.chajian_handlers import handle_chajian_collect_card

        return handle_chajian_collect_card(self)

    def _handle_chajian_wb_token_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.chajian_handlers import handle_chajian_wb_token_get

        return handle_chajian_wb_token_get(self, parsed)

    def _handle_collected_products_publish(self):
        from wbweb.collected_heavy_handlers import handle_collected_products_publish

        return handle_collected_products_publish(self)

    def _handle_collected_products_mark_publish_failed(self):
        """POST JSON { nm_ids: number[], reason?: string } — 客户端超时等场景标为发布失败（默认原因：超时失败）。"""
        if not self._ensure_login():
            return
        try:
            import wb_db
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        u = self._get_auth_user()
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        raw_ids = p.get("nm_ids")
        if not isinstance(raw_ids, list):
            raw_ids = []
        ids: list[int] = []
        for x in raw_ids:
            try:
                ni = int(x)
            except (TypeError, ValueError):
                continue
            if ni > 0:
                ids.append(ni)
        ids = list(dict.fromkeys(ids))
        if not ids:
            self._send_json({"ok": False, "error": "nm_ids 不能为空"}, 400)
            return
        reason_raw = p.get("reason")
        reason = str(reason_raw).strip()[:1000] if reason_raw is not None else ""
        if not reason:
            reason = "超时失败"
        recs = [(n, reason) for n in ids]
        ok_m, msg_m, n_m = wb_db.mark_collected_publish_failed(
            recs, auth_user_id=int(u["id"])
        )
        if not ok_m:
            self._send_json({"ok": False, "error": msg_m}, 400)
            return
        self._send_json(
            {
                "ok": True,
                "message": f"已标记 {n_m} 条为发布失败",
                "updated": n_m,
                "failed_nm_ids": ids,
            }
        )

    def _handle_collected_product_get(self, parsed: urllib.parse.ParseResult):
        from wbweb.collected_product_detail_handlers import handle_collected_product_get

        return handle_collected_product_get(self, parsed)
    def _handle_wb_estimate_package_dims(self):
        """POST /api/wb/estimate-package-dims JSON { title } → DeepSeek 估算包装长宽高(cm)与毛重(kg)。"""
        if not self._ensure_login():
            return
        p = self._read_json_body()
        if not isinstance(p, dict):
            self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
            return
        title = p.get("title")
        if not isinstance(title, str):
            title = str(title or "").strip()
        else:
            title = title.strip()
        if not title:
            self._send_json({"ok": False, "error": "缺少商品标题 title"}, 400)
            return
        try:
            import wb_deepseek_package_dims as _epd
        except ImportError as e:
            self._send_json({"ok": False, "error": f"模块不可用: {e}"}, 500)
            return
        payload, err = _epd.estimate_package_dims_from_title(title)
        if err:
            self._send_json({"ok": False, "error": err}, 400)
            return
        self._send_json({"ok": True, **payload})

    def _handle_collected_product_save(self):
        from wbweb.collected_product_detail_handlers import handle_collected_product_save

        return handle_collected_product_save(self)
    def _handle_product_video_upload(self):
        from wbweb.collected_product_detail_handlers import handle_product_video_upload

        return handle_product_video_upload(self)
    def _handle_product_image_upload(self):
        from wbweb.collected_product_detail_handlers import handle_product_image_upload

        return handle_product_image_upload(self)
    def _handle_product_image_file(self, parsed: urllib.parse.ParseResult):
        from wbweb.collected_product_detail_handlers import handle_product_image_file

        return handle_product_image_file(self, parsed)
    def _handle_product_video_file(self, parsed: urllib.parse.ParseResult):
        from wbweb.collected_product_detail_handlers import handle_product_video_file

        return handle_product_video_file(self, parsed)
def main():
    port = int(os.environ.get("WB_WEB_PORT", "8765"))
    addr = ("", port)
    httpd = ThreadingHTTPServer(addr, CollectProductsHandler)
    print(f"[wbweb] 静态目录: {WEB_ROOT}", flush=True)
    print(
        f"[wbweb] 本机服务 http://127.0.0.1:{port}/  SPA 入口 /app/  独立页 collected-products.html 等",
        flush=True,
    )
    print(
        "[wbweb] 日志：默认仅错误 HTTP 与异常；"
        "WB_WEB_ACCESS_LOG=all 打印每条请求；"
        "WB_WEB_VERBOSE=1 打印采集列表/角标耗时与 SQL 分页；"
        "WB_WEB_HELP_ROUTES=1 启动时打印全部路由说明",
        flush=True,
    )
    if _wb_web_print_routes_on_startup():
        print("[wbweb] 注册 POST /api/auth/register  登录 POST /api/auth/login", flush=True)
        print("[wbweb] 店铺 GET/POST /api/user/shops（需 X-Session-Token）", flush=True)
        print(
            "[wbweb] POST /api/wb/stock-mgmt/update-stocks（店铺商品等：Marketplace 写库存）",
            flush=True,
        )
        print(
            "[wbweb] GET /api/wb/all-products/db、db/warehouses、db/prices、tags、POST inline-price、tag-create、tag-link、tag-unlink、tag-update、tag-delete、tags-reconcile、sync-status、stock-sync-status、price-sync-status",
            flush=True,
        )
        print("[wbweb] GET /api/wb/subject-charcs?subject_id=（类目模板，默认 locale=zh）", flush=True)
        print("[wbweb] GET /api/wb/content-brands?seller_sid=&subject_id=（店铺 Token 拉 WB 品牌）", flush=True)
        print(
            "[wbweb] POST /api/wb/content-brands/translate（品牌名 中+俄 展示，库缓存优先）",
            flush=True,
        )
        print("[wbweb] GET /api/wb/content/directory?type=colors（WB 参考字典）", flush=True)
        print(
            "[wbweb] POST /api/wb/estimate-package-dims（DeepSeek 按标题估算包装尺寸，需登录与密钥）",
            flush=True,
        )
        print(
            "[wbweb] POST /api/collected-products/publish（关联店铺后→调 WB content/v2/cards/upload + 挂图；详见控制台 [wbweb][publish] 日志）",
            "[wbweb] POST /api/collected-products/delete JSON { nm_ids }（仅删当前账号采集箱行，不删总表）",
            "[wbweb] POST /api/collected-products/clear-draft-collection（一键清空我的采集草稿，不删总表）",
            "[wbweb] POST /api/collected-products/batch-price-stock（改价/计划库存/DeepSeek；sync_to_wb 时先 WB 再写库）",
            "[wbweb] POST /api/collected-products/export-lingerie-excel JSON { nm_ids }（内衣类目批量表 xlsx 下载）",
            "[wbweb] POST /api/collected-products/batch-import-from-market JSON { nm_ids }（选品市场批量认领→复制总表到当前用户采集箱）",
            "[wbweb] POST /api/collected-products/batch-estimate-package-dims（DeepSeek 批量估包装，单事务）",
            "[wbweb] POST /api/collected-products/merge-seller-cards（事后合并：WB content/v2/cards/moveNm）",
            flush=True,
        )
    # 把耗时初始化放到后台线程：prewarm_schema 在远端 RDS 上经常 20s+，
    # 否则 httpd.serve_forever() 之前桌面侧 8765 端口虽然 accept 了 TCP 但不回 HTTP，
    # 桌面 _check_local_web_ready 只等 12.5s 就误报「Web 管理端口检查失败」
    def _bg_init():
        try:
            import wb_db as _wb_db_prewarm
            _wb_db_prewarm.prewarm_schema()
        except Exception as e:
            print(f"[wbweb] prewarm_schema: {e}", flush=True)
        try:
            import wb_dashboard_db as _wb_dashboard_db_init
            import wb_dashboard_scheduler as _wb_dashboard_scheduler

            _wb_dashboard_db_init.ensure_schema()
            try:
                n = _wb_dashboard_db_init.register_all_user_shops(0, include_all=True)
                print(f"[wbweb] dashboard 系统级登记: +{n} 新店铺", flush=True)
            except Exception as _e_reg:
                print(f"[wbweb] dashboard 系统级登记失败: {_e_reg}", flush=True)
            _wb_dashboard_scheduler.start_scheduler()
        except Exception as e:
            print(f"[wbweb] dashboard scheduler start: {e}", flush=True)

    threading.Thread(target=_bg_init, name="wbweb-bg-init", daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[wbweb] 已停止", flush=True)


if __name__ == "__main__":
    main()
