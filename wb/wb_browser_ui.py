# -*- coding: utf-8 -*-
"""
WB 俄罗斯 桌面端：Qt 内嵌采集管理（采集时会用到浏览器）。
启动后打开 WB 卖家后台页，API 请求使用 config 中的 Token。

启动本程序时会自动拉起 wbweb/api_server.py（默认 http://127.0.0.1:8765/）。
打包版使用独立子进程跑 HTTP 服务，避免与 Qt/WebEngine 同进程线程跑 serve_forever 时触发 Windows 致命异常导致整程序退出。
若已单独运行 api_server，端口占用则跳过。
仅开桌面不要 Web：设置环境变量 WB_SKIP_WEB_SERVER=1
"""
import os
import sys
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
import re
import json
from functools import partial
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urljoin, urlunparse
import urllib.request
from datetime import datetime

from PyQt6.QtCore import Qt, QUrl, QObject, pyqtSignal, QTimer, QPoint
from PyQt6.QtGui import QDesktopServices, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QComboBox,
    QSplitter,
    QFrame,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QSpinBox,
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QMessageBox,
    QMenu,
    QDialog,
    QTextEdit,
    QDialogButtonBox,
    QTabWidget,
    QTabBar,
    QStyleFactory,
)

# 视频/媒体相关 chromium 命令行：必须在 QApplication / 任何 WebEngine API 触达之前生效。
# 设在模块顶部，确保子进程或库再 import wb_browser_ui 时也能拿到。
# - autoplay-policy=no-user-gesture-required ：取消 Chrome 默认的「需用户先点过页面才能自动播放」策略
# - --disable-features=AutoplayIgnoreWebAudio ：附带保险（部分 WB 视频用 WebAudio 控制声音）
# - --enable-features=OverlayScrollbar ：观感优化，无关播放
_extra_flags = (
    "--autoplay-policy=no-user-gesture-required "
    "--disable-features=AutoplayIgnoreWebAudio "
    # 让 Chromium 自身的 UI 语言、Accept-Language 都按中文优先 —— 否则淘宝/京东的反爬会因为
    # HTTP Accept-Language 是英文优先就直接出英文「unusual traffic」页面（默认 zh-CN 用户绝不会看到那个）
    "--lang=zh-CN "
    "--accept-lang=zh-CN,zh;q=0.9,en;q=0.8"
)
_existing_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
if _extra_flags not in _existing_flags:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (_existing_flags + " " + _extra_flags).strip()


# ── 代理 IP 配置（持久化到 logs 目录的 JSON）──
# 模块顶部读取一次：若 enabled=True 则把 --proxy-server=<scheme>://<host>:<port> 加进 chromium 命令行。
# 改动 proxy 设置后必须重启桌面端才生效（chromium net stack 只读启动参数；运行时 setApplicationProxy
# 只对 Qt-自身网络如 urllib/httpx 生效，对 WebEngine 内嵌页面无效）。
def _wb_proxy_config_path() -> str:
    """proxy 配置文件路径：与 wbweb_subprocess.log 同目录（logs/wb_proxy_config.json）。"""
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(os.path.abspath(sys.executable))
        else:
            base = os.path.dirname(os.path.abspath(__file__))
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    d = os.path.join(base, "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return os.path.join(d, "wb_proxy_config.json")


def _wb_load_proxy_config() -> dict:
    """读取 proxy 配置；不存在或解析失败返回 disabled。"""
    import json as _json
    p = _wb_proxy_config_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            obj = _json.load(f) or {}
    except FileNotFoundError:
        return {"enabled": False}
    except Exception:
        return {"enabled": False}
    if not isinstance(obj, dict):
        return {"enabled": False}
    obj["enabled"] = bool(obj.get("enabled"))
    return obj


def _wb_save_proxy_config(cfg: dict) -> None:
    import json as _json
    p = _wb_proxy_config_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            _json.dump(cfg or {}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _wb_proxy_chromium_flag(cfg: dict) -> str:
    """把 proxy 配置组装成 --proxy-server=... 单条命令行（不含 user/pass，凭据由运行时 auth 弹窗处理）。
    cfg 不启用或字段无效时返回空字符串。"""
    if not cfg or not cfg.get("enabled"):
        return ""
    scheme = str(cfg.get("scheme") or "http").strip().lower()
    if scheme not in ("http", "https", "socks5"):
        return ""
    host = str(cfg.get("host") or "").strip()
    if not host:
        return ""
    try:
        port = int(cfg.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if port <= 0 or port > 65535:
        return ""
    return f"--proxy-server={scheme}://{host}:{port}"


_proxy_cfg_loaded = _wb_load_proxy_config()
_proxy_flag = _wb_proxy_chromium_flag(_proxy_cfg_loaded)
if _proxy_flag:
    _existing_flags2 = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if _proxy_flag not in _existing_flags2:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (_existing_flags2 + " " + _proxy_flag).strip()


try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import (
        QWebEngineProfile,
        QWebEnginePage,
        QWebEngineSettings,
        QWebEngineScript,
    )
except ImportError:
    QWebEngineView = None
    QWebEnginePage = None
    QWebEngineProfile = None
    QWebEngineSettings = None
    QWebEngineScript = None

# 当前文件位于 wb/；需要把“项目根目录”加入 sys.path，才能 import wb.*（以及兼容直接运行脚本）。
_WB_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_WB_DIR)
if _ROOT_DIR and _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

# 子进程仅跑 wbweb（与桌面共用同一入口文件，避免再打一个 exe）
WBWEB_API_CHILD_FLAG = "--wbweb-api-child"
_WBWEB_API_CHILD_PROC: subprocess.Popen | None = None


def _desktop_log_path() -> str:
    """运行日志（源码/打包统一落到可执行文件同目录）。"""
    try:
        if getattr(sys, "frozen", False):
            return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "wb_desktop.log")
    except Exception:
        pass
    return os.path.join(_WB_DIR, "wb_desktop.log")


def _collect_note_append_cookie_hint(note_out: str) -> str:
    """采集摘要含 498/antibot 时追加可操作提示（避免重复拼接）。"""
    s = (note_out or "").strip()
    if not s:
        return s
    if "498" not in s and "antibot" not in s.lower():
        return s
    if "Cookie 无效请点击" in s and "同步Cookie" in s:
        return s
    return s + "；Cookie 无效请点击「同步Cookie」后再采集"


def _desktop_log(msg: str) -> None:
    try:
        with open(_desktop_log_path(), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass

try:
    from config import (
        get_api_token,
        get_cny_rub_rate,
        get_exchange_rate_convert_enabled,
        get_wb_cookie_for_www,
        get_zh_to_ru_search_enabled,
        load_config,
        save_wb_cookie,
        set_exchange_rate_convert_enabled,
        set_wb_cookie_runtime,
        set_zh_to_ru_search_enabled,
    )
except ImportError:
    from wb.config import (
        get_api_token,
        get_cny_rub_rate,
        get_exchange_rate_convert_enabled,
        get_wb_cookie_for_www,
        get_zh_to_ru_search_enabled,
        load_config,
        save_wb_cookie,
        set_exchange_rate_convert_enabled,
        set_wb_cookie_runtime,
        set_zh_to_ru_search_enabled,
    )
try:
    from wb_embed_cookie import cookie_domain_matches_wb, schedule_collect_wb_cookie_header
except ImportError:
    from wb.wb_embed_cookie import cookie_domain_matches_wb, schedule_collect_wb_cookie_header
try:
    from wb_fx_cache import get_live_cny_rub_rate_cached, peek_fresh_cny_rub_rate_from_cache
except ImportError:
    from wb.wb_fx_cache import get_live_cny_rub_rate_cached, peek_fresh_cny_rub_rate_from_cache

try:
    from wb_charc_translate import resolve_product_title_zh_batch
except ImportError:
    try:
        from wb.wb_charc_translate import resolve_product_title_zh_batch
    except ImportError:

        def resolve_product_title_zh_batch(labels: list[str]) -> dict[str, str]:
            return {str(x).strip(): str(x).strip() for x in labels if str(x).strip()}

try:
    # Avoid Windows console GBK encoding errors when printing UTF-8 JSON.
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# ---------- 全局 UI 样式 (QSS) ----------
WB_APP_STYLE = """
/* 全局基础字体与背景 */
QWidget {
    font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    color: #333333;
}

QMainWindow, QDialog {
    background-color: #f8f9fa;
}

/* 顶部导航栏 */
#wb_topbar {
    background: qlineargradient(x1:0 y1:0, x2:0 y2:1,
        stop:0 #2d2b3d, stop:1 #1e1c2a);
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

QPushButton#wb_topnav_btn {
    color: #b0aec2;
    background-color: transparent;
    border: none;
    border-radius: 8px;
    padding: 4px 14px;
    font-size: 13px;
}

QPushButton#wb_topnav_btn:hover {
    background-color: rgba(123, 97, 255, 0.18);
    color: #ffffff;
}

QPushButton#wb_topnav_btn:checked {
    background-color: #7b61ff;
    color: #ffffff;
    font-weight: bold;
}

QPushButton#wb_topbar_btn {
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.15);
    border-radius: 6px;
    padding: 3px 12px;
    font-size: 13px;
}

QPushButton#wb_topbar_btn:hover {
    background-color: rgba(123, 97, 255, 0.45);
    border-color: rgba(255, 255, 255, 0.3);
}

QPushButton#wb_topbar_btn:disabled {
    color: rgba(255, 255, 255, 0.35);
    background-color: rgba(255, 255, 255, 0.04);
    border-color: rgba(255, 255, 255, 0.08);
}

QLineEdit#wb_topbar_url_edit {
    background-color: rgba(255, 255, 255, 0.95);
    color: #222;
    border: 1px solid rgba(255, 255, 255, 0.2);
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 13px;
}

QLineEdit#wb_topbar_url_edit:focus {
    border: 1px solid #7b61ff;
}

/* 浏览器多标签 */
QTabWidget#wb_browser_tabs::pane {
    border: 1px solid #d8d8e0;
    top: -1px;
}

QTabBar::tab {
    background: #ececf3;
    color: #333;
    padding: 4px 12px;
    border: 1px solid #d8d8e0;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
    min-width: 80px;
    max-width: 220px;
}

QTabBar::tab:selected {
    background: #ffffff;
    color: #222;
    font-weight: bold;
}

QTabBar::tab:hover:!selected {
    background: #f5f5fa;
}

/* 自定义关闭按钮（QPushButton via setTabButton）：保证 × 字符在 Fusion 风格下也可见 */
QPushButton#wb_browser_tab_close_btn {
    background: transparent;
    color: #777;
    border: none;
    font-size: 14px;
    font-weight: bold;
    padding: 0;
}

QPushButton#wb_browser_tab_close_btn:hover {
    background: #ff7878;
    color: #ffffff;
    border-radius: 3px;
}

QPushButton#wb_collect_panel_toggle_btn {
    min-width: 22px;
    max-width: 22px;
    min-height: 26px;
    max-height: 26px;
    padding: 0;
    color: #5a47d6;
    background: #ffffff;
    border: 1px solid #7b61ff;
    border-radius: 8px;
    font-size: 16px;
    font-weight: 700;
}

QPushButton#wb_collect_panel_toggle_btn:hover {
    background: #f3f0ff;
    border-color: #6a4dff;
    color: #4b36cf;
}

/* 收藏夹下拉菜单：Fusion 默认在自定义主题下经常变成「白底白字」看不见，这里强制可读配色 */
QMenu#wb_topbar_bookmarks_menu {
    background: #ffffff;
    color: #222;
    border: 1px solid #d8d8e0;
    padding: 4px 0;
}

QMenu#wb_topbar_bookmarks_menu::item {
    padding: 6px 16px;
    color: #222;
}

QMenu#wb_topbar_bookmarks_menu::item:selected {
    background: #7b61ff;
    color: #ffffff;
}

QMenu#wb_topbar_bookmarks_menu::item:disabled {
    color: #999;
}

QMenu#wb_topbar_bookmarks_menu::separator {
    height: 1px;
    background: #ececf3;
    margin: 4px 8px;
}

/* ⋮ 三点菜单：复用同款配色 */
QMenu#wb_topbar_more_menu {
    background: #ffffff;
    color: #222;
    border: 1px solid #d8d8e0;
    padding: 4px 0;
    min-width: 220px;
}
QMenu#wb_topbar_more_menu::item {
    padding: 8px 18px;
    color: #222;
}
QMenu#wb_topbar_more_menu::item:selected {
    background: #7b61ff;
    color: #ffffff;
}
QMenu#wb_topbar_more_menu::separator {
    height: 1px;
    background: #ececf3;
    margin: 4px 8px;
}

QPushButton#wb_browser_tab_add_btn {
    background: transparent;
    color: #555;
    border: none;
    font-size: 18px;
    font-weight: bold;
}

QPushButton#wb_browser_tab_add_btn:hover {
    background: rgba(123, 97, 255, 0.15);
    border-radius: 4px;
}

/* 按钮样式标准化 */
QPushButton {
    padding: 6px 16px;
    border-radius: 6px;
    font-weight: 500;
    border: 1px solid #ddd6f0;
    background-color: #ffffff;
}

QPushButton:hover {
    background-color: #f3f0ff;
    border-color: #7b61ff;
}

QPushButton:pressed {
    background-color: #e4e0ed;
}

QPushButton[primary="true"], QPushButton#btn_primary {
    background-color: #7b61ff;
    border-color: #7b61ff;
    color: #ffffff;
}

QPushButton[primary="true"]:hover, QPushButton#btn_primary:hover {
    background-color: #6848e8;
    border-color: #6848e8;
}

QPushButton:disabled {
    background-color: #f5f5f5;
    border-color: #e0e0e0;
    color: #aaaaaa;
}

/* 输入控件样式 */
QLineEdit, QSpinBox, QComboBox, QTextEdit {
    border: 1px solid #ddd6f0;
    border-radius: 6px;
    padding: 5px 10px;
    background-color: #ffffff;
    selection-background-color: #7b61ff;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus {
    border-color: #7b61ff;
}

QComboBox::drop-down {
    border: none;
    width: 20px;
}

/* 表格样式 */
QTableWidget {
    background-color: #ffffff;
    border: 1px solid #e4e0ed;
    border-radius: 8px;
    gridline-color: #f0edf5;
    selection-background-color: rgba(123, 97, 255, 0.1);
    selection-color: #7b61ff;
}

QHeaderView::section {
    background-color: #faf9ff;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #e4e0ed;
    color: #5d5a77;
    font-weight: bold;
}

/* 滚动条美化 */
QScrollBar:vertical {
    border: none;
    background: transparent;
    width: 8px;
    margin: 0px;
}

QScrollBar::handle:vertical {
    background: #d4d0e0;
    min-height: 20px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #a894ff;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

/* 复选框辅助 */
QCheckBox {
    spacing: 8px;
}
"""

def _wb_translate_checkbox_stylesheet() -> str:
    return ""  # 已被全局 QSS 接管


# 内嵌页：收集标题 — 与列表 article.product-card / j-card-item 内 h2.product-card__brand-wrap 一致
_WB_OVERLAY_COLLECT_TITLES_JS = r"""(() => {
  const titleTexts = [];
  const seen = new Set();
  const addT = (s) => {
    s = (s || "").replace(/\s+/g, " ").trim();
    if (s.length < 2 || seen.has(s)) return;
    seen.add(s);
    titleTexts.push(s);
  };
  try {
    document.querySelectorAll(
      'article.product-card [class*="product-card__brand-wrap"],' +
      'article.j-card-item [class*="product-card__brand-wrap"],' +
      'article[class*="product-card"] [class*="product-card__brand-wrap"]'
    ).forEach((n) => addT(n.innerText || n.textContent));
    document.querySelectorAll('[class*="product-card__brand-wrap"]').forEach((n) => addT(n.innerText || n.textContent));
    document.querySelectorAll('h2[class*="productTitle"]').forEach((h) => addT(h.innerText || h.textContent));
    document.querySelectorAll('[class*="productHeaderBrandText"]').forEach((h) => addT(h.innerText || h.textContent));
  } catch (e) {}
  return { titleTexts: titleTexts };
})()"""

# 商品详情弹层「Характеристики и описание」：规格表 + 描述段落（类名带 hash 的用 *= 匹配）
_WB_DETAILS_MODAL_COLLECT_JS = r"""(() => {
  const out = [];
  const seen = new Set();
  const add = (s) => {
    s = (s || "").replace(/\s+/g, " ").trim();
    if (s.length < 2 || seen.has(s)) return;
    seen.add(s);
    out.push(s);
  };
  const root =
    document.querySelector('[role="dialog"][class*="detailsModal"]') ||
    document.querySelector('[class*="detailsModal--"]') ||
    document.querySelector('[class*="detailsModal"]');
  const scope = root || document;
  try {
    scope.querySelectorAll('h2[class*="modalTitle"], [role="dialog"] h2.mo-typography_variant_title2').forEach((n) =>
      add(n.innerText || n.textContent)
    );
    scope.querySelectorAll('section[data-testid="product_additional_information"] table caption').forEach((n) =>
      add(n.innerText || n.textContent)
    );
    scope.querySelectorAll('section[data-testid="product_additional_information"] tbody tr th').forEach((th) => {
      const w = th.querySelector('[class*="cellWrapper"]') || th;
      add(w.innerText || w.textContent);
    });
    scope.querySelectorAll('section[data-testid="product_additional_information"] tbody tr td [class*="cellValue"] div').forEach(
      (n) => add(n.innerText || n.textContent)
    );
    scope.querySelectorAll('section#section-description p, #section-description p[class*="descriptionText"]').forEach((n) =>
      add(n.innerText || n.textContent)
    );
  } catch (e) {}
  return { detailTexts: out };
})()"""


def _wb_build_details_modal_apply_js(payload: dict) -> str:
    """详情弹层：detailMap + doDetails → 按原文 key 替换为中文。"""
    pjson = json.dumps(payload, ensure_ascii=False)
    return (
        "(function(p){\n"
        "var dm=p.detailMap||{};\n"
        "if(!p.doDetails)return;\n"
        "function repText(el){\n"
        "if(!el||el.getAttribute('data-wb-detail-done'))return;\n"
        "var src=(el.innerText||el.textContent||'').replace(/\\s+/g,' ').trim();\n"
        "if(src.length<2)return;\n"
        "var zh=dm[src];\n"
        "if(zh&&zh!==src){el.textContent=zh;el.setAttribute('data-wb-detail-done','1');}\n"
        "}\n"
        "var root=document.querySelector('[role=\"dialog\"][class*=\"detailsModal\"]')||"
        "document.querySelector('[class*=\"detailsModal--\"]')||document.querySelector('[class*=\"detailsModal\"]');\n"
        "var scope=root||document;\n"
        "scope.querySelectorAll('h2[class*=\"modalTitle\"],[role=\"dialog\"] h2.mo-typography_variant_title2').forEach(repText);\n"
        "scope.querySelectorAll('section[data-testid=\"product_additional_information\"] table caption').forEach(repText);\n"
        "scope.querySelectorAll('section[data-testid=\"product_additional_information\"] tbody tr th').forEach(function(th){\n"
        "var w=th.querySelector('[class*=\"cellWrapper\"]');repText(w||th);\n"
        "});\n"
        "scope.querySelectorAll('section[data-testid=\"product_additional_information\"] tbody tr td [class*=\"cellValue\"] div').forEach(repText);\n"
        "scope.querySelectorAll('section#section-description p,#section-description p[class*=\"descriptionText\"]').forEach(repText);\n"
        "})("
        + pjson
        + ");"
    )


def _wb_detail_zh_map_from_texts(text_list: list[str]) -> dict[str, str]:
    """
    详情弹层多段文案 → {页面上完整原文: 中文}。
    短句走 resolve_product_title_zh_batch（库缓存）；超长描述整段调 DeepSeek，避免 384 截断丢后半段。
    """
    try:
        try:
            from wb_charc_translate import translate_labels_via_deepseek as _tlvd
        except ImportError:
            from wb.wb_charc_translate import translate_labels_via_deepseek as _tlvd
    except Exception:
        _tlvd = None  # type: ignore[misc, assignment]

    short: list[str] = []
    long_texts: list[str] = []
    seen_s: set[str] = set()
    for t in text_list:
        raw = str(t or "").strip()
        if len(raw) < 2:
            continue
        if raw in seen_s:
            continue
        seen_s.add(raw)
        if len(raw) > 384:
            long_texts.append(raw)
        else:
            short.append(raw)

    out: dict[str, str] = {}
    if short:
        by_short = resolve_product_title_zh_batch(short)
        for raw in short:
            zh = by_short.get(raw)
            out[raw] = zh if (zh and zh != raw) else raw

    if long_texts and _tlvd is not None:
        for raw in long_texts:
            try:
                part = _tlvd([raw], mode="product_title")
                zh = part.get(raw) if isinstance(part, dict) else None
                out[raw] = (zh.strip() if isinstance(zh, str) and zh.strip() else raw)
            except Exception:
                out[raw] = raw
    elif long_texts:
        for raw in long_texts:
            out[raw] = raw

    return out


def _wb_build_product_overlay_apply_js(payload: dict) -> str:
    """titleMap + rate + doTitle + doFx → 内嵌页一次性注入（JSON 拼进脚本）。"""
    pjson = json.dumps(payload, ensure_ascii=False)
    return (
        "(function(p){\n"
        "var tm=p.titleMap||{};\n"
        "var rate=Number(p.rate)||0;\n"
        "var doTitle=!!p.doTitle;\n"
        "var doFx=!!p.doFx;\n"
        "if(doTitle){\n"
        "function rep(el){\n"
        "if(!el||el.getAttribute('data-wb-title-done'))return;\n"
        "var src=(el.innerText||el.textContent||'').replace(/\\s+/g,' ').trim();\n"
        "var zh=tm[src];\n"
        "if(zh&&zh!==src){el.textContent=zh;el.setAttribute('data-wb-title-done','1');}\n"
        "}\n"
        "document.querySelectorAll('article.product-card [class*=\"product-card__brand-wrap\"],article.j-card-item [class*=\"product-card__brand-wrap\"]').forEach(rep);\n"
        "document.querySelectorAll('[class*=\"product-card__brand-wrap\"]').forEach(rep);\n"
        "document.querySelectorAll('h2[class*=\"productTitle\"]').forEach(rep);\n"
        "document.querySelectorAll('[class*=\"productHeaderBrandText\"]').forEach(rep);\n"
        "}\n"
        "if(doFx&&rate>0){\n"
        "function fmt(rub){return '（约¥'+(rub/rate).toFixed(1)+'）';}\n"
        "function digitsOnlyRub(s){\n"
        "return parseInt(String(s||'').replace(/[^\\d]/g,''),10)||0;\n"
        "}\n"
        "function pickRub(el){\n"
        "var tx=(el.innerText||el.textContent||'').replace(/\\u00a0/g,' ').replace(/\\u202f/g,' ');\n"
        "var m=tx.match(/(\\d[\\d\\s\\u00a0\\u202f]*)\\s*₽/);\n"
        "if(!m)return null;\n"
        "var n=digitsOnlyRub(m[1]);\n"
        "return n>0?n:null;\n"
        "}\n"
        "function mark(el,rub){\n"
        "if(!el||el.getAttribute('data-wb-cny-done'))return;\n"
        "el.setAttribute('data-wb-cny-done','1');\n"
        "var sp=document.createElement('span');\n"
        "sp.className='wb-cny-hint';\n"
        "sp.style.cssText='color:#b71c1c;font-size:0.82em;margin-left:4px;white-space:nowrap;';\n"
        "sp.textContent=fmt(rub);\n"
        "var pa=el.parentNode;\n"
        "if(pa)pa.insertBefore(sp,el.nextSibling);\n"
        "}\n"
        "document.querySelectorAll('article.product-card,article.j-card-item').forEach(function(card){\n"
        "var mw=card.querySelector('[class*=\"product-card__middle-wrap\"]');\n"
        "if(!mw)return;\n"
        "mw.querySelectorAll('ins,del').forEach(function(el){\n"
        "var rub=pickRub(el);\n"
        "if(rub!=null)mark(el,rub);\n"
        "});\n"
        "});\n"
        "var sel='ins[class*=\"priceBlockFinalPrice\"],ins[class*=\"price__lower-price\"],ins[class*=\"wallet-price\"],ins.wallet-price,'+\n"
        "'del[class*=\"priceBlockOldPrice\"],[class*=\"priceBlockOldPrice\"],[class*=\"priceBlock\"] h2,'+\n"
        "'[class*=\"product-card__price\"] ins,[class*=\"product-card__price\"] del,'+\n"
        "'[class*=\"product-card__price\"] span,[class*=\"product-card__price\"] b,[class*=\"product-card__price\"] strong,'+\n"
        "'[class*=\"goods-card\"] ins,[class*=\"goods-card\"] del,[class*=\"goods-card\"] span,'+\n"
        "'article[class*=\"product-card\"] ins,article[class*=\"product-card\"] del,article.product-card ins,article.product-card del';\n"
        "document.querySelectorAll(sel).forEach(function(el){\n"
        "var rub=pickRub(el);\n"
        "if(rub!=null)mark(el,rub);\n"
        "});\n"
        "}"
        "})("
        + pjson
        + ");"
    )

try:
    from .services import card_fetch as _wb_card_fetch
    from .services import card_map as _wb_card_map
    from .services.detail_card_apply import DetailApplyCallbacks, apply_detail_worker_payload
    from .services import detail_card_worker as _wb_detail_card_worker_mod
    from .services.cookie_normalize import normalize_pasted_cookie_header as _wb_normalize_cookie_header_plain
    from .ui.specs_extract_controller import WbSpecsExtractController
    from .ui.wb_cookie_flows import (
        WbCookieImportBindings,
        WbCookieSyncBindings,
        run_wb_cookie_import_flow,
        start_v4_list_probe_after_cookie,
        start_wb_cookie_sync_flow,
    )
except ImportError:
    try:
        from services import card_fetch as _wb_card_fetch
        from services import card_map as _wb_card_map
        from services.detail_card_apply import DetailApplyCallbacks, apply_detail_worker_payload
        from services import detail_card_worker as _wb_detail_card_worker_mod
        from services.cookie_normalize import normalize_pasted_cookie_header as _wb_normalize_cookie_header_plain
        from ui.specs_extract_controller import WbSpecsExtractController
        from ui.wb_cookie_flows import (
            WbCookieImportBindings,
            WbCookieSyncBindings,
            run_wb_cookie_import_flow,
            start_v4_list_probe_after_cookie,
            start_wb_cookie_sync_flow,
        )
    except ImportError:
        from wb.services import card_fetch as _wb_card_fetch
        from wb.services import card_map as _wb_card_map
        from wb.services.detail_card_apply import DetailApplyCallbacks, apply_detail_worker_payload
        from wb.services import detail_card_worker as _wb_detail_card_worker_mod
        from wb.services.cookie_normalize import normalize_pasted_cookie_header as _wb_normalize_cookie_header_plain
        from wb.ui.specs_extract_controller import WbSpecsExtractController
        from wb.ui.wb_cookie_flows import (
            WbCookieImportBindings,
            WbCookieSyncBindings,
            run_wb_cookie_import_flow,
            start_v4_list_probe_after_cookie,
            start_wb_cookie_sync_flow,
        )

try:
    from wb_auth_db import (
        get_user_by_session,
        login_user,
        logout_session,
        register_user,
    )
except ImportError:
    try:
        from .wb_auth_db import (
            get_user_by_session,
            login_user,
            logout_session,
            register_user,
        )
    except ImportError:
        from wb.wb_auth_db import (
            get_user_by_session,
            login_user,
            logout_session,
            register_user,
        )

try:
    from .wb_v4_http import (
        collect_search_nm_ids_pages,
        collect_seller_catalog_nm_ids_all_pages,
        display_keyword_for_collect_url,
        parse_wb_collect_page_url,
        parse_wb_seller_supplier_url,
    )
except ImportError:
    try:
        from wb_v4_http import (
            collect_search_nm_ids_pages,
            collect_seller_catalog_nm_ids_all_pages,
            display_keyword_for_collect_url,
            parse_wb_collect_page_url,
            parse_wb_seller_supplier_url,
        )
    except ImportError:
        from wb.wb_v4_http import (
            collect_search_nm_ids_pages,
            collect_seller_catalog_nm_ids_all_pages,
            display_keyword_for_collect_url,
            parse_wb_collect_page_url,
            parse_wb_seller_supplier_url,
        )

try:
    from .wb_db import (
        collected_products_existing_nm_ids,
        user_items_existing_nm_ids,
        batch_import_master_to_user_items,
        save_browser_search_catalog_batch,
    )
except ImportError:
    try:
        from wb_db import (
            collected_products_existing_nm_ids,
            user_items_existing_nm_ids,
            batch_import_master_to_user_items,
            save_browser_search_catalog_batch,
        )
    except ImportError:
        from wb.wb_db import (
            collected_products_existing_nm_ids,
            user_items_existing_nm_ids,
            batch_import_master_to_user_items,
            save_browser_search_catalog_batch,
        )


def _finalize_browser_search_batch_data(
    results: list,
) -> tuple[list[dict], list[dict], list[str], bool, int]:
    """
    从批次 results 生成历史表行、save_payload、明细日志行（纯计算 + 可在线程中调用）。
    返回 (hist_entries, save_payload, log_lines, all_fail, total_nm_dedup)。
    """
    lines: list[str] = []
    seen_nm: set[int] = set()
    all_fail = True
    save_payload: list[dict] = []
    hist_entries: list[dict] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        url = r.get("url") or ""
        pages = int(r.get("pages") or 0)
        ids = r.get("ids") if isinstance(r.get("ids"), list) else []
        note = (r.get("note") or "").strip()
        kw = (r.get("keyword") or "").strip()
        if not kw:
            kw = display_keyword_for_collect_url(url)
        n_list = len(ids)
        n_done = r.get("detail_saved")
        if n_done is not None:
            try:
                n = int(n_done)
            except (TypeError, ValueError):
                n = n_list
        else:
            n = n_list
        for x in ids:
            try:
                seen_nm.add(int(x))
            except (TypeError, ValueError):
                pass
        if n_list > 0 or n > 0:
            all_fail = False
        head = ", ".join(str(x) for x in ids[:40])
        if n > 40:
            head += f" … 共 {n} 个"
        lines.append(
            f"── 页数={pages} 列表nm={n_list} 详情入库={n} ──\n{url}\n{head or '（无 id）'}"
        )
        if note:
            lines.append(f"备注: {note}")
        hist_entries.append(
            {
                "keyword": kw or "—",
                "pages": max(1, pages) if pages else 1,
                "url": url,
                "status": "完成" if (n > 0 or n_list > 0) else "失败",
                "nm_count": n,
                "note": note,
            }
        )
        save_payload.append(
            {
                "keyword": kw,
                "url": url,
                "pages": max(1, pages) if pages else 1,
                "ids": ids,
                "note": note,
                "detail_saved": n,
            }
        )
    return hist_entries, save_payload, lines, all_fail, len(seen_nm)


def _build_browser_search_running_rows_display(
    batch: list[dict], row_states: list[dict]
) -> list[dict]:
    """batch 与 row_states 等长；每项 state 含 status、nm_count（可选）。"""
    rows: list[dict] = []
    for j, it in enumerate(batch):
        kw = (it.get("keyword") or "").strip()
        if not kw:
            kw = display_keyword_for_collect_url(it.get("url") or "") or "—"
        st_j = row_states[j] if j < len(row_states) else {}
        st = (st_j.get("status") or "等待") if isinstance(st_j, dict) else "等待"
        nmc = st_j.get("nm_count") if isinstance(st_j, dict) else None
        rows.append(
            {
                "keyword": kw,
                "pages": int(it.get("pages") or 1),
                "url": (it.get("url") or "").strip(),
                "status": st,
                "nm_count": nmc,
            }
        )
    return rows


# 待采集任务列队本地 JSON（不入库）；与 wb_config.json 同目录
BROWSER_SEARCH_QUEUE_JSON_MAX = 500
_BROWSER_SEARCH_QUEUE_JSON = os.path.join(_WB_DIR, "browser_search_queue.json")
_DESKTOP_AUTH_SESSION_JSON = os.path.join(_WB_DIR, "desktop_auth_session.json")
# 内嵌 Web 顶栏：记住用户上次选择的店铺 / 仓库，切页与重启后默认沿用，直到用户在顶栏再次更改
_DESKTOP_EMBED_SHOP_SELECTION_JSON = os.path.join(_WB_DIR, "desktop_embed_shop_selection.json")


def _load_desktop_embed_shop_selection() -> dict[str, str]:
    path = _DESKTOP_EMBED_SHOP_SELECTION_JSON
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return {}
        return {
            "seller_sid": str(d.get("seller_sid") or "").strip(),
            "warehouse_id": str(d.get("warehouse_id") or "").strip(),
        }
    except Exception:
        return {}


def _save_desktop_embed_shop_selection(seller_sid: str, warehouse_id: str) -> None:
    path = _DESKTOP_EMBED_SHOP_SELECTION_JSON
    sid = (seller_sid or "").strip()
    wid = (warehouse_id or "").strip()
    if not sid:
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {"seller_sid": sid, "warehouse_id": wid},
                f,
                ensure_ascii=False,
                indent=2,
            )
    except Exception:
        pass


def _embed_combo_item_data_matches(combo: QComboBox, value: str) -> bool:
    want = str(value if value is not None else "").strip()
    for i in range(combo.count()):
        if str(combo.itemData(i) or "").strip() == want:
            return True
    return False


def _resolve_embed_shop_sid_for_sync(sc: QComboBox, locked_sid: str, page_sid: str) -> str:
    if _embed_combo_item_data_matches(sc, locked_sid):
        return str(locked_sid or "").strip()
    if _embed_combo_item_data_matches(sc, page_sid):
        return str(page_sid or "").strip()
    return ""


def _resolve_embed_wh_wid_for_sync(wc: QComboBox, locked_wid: str, page_wid: str) -> str:
    if _embed_combo_item_data_matches(wc, locked_wid):
        return str(locked_wid if locked_wid is not None else "").strip()
    if _embed_combo_item_data_matches(wc, page_wid):
        return str(page_wid if page_wid is not None else "").strip()
    return ""


def _normalize_browser_search_queue_item(raw: object) -> dict | None:
    """校验并归一化单条列队任务（搜索 URL 任务 或 第三方选品 nm 列表任务）。"""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    if kind == "nm_list" or (
        isinstance(raw.get("nm_ids"), list) and len(raw.get("nm_ids") or []) > 0
    ):
        nm_ids: list[int] = []
        seen_nm: set[int] = set()
        for x in raw.get("nm_ids") or []:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n <= 0 or n in seen_nm:
                continue
            seen_nm.add(n)
            nm_ids.append(n)
        if not nm_ids:
            return None
        kw = str(raw.get("keyword") or "").strip()
        if not kw:
            kw = f"第三方选品（{len(nm_ids)} 个 nm）"
        rti = raw.get("remote_task_id")
        try:
            remote_task_id = int(rti) if rti is not None and str(rti).strip() != "" else None
        except (TypeError, ValueError):
            remote_task_id = None
        return {
            "kind": "nm_list",
            "nm_ids": nm_ids,
            "keyword": kw,
            "pages": 1,
            "url": "",
            "remote_task_id": remote_task_id,
        }
    url = str(raw.get("url") or "").strip()
    if not url:
        return None
    ok, _ = parse_wb_collect_page_url(url)
    if not ok:
        return None
    try:
        pages = int(raw.get("pages") or 1)
    except (TypeError, ValueError):
        pages = 1
    pages = max(1, min(500, pages))
    kw = str(raw.get("keyword") or "").strip()
    if not kw:
        kw = display_keyword_for_collect_url(url) or "—"
    return {"url": url, "pages": pages, "keyword": kw}


def _load_browser_search_queue_json() -> list[dict]:
    path = _BROWSER_SEARCH_QUEUE_JSON
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for it in data:
        norm = _normalize_browser_search_queue_item(it)
        if norm:
            out.append(norm)
    if len(out) > BROWSER_SEARCH_QUEUE_JSON_MAX:
        out = out[-BROWSER_SEARCH_QUEUE_JSON_MAX:]
    return out


def _trim_browser_search_queue_front(queue: list[dict]) -> int:
    """超出上限时从队首删除，返回本次删除条数。"""
    dropped = 0
    while len(queue) > BROWSER_SEARCH_QUEUE_JSON_MAX:
        queue.pop(0)
        dropped += 1
    return dropped


def _save_browser_search_queue_json(queue: list[dict]) -> None:
    path = _BROWSER_SEARCH_QUEUE_JSON
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(queue, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as e:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except Exception:
            pass
        print(f"[wb_search_collect] 列队 JSON 保存失败: {e}", flush=True)


# 浏览器默认打开页面（可改 wb_config.json 的 seller_base_url 覆盖）
DEFAULT_WB_SELLER_URL = "https://www.wildberries.ru/"
# 与启动时后台线程拉起的 wbweb/api_server.py 默认端口一致
WB_WEB_ADMIN_LOCAL_URL = "http://127.0.0.1:8765/"
# 与浏览器一致走 Vue SPA（/app/），独立 *.html 仍可直链使用
WB_WEB_ADMIN_ENTRY_URL = "http://127.0.0.1:8765/app/collected-products"
WB_SELECTION_MARKET_ENTRY_URL = "http://127.0.0.1:8765/app/selection-market"

# 桌面内嵌：legacy 文件名 → SPA 路径（与 spa-app/src/router/index.js 一致）
_WB_WEB_EMBED_HTML_TO_APP_PATH: dict[str, str] = {
    "selection-market.html": "/app/selection-market",
    "collected-products.html": "/app/collected-products",
    "data-analysis.html": "/app/data-analysis",
    "all-products.html": "/app/all-products",
    "fbs-orders.html": "/app/fbs-orders",
    "settings.html": "/app/settings",
    "edit-product.html": "/app/edit-product",
}


def _wb_http_collect_nm_queue_pending(token: str) -> dict | None:
    """GET /api/collect-nm-queue/pending，返回 JSON dict 或 None。"""
    t = (token or "").strip()
    if not t:
        return {"ok": False, "error": "未登录（无 session token）"}
    try:
        b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
        url = f"{b.scheme}://{b.netloc}/api/collect-nm-queue/pending"
        req = urllib.request.Request(url, headers={"X-Session-Token": t})
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        out = json.loads(raw)
        return out if isinstance(out, dict) else None
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _wb_http_push_wb_cookie(token: str, cookie: str, source: str = "desktop_push") -> dict | None:
    """POST /api/config/wb-cookie，将桌面读到的 WB Cookie 推送到 Web 端按用户存放。"""
    t = (token or "").strip()
    if not t:
        return {"ok": False, "error": "未登录（无 session token）"}
    body = json.dumps(
        {"cookie": cookie or "", "source": source or "desktop_push"},
        ensure_ascii=False,
    ).encode("utf-8")
    try:
        b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
        url = f"{b.scheme}://{b.netloc}/api/config/wb-cookie"
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")
        req.add_header("X-Session-Token", t)
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        out = json.loads(raw)
        return out if isinstance(out, dict) else None
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _wb_http_collect_nm_queue_ack(token: str, task_ids: list) -> dict | None:
    """POST /api/collect-nm-queue/ack。"""
    t = (token or "").strip()
    if not t:
        return {"ok": False, "error": "未登录（无 session token）"}
    body = json.dumps({"task_ids": task_ids}, ensure_ascii=False).encode("utf-8")
    try:
        b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
        url = f"{b.scheme}://{b.netloc}/api/collect-nm-queue/ack"
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")
        req.add_header("X-Session-Token", t)
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        out = json.loads(raw)
        return out if isinstance(out, dict) else None
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _wb_web_admin_url_path_is_entry(path: str) -> bool:
    """登录成功后应从「空壳/登录」跳进业务内嵌页的路径（含 SPA 根）。"""
    s = (path or "").strip().lower().rstrip("/")
    if s in ("", "/index.html", "/login.html"):
        return True
    if s == "/app":
        return True
    if s == "/app/index.html":
        return True
    return False


def _wb_web_embed_page(html_path: str) -> str:
    """内嵌 WebView：与系统浏览器同一套 Vue SPA，仅附加 wb_embed=1 触发顶部横条布局。"""
    base = urlparse(WB_WEB_ADMIN_LOCAL_URL)
    origin = f"{base.scheme}://{base.netloc}".rstrip("/")
    hp = ((html_path or "").strip().lstrip("/")).lower()
    route = _WB_WEB_EMBED_HTML_TO_APP_PATH.get(hp)
    if not route:
        route = "/app/collected-products"
    return f"{origin}{route}?wb_embed=1"


def _wb_web_admin_embed_url() -> str:
    """内嵌 WebView 加载采集发布页（与网页侧栏「采集发布」一致）。"""
    return _wb_web_embed_page("collected-products.html")


def _wb_selection_market_embed_url() -> str:
    """内嵌 WebView 打开选品市场。"""
    return _wb_web_embed_page("selection-market.html")


def _normalize_wb_search_page_url(url: str) -> str:
    """地址栏未写 https 但包含 wildberries.ru 时自动补全，否则 urlparse 无法识别主机名。"""
    u = (url or "").strip()
    if not u:
        return u
    try:
        p = urlparse(u)
    except Exception:
        return u
    if p.scheme in ("http", "https"):
        return u
    if "wildberries.ru" in u:
        return "https://" + u.lstrip("/")
    return u


def _wb_canonicalize_navigation_url(url: str) -> str:
    """
    内嵌浏览器地址栏常见误粘贴：无协议、或以 u/catalog/... 开头（主机被截断）。
    规范成可解析的 https://www.wildberries.ru/...，供唯一方案 acceptNavigationRequest 识别 search.aspx。
    """
    u = (url or "").strip()
    if not u:
        return DEFAULT_WB_SELLER_URL
    try:
        if re.match(r"^https?://", u, re.I):
            p = urlparse(u)
            net = (p.netloc or "").lower()
            # 误成 https://u/catalog/...（缺 wildberries 主机）
            if net == "u" and "/catalog" in (p.path or ""):
                return urlunparse(
                    (
                        "https",
                        "www.wildberries.ru",
                        p.path or "",
                        p.params,
                        p.query,
                        p.fragment,
                    )
                )
            return u
        low = u.lower()
        if "wildberries.ru" in low.replace(" ", ""):
            return "https://" + u.split("://", 1)[-1].lstrip("/")
        if "search.aspx" in low or re.search(r"catalog/\d+/search\.aspx", low):
            path = u.strip().lstrip("/")
            if path.startswith("u/"):
                path = "catalog/" + path[2:].lstrip("/")
            return "https://www.wildberries.ru/" + path
        return "https://" + u.lstrip("/")
    except Exception:
        return u if u.startswith("http") else "https://" + u.lstrip("/")


def _wb_storage_dir():
    """
    浏览器持久化目录：Cookie/缓存/IndexedDB，重启后无需重复登录。

    注意：打包后目录可能位于 Program Files 等不可写位置；若写入失败会导致：
    - Disk cache 创建失败（常见 0x5 拒绝访问）
    - Quota/IndexedDB 数据库打不开（StorageHelper 报错）
    """
    env = (os.environ.get("WB_BROWSER_STORAGE_DIR") or "").strip()
    if env:
        return env
    try:
        base = (os.environ.get("LOCALAPPDATA") or "").strip()
    except Exception:
        base = ""
    if base:
        return os.path.join(base, "WB采集台", "wb_storage")
    # 兜底：至少不要写到只读安装目录
    return os.path.join(os.path.expanduser("~"), "AppData", "Local", "WB采集台", "wb_storage")


# Wildberries 等对 QtWebEngine 默认 UA 常判定为“非桌面 Chrome”，顶栏走窄屏/移动布局（白色搜索条不出现）。
_WB_WEBENGINE_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


_WB_WEBENGINE_ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.8"


def _apply_wb_webengine_desktop_user_agent(profile) -> None:
    if profile is None or QWebEngineProfile is None:
        return
    try:
        profile.setHttpUserAgent(_WB_WEBENGINE_DESKTOP_UA)
    except Exception:
        pass
    # Accept-Language：HTTP 层告诉服务端「我是中文用户」。Qt 6.5+ 才有 setHttpAcceptLanguage，
    # 老版本走 chromium 命令行 --accept-lang 兜底。
    try:
        if hasattr(profile, "setHttpAcceptLanguage"):
            profile.setHttpAcceptLanguage(_WB_WEBENGINE_ACCEPT_LANGUAGE)
    except Exception:
        pass


def _apply_wb_webengine_media_settings(profile_or_settings) -> None:
    """打开视频播放相关的全部 WebEngineSettings。
    入参可以是 QWebEngineProfile，也可以是 QWebEngineSettings；前者会调它的 settings()。
    覆盖：
    - PlaybackRequiresUserGesture=False —— 不需要先点页面再播放（与 chromium 命令行 autoplay-policy 双保险）
    - PluginsEnabled=True —— 部分站点视频走 <embed>/PDF 嵌入路径
    - JavascriptCanAccessClipboard=True —— 复制按钮 / 视频时间复制等常见 Web 行为
    - LocalContentCanAccessRemoteUrls=True —— 自家本机 8765 渲染页里嵌远端视频时
    - AllowRunningInsecureContent=True —— 站点 https 但视频源 http 时仍能播
    - WebGLEnabled=True —— 部分自适应播放器初始化用 WebGL（默认是 True，显式确保）
    - ScreenCaptureEnabled=True —— 兼容 getDisplayMedia 的页面（无副作用）
    设置失败时静默忽略 —— 这些 attr 在不同 PyQt6 版本下名字稍有差异。"""
    if QWebEngineSettings is None:
        return
    s = profile_or_settings
    try:
        if QWebEngineProfile is not None and isinstance(profile_or_settings, QWebEngineProfile):
            s = profile_or_settings.settings()
    except Exception:
        return
    if s is None:
        return
    Attr = QWebEngineSettings.WebAttribute
    # name → desired bool；用名字访问而不是固定列表，避免 PyQt6 不同小版本枚举缺失时整体崩
    desired: list[tuple[str, bool]] = [
        ("PlaybackRequiresUserGesture", False),
        ("PluginsEnabled", True),
        ("JavascriptCanAccessClipboard", True),
        ("JavascriptCanPaste", True),
        ("LocalContentCanAccessRemoteUrls", True),
        ("LocalContentCanAccessFileUrls", True),
        ("AllowRunningInsecureContent", True),
        ("WebGLEnabled", True),
        ("ScreenCaptureEnabled", True),
        ("FullScreenSupportEnabled", True),
        ("AutoLoadImages", True),
        ("LocalStorageEnabled", True),
    ]
    for name, val in desired:
        try:
            attr = getattr(Attr, name)
        except Exception:
            continue
        try:
            s.setAttribute(attr, val)
        except Exception:
            pass


# 反指纹注入：把 QtWebEngine 与原生 Chrome 不一致的 navigator/* 与 WebGL 字段抹平。
# 没这些注入时，淘宝/京东/Cloudflare 等会因「navigator.webdriver / plugins=空 / window.chrome 缺失」
# 直接判定为机器人，弹滑块或验证码；这套脚本是 puppeteer-stealth 等开源工具的最小子集。
_WB_ANTI_FINGERPRINT_JS = r"""
(function(){
  'use strict';
  // 1) navigator.webdriver -> undefined（部分 QtWebEngine 版本会暴露 true）
  try {
    Object.defineProperty(Navigator.prototype, 'webdriver', {
      get: function(){ return undefined; }, configurable: true
    });
  } catch(e){}

  // 2) navigator.plugins -> 至少 5 个像样的内建 PDF 插件，避免空数组特征
  try {
    var fakeNames = [
      ['PDF Viewer', 'internal-pdf-viewer'],
      ['Chrome PDF Viewer', 'internal-pdf-viewer'],
      ['Chromium PDF Viewer', 'internal-pdf-viewer'],
      ['Microsoft Edge PDF Viewer', 'internal-pdf-viewer'],
      ['WebKit built-in PDF', 'internal-pdf-viewer']
    ];
    Object.defineProperty(Navigator.prototype, 'plugins', {
      get: function(){
        var out = fakeNames.map(function(p){
          return { name: p[0], filename: p[1], description: 'Portable Document Format', length: 1 };
        });
        out.item = function(i){ return out[i] || null; };
        out.namedItem = function(n){ for (var i=0;i<out.length;i++) if (out[i].name===n) return out[i]; return null; };
        out.refresh = function(){};
        return out;
      },
      configurable: true
    });
    Object.defineProperty(Navigator.prototype, 'mimeTypes', {
      get: function(){
        var mt = [{ type: 'application/pdf', description: 'Portable Document Format', suffixes: 'pdf' }];
        mt.item = function(i){ return mt[i] || null; };
        mt.namedItem = function(t){ return mt[0].type === t ? mt[0] : null; };
        return mt;
      },
      configurable: true
    });
  } catch(e){}

  // 3) navigator.languages -> 中英常见组合（默认可能为单元素或空）
  try {
    Object.defineProperty(Navigator.prototype, 'languages', {
      get: function(){ return ['zh-CN', 'zh', 'en-US', 'en']; }, configurable: true
    });
  } catch(e){}

  // 4) window.chrome 兜底成对象，并补 runtime / loadTimes / csi
  try {
    if (!window.chrome) window.chrome = {};
    if (!window.chrome.runtime) {
      window.chrome.runtime = {
        connect: function(){ return { onMessage: { addListener: function(){} }, postMessage: function(){}, disconnect: function(){} }; },
        sendMessage: function(){},
        onConnect: { addListener: function(){} },
        onMessage: { addListener: function(){} },
        OnInstalledReason: {},
        PlatformOs: {}
      };
    }
    if (!window.chrome.loadTimes) window.chrome.loadTimes = function(){ return { firstPaintTime: 0 }; };
    if (!window.chrome.csi) window.chrome.csi = function(){ return {}; };
  } catch(e){}

  // 5) Notification 权限：headless Chrome 这里返回 'denied'，正常 Chrome 返回 'default'/prompt
  try {
    if (navigator.permissions && navigator.permissions.query) {
      var origQuery = navigator.permissions.query.bind(navigator.permissions);
      navigator.permissions.query = function(p){
        if (p && p.name === 'notifications') {
          return Promise.resolve({ state: (window.Notification && window.Notification.permission) || 'prompt' });
        }
        return origQuery(p);
      };
    }
  } catch(e){}

  // 6) WebGL renderer / vendor：Qt 默认会暴露 'Google Inc. (Intel)' + 'ANGLE (Intel ...)'，
  //    同时 SwiftShader 也是机器人特征。统一伪装成常见 Intel 集显字符串。
  try {
    var spoof = function(getParameter){
      return function(p){
        // UNMASKED_VENDOR_WEBGL = 0x9245, UNMASKED_RENDERER_WEBGL = 0x9246
        if (p === 0x9245) return 'Intel Inc.';
        if (p === 0x9246) return 'Intel Iris OpenGL Engine';
        return getParameter.call(this, p);
      };
    };
    if (typeof WebGLRenderingContext !== 'undefined' && WebGLRenderingContext.prototype.getParameter) {
      WebGLRenderingContext.prototype.getParameter = spoof(WebGLRenderingContext.prototype.getParameter);
    }
    if (typeof WebGL2RenderingContext !== 'undefined' && WebGL2RenderingContext.prototype.getParameter) {
      WebGL2RenderingContext.prototype.getParameter = spoof(WebGL2RenderingContext.prototype.getParameter);
    }
  } catch(e){}

  // 7) hardwareConcurrency / deviceMemory 兜底成常见桌面值（默认很多 QtWebEngine 偏低）
  try {
    if ((navigator.hardwareConcurrency || 0) < 4) {
      Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', { get: function(){ return 8; }, configurable: true });
    }
  } catch(e){}
  try {
    if (!('deviceMemory' in navigator) || (navigator.deviceMemory || 0) < 4) {
      Object.defineProperty(Navigator.prototype, 'deviceMemory', { get: function(){ return 8; }, configurable: true });
    }
  } catch(e){}

  // 8) navigator.platform：保险地告诉站点这是桌面 Windows
  try {
    if (!navigator.platform || /linux|x86_64|qt/i.test(navigator.platform)) {
      Object.defineProperty(Navigator.prototype, 'platform', { get: function(){ return 'Win32'; }, configurable: true });
    }
  } catch(e){}

  // 已撤销项（实测被 WB 反爬识破，会触发「Подозрительная активность」拦截页）：
  //   - navigator.userAgentData 注入：UA 字符串 vs userAgentData.brands 容易对不上 → 被打成模拟器
  //   - Date.prototype.getTimezoneOffset 替换：方法被换是经典 stealth 痕迹
  //   - Intl.DateTimeFormat 替换：同上，且 resolvedOptions 任何不一致都暴露
  //   - WebGL UNMASKED_RENDERER/VENDOR 伪装：与画布指纹交叉校验时易暴露
  // 留下这些「不会与 IP/系统时区交叉冲突」的基础项就够了：
  //   webdriver / plugins / languages / window.chrome / platform / hardwareConcurrency / deviceMemory
})();
"""


def _apply_wb_webengine_anti_fingerprint(profile) -> None:
    """在 profile 的脚本集合里注入反指纹脚本（DocumentCreation + MainWorld）。

    实测：开了这套 stealth 注入后 WB 自家反爬会反向识破（「Подозрительная активность」
    倒计时拦截页），原因是任何 Object.defineProperty 重写、navigator.* 属性 configurable=true
    本身就是 stealth 痕迹。改为默认 **不注入**，仅在显式设置 WB_STEALTH=1 时打开
    —— 给那些需要伪装中文 Chrome 才能正常浏览的站（如部分淘宝路径）留个开关。
    无论开关如何，UA / Accept-Language 的清理仍生效。

    始终先把旧版同名脚本删掉，避免两次启动时叠加注入。"""
    if profile is None or QWebEngineScript is None:
        return
    try:
        scripts = profile.scripts()
    except Exception:
        return
    if scripts is None:
        return
    name = "wb_anti_fingerprint"
    # 旧版可能已经把脚本写到 profile 的持久化脚本表里；每次启动都先清掉，避免叠加
    try:
        for old in list(scripts.find(name)):
            scripts.remove(old)
    except Exception:
        pass
    enable = (os.environ.get("WB_STEALTH") or "").strip().lower() in ("1", "true", "yes", "on")
    if not enable:
        return
    try:
        sc = QWebEngineScript()
        sc.setName(name)
        sc.setSourceCode(_WB_ANTI_FINGERPRINT_JS)
        sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        sc.setRunsOnSubFrames(True)
        sc.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        scripts.insert(sc)
        _desktop_log("[anti-fp] stealth script injected (WB_STEALTH=1)")
    except Exception as e:
        _desktop_log(f"[anti-fp] insert script failed: {e!r}")


def _create_wb_profile():
    """创建 WB 专用 Profile，Cookie 持久化。"""
    if QWebEngineProfile is None:
        return None
    profile = QWebEngineProfile("WB_Seller", None)
    storage_base = _wb_storage_dir()
    try:
        os.makedirs(storage_base, exist_ok=True)
    except Exception:
        storage_base = None
    if storage_base:
        profile.setPersistentStoragePath(os.path.join(storage_base, "storage"))
        profile.setCachePath(os.path.join(storage_base, "cache"))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    _apply_wb_webengine_media_settings(profile)
    _apply_wb_webengine_desktop_user_agent(profile)
    _apply_wb_webengine_anti_fingerprint(profile)
    return profile


def _ensure_default_webengine_profile_storage() -> None:
    """
    Web 管理页（localhost）使用 defaultProfile；若 defaultProfile 的存储路径不可写，
    IndexedDB/Quota 相关功能会报错并退化为内存存储。
    """
    if QWebEngineProfile is None:
        return
    try:
        prof = QWebEngineProfile.defaultProfile()
    except Exception:
        return
    storage_base = _wb_storage_dir()
    try:
        os.makedirs(storage_base, exist_ok=True)
    except Exception:
        return
    try:
        prof.setPersistentStoragePath(os.path.join(storage_base, "admin_storage"))
        prof.setCachePath(os.path.join(storage_base, "admin_cache"))
        prof.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        prof.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    except Exception:
        pass
    # defaultProfile 也打开视频/媒体相关全部开关：web 管理页和新开的浏览器 tab 都共用这一份
    _apply_wb_webengine_media_settings(prof)
    # 反指纹：抹掉 navigator.webdriver、补 navigator.plugins、修正 window.chrome、
    # 伪装 WebGL 等。新开 tab 浏览淘宝/京东/阿里系站点时不再被立刻判机器人。
    _apply_wb_webengine_desktop_user_agent(prof)
    _apply_wb_webengine_anti_fingerprint(prof)


_WEB_ADMIN_DOWNLOAD_CONNECTED = False


def _web_admin_download_base_dir() -> str:
    """与 api_server 内衣导出默认目录一致（可用环境变量 WB_LINGERIE_EXPORT_DIR）。"""
    env = (os.environ.get("WB_LINGERIE_EXPORT_DIR") or "").strip()
    if env:
        return env
    home = os.path.expanduser("~")
    doc_root = os.path.join(home, "Documents")
    doc = os.path.join(doc_root, "WB采集台导出")
    dl = os.path.join(home, "Downloads", "WB采集台导出")
    return doc if os.path.isdir(doc_root) else dl


def _on_admin_web_download_requested(download) -> None:
    """Qt WebEngine 内嵌页触发下载时保存到固定目录并提示路径。"""
    if download is None:
        return
    try:
        base = _web_admin_download_base_dir()
        os.makedirs(base, exist_ok=True)
        fn = "download.bin"
        try:
            sf = download.suggestedFileName()
            if sf:
                fn = str(sf).strip() or fn
        except Exception:
            pass
        root, ext = os.path.splitext(fn)
        cand = fn
        n = 0
        while os.path.exists(os.path.join(base, cand)):
            n += 1
            cand = f"{root}_{n}{ext}" if ext else f"{fn}_{n}"
        try:
            download.setDownloadDirectory(base)
            download.setDownloadFileName(cand)
        except Exception:
            return
        full = os.path.join(base, cand)
        _desktop_log(f"[web-admin] WebEngine 下载保存: {full}")

        def _done() -> None:
            try:
                box = QMessageBox()
                box.setIcon(QMessageBox.Icon.Information)
                box.setWindowTitle("下载完成")
                box.setText(f"文件已保存到：\n{full}")
                box.exec()
            except Exception:
                pass

        try:
            download.finished.connect(_done)
        except Exception:
            pass
        download.accept()
    except Exception as e:
        _desktop_log(f"[web-admin] downloadRequested 处理失败: {e}")


def _ensure_admin_profile_download_handler(profile) -> None:
    global _WEB_ADMIN_DOWNLOAD_CONNECTED
    if profile is None or QWebEngineProfile is None:
        return
    if _WEB_ADMIN_DOWNLOAD_CONNECTED:
        return
    try:
        profile.downloadRequested.connect(_on_admin_web_download_requested)
        _WEB_ADMIN_DOWNLOAD_CONNECTED = True
        _desktop_log("[web-admin] 已绑定 WebEngine downloadRequested → WB采集台导出 目录")
    except Exception as e:
        _desktop_log(f"[web-admin] downloadRequested 绑定失败: {e}")


def _translate_webengine_context_menu_to_zh(menu: QMenu | None) -> None:
    """把 QtWebEngine 默认英文右键菜单翻译为中文，保留原有动作与快捷键。"""
    if menu is None:
        return
    mapping = {
        # 主导航
        "Back": "后退",
        "Forward": "前进",
        "Reload": "刷新",
        "Stop": "停止",
        # 整页
        "Save page": "保存网页",
        "Save Page": "保存网页",
        # 链接相关
        "Open link in new tab": "在新标签页打开链接",
        "Open link in new window": "在新窗口打开链接",
        "Open link in new background tab": "在后台新标签页打开链接",
        "Copy link address": "复制链接地址",
        "Copy Link Address": "复制链接地址",
        "Save link": "保存链接",
        "Save Link": "保存链接",
        # 图片
        "Copy image": "复制图片",
        "Copy Image": "复制图片",
        "Copy image address": "复制图片地址",
        "Copy Image Address": "复制图片地址",
        "Save image": "保存图片",
        "Save Image": "保存图片",
        # 文本编辑（在可编辑区/已选中文本上）
        "Cut": "剪切",
        "Copy": "复制",
        "Paste": "粘贴",
        "Paste and match style": "粘贴为纯文本",
        "Undo": "撤销",
        "Redo": "重做",
        "Select all": "全选",
        "Select All": "全选",
        # 媒体
        "Loop": "循环播放",
        "Show controls": "显示控件",
        "Mute": "静音",
        "Unmute": "取消静音",
        "Toggle Play/Pause": "播放/暂停",
        "Play": "播放",
        "Pause": "暂停",
        "Picture-in-picture": "画中画",
        # 拼写检查（编辑区）
        "Add to dictionary": "添加到词典",
        "No suggestions": "无候选词",
        # 开发者
        "Inspect": "检查",
        "Inspect element": "检查元素",
        "View page source": "查看网页源代码",
        "View source": "查看源代码",
        # 全屏
        "Exit full screen mode": "退出全屏模式",
        "Exit Full Screen": "退出全屏",
    }
    try:
        acts = menu.actions() or []
    except Exception:
        acts = []
    for act in acts:
        if act is None:
            continue
        try:
            if act.isSeparator():
                continue
        except Exception:
            pass
        try:
            raw = str(act.text() or "")
        except Exception:
            raw = ""
        if not raw:
            continue
        key = raw.replace("&", "").strip()
        try:
            key = re.sub(r"\t.*$", "", key).strip()
        except Exception:
            pass
        zh = mapping.get(key)
        if zh:
            try:
                act.setText(zh)
            except Exception:
                pass


# 终极右键菜单中文化：QApplication 全局事件过滤器。
# 所有 QMenu 在 popup() / show() 时都会经过 QApplication 的事件分发，filter 拦下来翻一遍。
# 这是 Qt 事件分发的最底层挂钩点，比 view.contextMenuEvent / page.createStandardContextMenu
# 都更难被 Qt 内部绕过——只要 menu 是 QMenu，它显示前一定经过这里。
_WB_CTXMENU_FILTER_INSTANCE = None


class _WbContextMenuTranslateFilter(QObject):
    def eventFilter(self, obj, event):
        try:
            from PyQt6.QtCore import QEvent
            et = event.type()
            # ChildAdded / Show / Polish 都是菜单内部 action 准备好之后的时机；任一命中都翻一次。
            # 翻译函数对 key 不在 mapping 里的项是 no-op，重复多次也安全。
            if et in (QEvent.Type.Show, QEvent.Type.Polish, QEvent.Type.ShowToParent):
                if isinstance(obj, QMenu):
                    _translate_webengine_context_menu_to_zh(obj)
                    # 子菜单也顺带翻译
                    try:
                        for act in obj.actions() or []:
                            sub = act.menu()
                            if sub is not None:
                                _translate_webengine_context_menu_to_zh(sub)
                    except Exception:
                        pass
        except Exception:
            pass
        return False  # 不消费事件，继续传递


def _wb_install_global_context_menu_translator(app) -> None:
    """在 QApplication 上装一次全局菜单翻译过滤器。重复调用安全。"""
    global _WB_CTXMENU_FILTER_INSTANCE
    if _WB_CTXMENU_FILTER_INSTANCE is not None:
        return
    if app is None:
        return
    inst = _WbContextMenuTranslateFilter(app)
    try:
        app.installEventFilter(inst)
        _WB_CTXMENU_FILTER_INSTANCE = inst
        try:
            _desktop_log("[ctxmenu] 全局右键菜单中文化过滤器已安装")
        except Exception:
            pass
    except Exception as e:
        try:
            _desktop_log(f"[ctxmenu] installEventFilter 失败: {e!r}")
        except Exception:
            pass


if QWebEnginePage is not None:

    class _WbWebEnginePage(QWebEnginePage):
        """
        acceptNavigationRequest：中文 search.aspx 译俄路径——拦主框架含中文的 search，译成俄文后再 setUrl。
        newWindowRequested：内嵌 WebView 没有多 tab；任何 target=_blank / window.open / 中键点击
        默认会被 Qt 丢弃（淘宝、京东、Wildberries 商品卡片等点击表现为「点了没反应」）。
        这里把新窗口请求落到当前 WebView 内打开，可用顶部「上一页」回到来源页。
        """

        def __init__(self, profile, view, host=None):
            super().__init__(profile, view)
            self._wb_host = host
            self._wb_zh_allow_next_search_nav = False
            try:
                self.newWindowRequested.connect(self._wb_on_new_window_requested)
            except Exception:
                pass

        def _wb_on_new_window_requested(self, req) -> None:
            # 优先在主窗口里新开一个浏览器标签页（淘宝、WB 等 target=_blank 商品卡的常见跳法）
            host = self._wb_host
            if host is not None and callable(getattr(host, "_make_browser_tab", None)):
                try:
                    u = req.requestedUrl().toString()
                    if u:
                        host._make_browser_tab(u, focus=True)
                        try:
                            req.accept()
                        except Exception:
                            pass
                        return
                except Exception:
                    pass
            # 没有 host / _make_browser_tab 不可用时退化：原 view 内打开 → 系统浏览器
            try:
                req.openIn(self)
                return
            except Exception:
                pass
            try:
                u = req.requestedUrl()
                QDesktopServices.openUrl(u)
            except Exception:
                pass

        def acceptNavigationRequest(self, url, typ, isMainFrame):
            try:
                if self._wb_zh_allow_next_search_nav:
                    self._wb_zh_allow_next_search_nav = False
                    return super().acceptNavigationRequest(url, typ, isMainFrame)
            except Exception:
                pass
            try:
                host = self._wb_host
                if (
                    host is not None
                    and isMainFrame
                    and callable(getattr(host, "_wb_zh_should_intercept_wb_search_url", None))
                    and host._wb_zh_should_intercept_wb_search_url(url.toString())
                ):
                    if callable(getattr(host, "_wb_zh_on_search_navigation_blocked", None)):
                        host._wb_zh_on_search_navigation_blocked(url.toString())
                    return False
            except Exception:
                pass
            return super().acceptNavigationRequest(url, typ, isMainFrame)

        def createStandardContextMenu(self):
            """Qt 6 中 view 默认调 page.createStandardContextMenu() 取菜单后再 exec —— 在这里
            就地把菜单项翻译成中文，view 不需要任何改动就能拿到中文菜单。"""
            menu = super().createStandardContextMenu()
            try:
                _translate_webengine_context_menu_to_zh(menu)
            except Exception:
                pass
            return menu

        def contextMenuEvent(self, event) -> None:
            # Qt 6 的 QWebEngineView 已不再走 QWebEnginePage.contextMenuEvent —— 留作向后兼容钩子。
            menu = None
            try:
                menu = self.createStandardContextMenu()
            except Exception:
                menu = None
            if menu is None:
                return
            try:
                menu.exec(event.globalPos())
            except Exception:
                try:
                    menu.exec()
                except Exception:
                    pass

    class _WbSearchCollectSignals(QObject):
        """
        采集 nmID 的后台线程必须通过此信号把结果投递到主线程。
        禁止在子线程里 QTimer.singleShot —— 回调可能永远不执行，界面会卡在「采集中…」。
        """

        batch_finished = pyqtSignal(object)  # dict：results、hist_entries、log_lines、run_id、dberr 等
        log_line = pyqtSignal(str)  # 采集日志（子线程 → 主线程）
        running_rows_changed = pyqtSignal(list)  # 本批任务行状态（仅一条「采集中」，其余「等待」或「已完成」）


    class WbGenericAsyncWorker(QObject):
        """通用后台任务：将阻塞函数移至子线程，通过信号返回结果。"""
        finished = pyqtSignal(object)

        def __init__(self, target_func, *args, **kwargs):
            super().__init__()
            self.target_func = target_func
            self.args = args
            self.kwargs = kwargs

        def run(self):
            try:
                res = self.target_func(*self.args, **self.kwargs)
                self.finished.emit(res)
            except Exception as e:
                _desktop_log(f"[async-worker] error: {e!r}")
                self.finished.emit(None)


    def run_in_background(func, on_done=None, args=None, kwargs=None):
        """工具函数：快速拉起后台线程运行功能块。"""
        worker = WbGenericAsyncWorker(func, *(args or []), **(kwargs or {}))
        if on_done:
            worker.finished.connect(on_done)
        # 持久化引用防止 GC
        t = threading.Thread(target=worker.run, daemon=True)
        t._worker_ref = worker  # type: ignore[attr-defined]
        t.start()
        return t


    class _WbWebAdminEnginePage(QWebEnginePage):
        """
        内嵌本机 wbweb：商品标题等为 wildberries 外链且 target=_blank；
        Qt WebEngine 常无法像 Chrome 一样打开，改由系统默认浏览器打开。
        """

        def __init__(self, profile, view):
            super().__init__(profile, view)
            try:
                self.newWindowRequested.connect(self._wb_admin_on_new_window_requested)
            except Exception:
                pass

        @staticmethod
        def _wb_admin_url_open_in_system_browser(qurl) -> bool:
            try:
                us = qurl.toString() if qurl is not None else ""
                h = (urlparse(us).hostname or "").lower()
                return bool(h) and "wildberries" in h
            except Exception:
                return False

        def _wb_admin_on_new_window_requested(self, req) -> None:
            try:
                u = req.requestedUrl()
            except Exception:
                return
            if self._wb_admin_url_open_in_system_browser(u):
                try:
                    QDesktopServices.openUrl(u)
                except Exception:
                    pass
                return
            try:
                req.openIn(self)
            except Exception:
                try:
                    QDesktopServices.openUrl(u)
                except Exception:
                    pass

        def acceptNavigationRequest(self, url, typ, isMainFrame):
            try:
                if isMainFrame and self._wb_admin_url_open_in_system_browser(url):
                    try:
                        QDesktopServices.openUrl(url)
                    except Exception:
                        pass
                    return False
            except Exception:
                pass
            return super().acceptNavigationRequest(url, typ, isMainFrame)

        def createStandardContextMenu(self):
            """同 _WbWebEnginePage：Qt 6 view 默认调本方法，这里就地翻译为中文。"""
            menu = super().createStandardContextMenu()
            try:
                _translate_webengine_context_menu_to_zh(menu)
            except Exception:
                pass
            return menu

        def contextMenuEvent(self, event) -> None:
            # Qt 5 兼容路径；Qt 6 view 默认走 createStandardContextMenu 而不到这里。
            menu = None
            try:
                menu = self.createStandardContextMenu()
            except Exception:
                menu = None
            if menu is None:
                return
            try:
                menu.exec(event.globalPos())
            except Exception:
                try:
                    menu.exec()
                except Exception:
                    pass

    class _WbZhContextMenuView(QWebEngineView):
        """强制中文右键菜单的 QWebEngineView 子类。
        Qt 6 view 默认 contextMenuEvent 调 page.createStandardContextMenu() 后立即 popup，
        中间没有任何用户钩子；如果 page 端 override createStandardContextMenu 在某些 PyQt6
        小版本上不被覆盖（observed in 用户环境），翻译就生效不了。这里直接 override view 的
        contextMenuEvent —— Qt 必走 view 的虚函数，子类版本 100% 跑得到。"""

        def contextMenuEvent(self, event):  # type: ignore[override]
            page = self.page()
            menu = None
            if page is not None:
                try:
                    menu = page.createStandardContextMenu()
                except Exception:
                    menu = None
            if menu is None:
                # 异常兜底：菜单拿不到就走父类默认行为
                super().contextMenuEvent(event)
                return
            try:
                _translate_webengine_context_menu_to_zh(menu)
                # 子菜单也翻译（如「Open link in...」展开后的子项）
                for act in menu.actions() or []:
                    try:
                        sub = act.menu()
                    except Exception:
                        sub = None
                    if sub is not None:
                        _translate_webengine_context_menu_to_zh(sub)
            except Exception:
                pass
            try:
                from PyQt6.QtCore import QObject as _QObj
                menu.aboutToHide.connect(menu.deleteLater)
            except Exception:
                pass
            try:
                menu.popup(event.globalPos())
            except Exception:
                try:
                    menu.exec(event.globalPos())
                except Exception:
                    pass
            try:
                event.accept()
            except Exception:
                pass

else:
    _WbWebEnginePage = None  # type: ignore[misc, assignment]
    _WbWebAdminEnginePage = None  # type: ignore[misc, assignment]
    _WbZhContextMenuView = None  # type: ignore[misc, assignment]


class _WbSearchCollectSignals(QObject):
    """
    采集 nmID 的后台线程必须通过此信号把结果投递到主线程。
    禁止在子线程里 QTimer.singleShot —— 回调可能永远不执行，界面会卡在「采集中…」。
    """

    batch_finished = pyqtSignal(object)  # dict：results、hist_entries、log_lines、run_id、dberr 等
    log_line = pyqtSignal(str)  # 采集日志（子线程 → 主线程）
    running_rows_changed = pyqtSignal(list)  # 本批任务行状态（仅一条「采集中」，其余「等待」或「已完成」）


def _load_desktop_auth_session_token() -> str:
    if not os.path.isfile(_DESKTOP_AUTH_SESSION_JSON):
        return ""
    try:
        with open(_DESKTOP_AUTH_SESSION_JSON, "r", encoding="utf-8") as f:
            d = json.load(f)
        t = str((d or {}).get("session_token") or "").strip()
        return t
    except Exception:
        return ""


def _save_desktop_auth_session_token(token: str) -> bool:
    t = (token or "").strip()
    if not t:
        return _clear_desktop_auth_session_token()
    try:
        with open(_DESKTOP_AUTH_SESSION_JSON, "w", encoding="utf-8") as f:
            json.dump({"session_token": t}, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def _clear_desktop_auth_session_token() -> bool:
    try:
        if os.path.isfile(_DESKTOP_AUTH_SESSION_JSON):
            os.remove(_DESKTOP_AUTH_SESSION_JSON)
        return True
    except Exception:
        return False


def _sync_login_user_to_wb_config(user: dict | None) -> None:
    cfg_path = os.path.join(_WB_DIR, "wb_config.json")
    cfg = load_config()
    if not isinstance(cfg, dict):
        cfg = {}
    if not isinstance(user, dict):
        cfg.pop("wb_sync_user_id", None)
        cfg.pop("wb_sync_username", None)
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return
    try:
        uid = int(user.get("id"))
    except (TypeError, ValueError):
        return
    uname = str(user.get("username") or "").strip()
    cfg["wb_sync_user_id"] = uid
    if uname:
        cfg["wb_sync_username"] = uname
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class DesktopAuthDialog(QDialog):
    """桌面端登录/注册：与 Web 共用 wb_auth_db 逻辑与数据表。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("客来满跨境电商浏览器 - 账号登录")
        self.setModal(True)
        self.resize(440, 320)
        self.user = None
        self.session_token = None

        root = QVBoxLayout(self)
        tips = QLabel("请先登录 WB 采集台账号（与 Web 端同一账号体系）。")
        tips.setStyleSheet("color:#666;")
        root.addWidget(tips)

        tabs = QTabWidget()
        root.addWidget(tabs, 1)

        # 登录页
        login_page = QWidget()
        fl = QFormLayout(login_page)
        self._login_username = QLineEdit()
        self._login_username.setPlaceholderText("用户名")
        self._login_password = QLineEdit()
        self._login_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._login_password.setPlaceholderText("密码")
        fl.addRow("用户名", self._login_username)
        fl.addRow("密码", self._login_password)
        self._login_msg = QLabel("")
        self._login_msg.setStyleSheet("color:#c62828;")
        self._login_msg.setWordWrap(True)
        fl.addRow("", self._login_msg)
        btn_login = QPushButton("登录")
        btn_login.setProperty("primary", True)
        btn_login.clicked.connect(self._do_login)
        fl.addRow("", btn_login)
        tabs.addTab(login_page, "登录")

        # 注册页
        reg_page = QWidget()
        fr = QFormLayout(reg_page)
        self._reg_username = QLineEdit()
        self._reg_username.setPlaceholderText("3-32 位：字母/数字/下划线/中文")
        self._reg_password = QLineEdit()
        self._reg_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._reg_password2 = QLineEdit()
        self._reg_password2.setEchoMode(QLineEdit.EchoMode.Password)
        self._reg_email = QLineEdit()
        self._reg_display = QLineEdit()
        fr.addRow("用户名", self._reg_username)
        fr.addRow("密码", self._reg_password)
        fr.addRow("确认密码", self._reg_password2)
        fr.addRow("邮箱", self._reg_email)
        fr.addRow("昵称", self._reg_display)
        self._reg_msg = QLabel("")
        self._reg_msg.setStyleSheet("color:#c62828;")
        self._reg_msg.setWordWrap(True)
        fr.addRow("", self._reg_msg)
        btn_reg = QPushButton("注册")
        btn_reg.setProperty("primary", True)
        btn_reg.clicked.connect(self._do_register)
        fr.addRow("", btn_reg)
        tabs.addTab(reg_page, "注册")

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._login_username.returnPressed.connect(self._do_login)
        self._login_password.returnPressed.connect(self._do_login)

    def _do_login(self):
        u = (self._login_username.text() or "").strip()
        p = self._login_password.text() or ""
        self._login_msg.setStyleSheet("color:#1a73e8;")
        self._login_msg.setText("正在登录...")
        self.setEnabled(False)

        def _on_done(res: object):
            self.setEnabled(True)
            if not isinstance(res, tuple) or len(res) != 4:
                self._login_msg.setStyleSheet("color:#c62828;")
                self._login_msg.setText("登录异常")
                return
            ok, msg, user, token = res
            if not ok or not isinstance(user, dict) or not token:
                self._login_msg.setStyleSheet("color:#c62828;")
                self._login_msg.setText(msg or "登录失败")
                return
            self.user = user
            self.session_token = str(token)
            self.accept()

        run_in_background(login_user, on_done=_on_done, args=(u, p))

    def _do_register(self):
        u = (self._reg_username.text() or "").strip()
        p1 = self._reg_password.text() or ""
        p2 = self._reg_password2.text() or ""
        if p1 != p2:
            self._reg_msg.setText("两次密码不一致")
            return
        email = (self._reg_email.text() or "").strip() or None
        dn = (self._reg_display.text() or "").strip() or None

        self._reg_msg.setStyleSheet("color:#1a73e8;")
        self._reg_msg.setText("正在提交注册...")
        self.setEnabled(False)

        def _on_done(res: object):
            self.setEnabled(True)
            if not isinstance(res, tuple) or len(res) != 3:
                self._reg_msg.setStyleSheet("color:#c62828;")
                self._reg_msg.setText("注册异常")
                return
            ok, msg, _uid = res
            if not ok:
                self._reg_msg.setStyleSheet("color:#c62828;")
                self._reg_msg.setText(msg or "注册失败")
                return
            self._reg_msg.setStyleSheet("color:#2e7d32;")
            self._reg_msg.setText("注册成功，请使用新账号登录")
            self._login_username.setText(u)
            self._login_password.setText("")

        run_in_background(register_user, on_done=_on_done, args=(u, p1), kwargs={"email": email, "display_name": dn})


class WBBrowserWindow(QMainWindow):
    """WB 主窗口：左侧边栏菜单 + 右侧内容（采集管理、本机 Web 等）。"""

    def __init__(self, auth_user: dict | None = None, auth_token: str | None = None):
        super().__init__()
        self.setMinimumSize(900, 700)
        self.resize(1100, 800)
        self._auth_user = auth_user if isinstance(auth_user, dict) else None
        self._auth_session_token = (auth_token or "").strip() or None
        self._wb_detail_test_pending_nm = None
        self._wb_detail_nm_queue = []  # 同款全部 SKU 时待拉取的 nmID 队列
        self._wb_detail_primary_root = None  # 首条 nm 的 imt_id（存 root_id），用于过滤 colors 里误带的邻近款
        self._wb_detail_pending_discover_after_home = False  # 首页加载后做「首包 + card.json 发现同款」
        # 商详「特征/参数」表采集（仅 card.json HTTP，见 ui.specs_extract_controller）
        self._specs_controller = WbSpecsExtractController(self)
        self._wb_cookie_sync_busy = False
        # 内嵌 cookieStore.cookieAdded 累积（与 loadAllCookies 互补，见 wb_embed_cookie）
        self._wb_session_cookie_by_name: dict[str, str] = {}
        self._web_translate_busy = False
        self._wb_product_overlay_busy = False
        self._wb_product_overlay_timer: QTimer | None = None
        self._wb_search_collect_signals = _WbSearchCollectSignals(self)
        self._collect_log_buffer: list[str] = []
        self._collect_log_flush_timer = QTimer(self)
        self._collect_log_flush_timer.setSingleShot(True)
        self._collect_log_flush_timer.setInterval(80)
        self._collect_log_flush_timer.timeout.connect(self._flush_collect_log_buffer)
        self._wb_search_collect_signals.batch_finished.connect(
            self._on_wb_search_batch_collect_done, Qt.ConnectionType.QueuedConnection
        )
        self._wb_search_collect_signals.log_line.connect(
            self._enqueue_collect_log, Qt.ConnectionType.QueuedConnection
        )
        self._wb_search_collect_signals.running_rows_changed.connect(
            self._on_wb_search_running_rows_changed, Qt.ConnectionType.QueuedConnection
        )
        self._browser_search_queue_lock = threading.Lock()
        with self._browser_search_queue_lock:
            self._browser_search_queue: list[dict] = _load_browser_search_queue_json()
        self._browser_search_pause_requested = False
        self._browser_search_history: list[dict] = []  # 已采集完成行（界面保留）
        self._browser_search_running_rows: list[dict] | None = None  # 当前批次采集中

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ---------- 顶部导航工具栏 ----------
        # 把原左侧边栏的「采集管理 / web管理」与原 web 管理页内的「刷新 / 系统浏览器打开」合到这一行
        _wb_origin = urlparse(WB_WEB_ADMIN_LOCAL_URL)
        _wb_o = f"{_wb_origin.scheme}://{_wb_origin.netloc}/"
        nav_specs = [
            ("采集管理", "内嵌 WB、搜索与列队采集、Cookie、详情拉取", "collect", None),
            (
                "wb管理",
                f"本机 Web 采集发布（SPA {_wb_o}app/collected-products）；与网页「采集发布」一致；账号与桌面共用",
                "web",
                "collected-products.html",
            ),
        ]
        self._top_nav_meta: list[tuple[str, str | None]] = [
            (kind, html) for _, _, kind, html in nav_specs
        ]
        topbar = QWidget()
        topbar.setObjectName("wb_topbar")
        topbar.setFixedHeight(44)
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(8, 4, 8, 4)
        topbar_layout.setSpacing(6)
        self._top_nav_buttons: list[QPushButton] = []
        for idx, (name, tip, _kind, _html) in enumerate(nav_specs):
            btn = QPushButton(name)
            btn.setObjectName("wb_topnav_btn")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda _checked=False, i=idx: self._on_top_nav_clicked(i))
            topbar_layout.addWidget(btn)
            self._top_nav_buttons.append(btn)
        # 历史导航按钮
        self._topbar_back_btn = QPushButton("上一页")
        self._topbar_back_btn.setObjectName("wb_topbar_btn")
        self._topbar_back_btn.setToolTip("当前页后退（Alt+←）")
        self._topbar_back_btn.setFixedHeight(32)
        self._topbar_back_btn.clicked.connect(self._on_topbar_back_clicked)
        self._topbar_forward_btn = QPushButton("下一页")
        self._topbar_forward_btn.setObjectName("wb_topbar_btn")
        self._topbar_forward_btn.setToolTip("当前页前进（Alt+→）")
        self._topbar_forward_btn.setFixedHeight(32)
        self._topbar_forward_btn.clicked.connect(self._on_topbar_forward_clicked)
        topbar_layout.addWidget(self._topbar_back_btn)
        topbar_layout.addWidget(self._topbar_forward_btn)
        # 新建标签：仅采集管理页有 tab；切到 web 管理时按钮自动灰
        self._topbar_new_tab_btn = QPushButton("新建标签")
        self._topbar_new_tab_btn.setObjectName("wb_topbar_btn")
        self._topbar_new_tab_btn.setToolTip("在采集管理里新开一个浏览器标签页")
        self._topbar_new_tab_btn.setFixedHeight(32)
        self._topbar_new_tab_btn.clicked.connect(self._on_topbar_new_tab_clicked)
        topbar_layout.addWidget(self._topbar_new_tab_btn)
        # 顶部统一地址栏：随当前可见 WebView 同步；回车或点「打开」加载到当前 WebView
        self._top_url_edit = QLineEdit()
        self._top_url_edit.setObjectName("wb_topbar_url_edit")
        self._top_url_edit.setPlaceholderText("https://...")
        self._top_url_edit.setFixedHeight(32)
        self._top_url_edit.returnPressed.connect(self._on_topbar_url_open)
        self._top_url_edit_user_editing = False
        self._top_url_edit.textEdited.connect(lambda _t: setattr(self, "_top_url_edit_user_editing", True))
        topbar_layout.addWidget(self._top_url_edit, 1)
        self._topbar_open_url_btn = QPushButton("打开")
        self._topbar_open_url_btn.setObjectName("wb_topbar_btn")
        self._topbar_open_url_btn.setToolTip("把上面地址栏里的 URL 加载到当前页")
        self._topbar_open_url_btn.setFixedHeight(32)
        self._topbar_open_url_btn.clicked.connect(self._on_topbar_url_open)
        topbar_layout.addWidget(self._topbar_open_url_btn)
        self._topbar_refresh_btn = QPushButton("刷新")
        self._topbar_refresh_btn.setObjectName("wb_topbar_btn")
        self._topbar_refresh_btn.setToolTip("重新加载当前页（采集管理 / web 管理 都生效）")
        self._topbar_refresh_btn.setFixedHeight(32)
        self._topbar_refresh_btn.clicked.connect(self._on_topbar_refresh_clicked)
        self._topbar_open_ext_btn = QPushButton("浏览器打开")
        self._topbar_open_ext_btn.setObjectName("wb_topbar_btn")
        self._topbar_open_ext_btn.setToolTip("用系统默认浏览器打开当前 URL")
        self._topbar_open_ext_btn.setFixedHeight(32)
        self._topbar_open_ext_btn.clicked.connect(self._on_topbar_open_external_clicked)
        topbar_layout.addWidget(self._topbar_refresh_btn)
        topbar_layout.addWidget(self._topbar_open_ext_btn)
        # 收藏当前页：Chrome 风格的星标按钮，点一下就把当前可见 tab URL 加进收藏夹（账号同步）
        self._topbar_star_btn = QPushButton("★ 收藏")
        self._topbar_star_btn.setObjectName("wb_topbar_btn")
        self._topbar_star_btn.setToolTip("把当前页面加入收藏夹（按账号同步）")
        self._topbar_star_btn.setFixedHeight(32)
        self._topbar_star_btn.clicked.connect(self._on_topbar_star_clicked)
        topbar_layout.addWidget(self._topbar_star_btn)
        # 收藏夹：下拉显示账号下已存收藏，点条目跳转，底部带管理入口
        self._topbar_bookmarks_btn = QPushButton("收藏夹")
        self._topbar_bookmarks_btn.setObjectName("wb_topbar_btn")
        self._topbar_bookmarks_btn.setToolTip("打开收藏夹列表（服务端同步，跨设备共用）")
        self._topbar_bookmarks_btn.setFixedHeight(32)
        self._topbar_bookmarks_btn.clicked.connect(self._on_topbar_bookmarks_clicked)
        topbar_layout.addWidget(self._topbar_bookmarks_btn)
        # ⋮ 更多菜单：把不常用的「代理 IP / 清除缓存」收进 Chrome 风格的三点菜单。
        # 顶部条少占空间，按钮文案动态前缀（代理在用时菜单里那行带 ✓）让用户一眼能看到状态。
        self._topbar_more_btn = QPushButton("⋮")
        self._topbar_more_btn.setObjectName("wb_topbar_btn")
        self._topbar_more_btn.setToolTip("更多（代理 IP / 清除缓存）")
        self._topbar_more_btn.setFixedHeight(32)
        self._topbar_more_btn.setFixedWidth(44)
        self._topbar_more_btn.setStyleSheet(
            "font-size: 20px; font-weight: 700; padding: 0 8px 2px 8px;"
        )
        self._topbar_more_btn.clicked.connect(self._on_topbar_more_clicked)
        topbar_layout.addWidget(self._topbar_more_btn)
        main_layout.addWidget(topbar)

        # ---------- 内容区（Stacked） ----------
        self.content_stack = QStackedWidget()

        # 页 0：采集管理（地址栏 + WebView + 列队采集）
        browser_page = QWidget()
        browser_layout = QVBoxLayout(browser_page)
        browser_layout.setContentsMargins(8, 8, 8, 8)
        # 左右分区：左侧固定功能区，右侧网页显示区自适应
        browser_splitter = QSplitter(Qt.Orientation.Horizontal)
        browser_splitter.setChildrenCollapsible(True)
        browser_splitter.setHandleWidth(6)
        self._browser_splitter = browser_splitter
        self._collect_panel_saved_width = 350
        self._collect_panel_collapsed = False

        control_panel = QWidget()
        control_panel.setObjectName("wb_browser_control_panel")
        control_panel.setMinimumWidth(280)
        control_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        control_layout = QVBoxLayout(control_panel)
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(8)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("地址:"))
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://www.wildberries.ru/")
        # 地址栏默认打开主页，不再使用 config 的 seller_base_url
        self.url_edit.setText(DEFAULT_WB_SELLER_URL)
        self.url_edit.returnPressed.connect(self._go_url)
        bar.addWidget(self.url_edit, 1)
        btn_go = QPushButton("打开")
        btn_go.clicked.connect(self._go_url)
        bar.addWidget(btn_go)
        self._btn_collect_panel_collapse_right = QPushButton(">")
        self._btn_collect_panel_collapse_right.setObjectName("wb_collect_panel_toggle_btn")
        self._btn_collect_panel_collapse_right.setFixedWidth(34)
        self._btn_collect_panel_collapse_right.setToolTip("收起采集功能区，网页区全宽")
        self._btn_collect_panel_collapse_right.clicked.connect(self._collapse_collect_control_panel)
        bar.addWidget(self._btn_collect_panel_collapse_right)
        self.token_label = QLabel("API Token: 未加载")
        self.token_label.setStyleSheet("color: #666; font-size: 12px;")
        control_layout.addLayout(bar)
        # Token 已配置时不需要显示：默认隐藏且不占位（保留对象供逻辑更新）
        self.token_label.hide()

        # 菜单俄→中、中文搜索词→俄文 URL（各独立开关）
        bar_translate_menu = QHBoxLayout()
        self.menu_translate_btn = QPushButton("菜单翻译")
        self.menu_translate_btn.setToolTip(
            "点击一次：翻译当前页已可见的顶部 diamonds、汉堡与侧栏菜单（俄→中，库缓存 + DeepSeek）。"
        )
        self.zh_to_ru_search_checkbox = QCheckBox("汉转俄搜索")
        self.zh_to_ru_search_checkbox.setToolTip(
            "当 search.aspx 的搜索词含中文时：DeepSeek 译为俄文后写入地址栏并打开；"
            "站内主框架导航由 Qt 拦截中文 search URL（需密钥）。"
        )
        _tr_style = _wb_translate_checkbox_stylesheet()
        _tr_btn_style = "QPushButton { font-size: 13px; padding: 2px 10px; color: #222; }"
        self.menu_translate_btn.setStyleSheet(_tr_btn_style)
        self.zh_to_ru_search_checkbox.setStyleSheet(_tr_style)
        bar_translate_menu.addWidget(self.menu_translate_btn)
        bar_translate_menu.addWidget(self.zh_to_ru_search_checkbox)
        btn_collect_instructions = QPushButton("采集说明")
        btn_collect_instructions.setToolTip("地址栏列队采集与「单品或整店采集」的用法说明")
        btn_collect_instructions.clicked.connect(self._on_collect_instructions_clicked)
        bar_translate_menu.addWidget(btn_collect_instructions)
        bar_translate_menu.addStretch()
        control_layout.addLayout(bar_translate_menu)
        self.menu_translate_btn.clicked.connect(self._on_menu_translate_clicked)
        self.zh_to_ru_search_checkbox.toggled.connect(self._on_zh_to_ru_search_toggled)
        try:
            _zh_ru_initial = bool(get_zh_to_ru_search_enabled())
        except Exception:
            _zh_ru_initial = False
        self.zh_to_ru_search_checkbox.blockSignals(True)
        self.zh_to_ru_search_checkbox.setChecked(_zh_ru_initial)
        self.zh_to_ru_search_checkbox.blockSignals(False)

        bar_product_overlay = QHBoxLayout()
        self.product_title_translate_btn = QPushButton("标题翻译")
        self.product_title_translate_btn.setToolTip(
            "点击一次：翻译当前页已可见的列表卡/详情标题等（俄英→中，共用 wb_charc_label_zh）。"
        )
        self.detail_translate_btn = QPushButton("详情翻译")
        self.detail_translate_btn.setToolTip(
            "点击一次：翻译已打开的「Характеристики及描述」弹层内规格表与描述（需先在页面上点开该弹层）。"
        )
        self.exchange_rate_convert_checkbox = QCheckBox("汇率转换")
        self.exchange_rate_convert_checkbox.setToolTip(
            "卢布价格旁显示「约¥…」参考；优先使用 API 当日汇率（本地缓存 24h），失败则用 wb_config 的 cny_rub_rate。"
        )
        bar_product_overlay.addWidget(self.product_title_translate_btn)
        bar_product_overlay.addWidget(self.detail_translate_btn)
        bar_product_overlay.addWidget(self.exchange_rate_convert_checkbox)
        bar_product_overlay.addStretch()
        control_layout.addLayout(bar_product_overlay)
        self.product_title_translate_btn.clicked.connect(self._on_title_translate_clicked)
        self.detail_translate_btn.clicked.connect(self._on_detail_translate_clicked)
        self.exchange_rate_convert_checkbox.toggled.connect(self._on_exchange_rate_convert_toggled)
        try:
            _ex_init = bool(get_exchange_rate_convert_enabled())
        except Exception:
            _ex_init = False
        self.exchange_rate_convert_checkbox.blockSignals(True)
        self.exchange_rate_convert_checkbox.setChecked(_ex_init)
        self.exchange_rate_convert_checkbox.blockSignals(False)

        # ---------- nm / 商品详情 / 卖家整店：HTTP 拉 basket card.json 入库（整店走目录 API + 同款逻辑同关键词采集） ----------
        bar_detail = QHBoxLayout()
        self.wb_detail_test_input = QLineEdit()
        self.wb_detail_test_input.setPlaceholderText(
            "nmID 或详情链接；或卖家店铺 https://www.wildberries.ru/seller/<id>（自动识别）"
        )
        bar_detail.addWidget(self.wb_detail_test_input, 1)
        self.browser_btn_detail_test = QPushButton("单品或整店采集")
        self.browser_btn_detail_test.setProperty("primary", True)
        self.browser_btn_detail_test.setToolTip(
            "单品：拉 card.json 并入库（含同款全部 SKU）。\n"
            "整店：拉卖家目录全部页后，按关键词采集同款规则逐 nm 入库。"
        )
        self.browser_btn_detail_test.clicked.connect(self._on_wb_detail_test_clicked)
        bar_detail.addWidget(self.browser_btn_detail_test)
        control_layout.addLayout(bar_detail)

        bar_cookie = QHBoxLayout()
        btn_sync_cookie = QPushButton("同步Cookie")
        btn_sync_cookie.setToolTip(
            "从内嵌 Qt WebEngine 读取 Cookie：CookieStore（loadAllCookies）+ 当前页 document.cookie 合并，"
            "写入 Python 运行时；约 6 秒后弹窗展示。关闭窗口后试拉 v4/list。"
        )
        btn_sync_cookie.clicked.connect(self._on_sync_wb_cookie_clicked)
        bar_cookie.addWidget(btn_sync_cookie)
        btn_import_cookie = QPushButton("导入Cookie")
        btn_import_cookie.setToolTip(
            "手动粘贴浏览器里复制的 Cookie（不含「Cookie:」前缀），"
            "写入当前进程；可选同时保存到 wb_config.json。"
        )
        btn_import_cookie.clicked.connect(self._on_import_wb_cookie_clicked)
        bar_cookie.addWidget(btn_import_cookie)
        bar_cookie.addStretch()
        control_layout.addLayout(bar_cookie)

        # 搜索页 nmID 列队（v18/search catalog）
        bar_translate_top = QHBoxLayout()
        self.browser_search_btn_enqueue = QPushButton("加入列队")
        self.browser_search_btn_enqueue.setProperty("primary", True)
        self.browser_search_btn_enqueue.setToolTip(
            "将地址栏当前 WB 搜索页 URL（须含 search=）与右侧「采集页数」加入内存队列，再点「开始采集」执行。"
        )
        self.browser_search_btn_enqueue.clicked.connect(self._on_browser_search_enqueue_clicked)
        bar_translate_top.addWidget(self.browser_search_btn_enqueue)
        self.browser_search_btn_refresh_queue = QPushButton("刷新列队")
        self.browser_search_btn_refresh_queue.setToolTip(
            "从本机 8765 数据库拉取「选品市场·第三方选品」网页提交的 nm 批次，并入下方待执行列队；"
            "每次网页「加入采集列队」会在库里生成一条任务，点此手动同步。"
        )
        self.browser_search_btn_refresh_queue.clicked.connect(
            self._on_browser_search_refresh_remote_queue_clicked
        )
        bar_translate_top.addWidget(self.browser_search_btn_refresh_queue)
        bar_translate_top.addWidget(QLabel("采集"))
        self.browser_search_pages_spin = QSpinBox()
        self.browser_search_pages_spin.setRange(1, 500)
        self.browser_search_pages_spin.setValue(2)
        self.browser_search_pages_spin.setToolTip("每个队列任务要请求的 catalog 页数（v18/search 的 page 参数）")
        bar_translate_top.addWidget(self.browser_search_pages_spin)
        bar_translate_top.addWidget(QLabel("页"))
        bar_translate_top.addStretch()
        control_layout.addLayout(bar_translate_top)

        bar_translate_bottom = QHBoxLayout()
        self.browser_search_btn_start = QPushButton("开始采集")
        self.browser_search_btn_start.setObjectName("btn_primary")
        self.browser_search_btn_start.setProperty("primary", True)
        self.browser_search_btn_start.setToolTip(
            "顺序执行列队：每任务先拉列表 nmID，列内去重并与已入库比对跳过；"
            "再逐个 card 详情拉取并写入 wb_collected_products（含 imt_id）。需 Cookie。"
        )
        self.browser_search_btn_start.clicked.connect(self._on_browser_search_start_clicked)
        bar_translate_bottom.addWidget(self.browser_search_btn_start)
        self.browser_search_btn_pause = QPushButton("暂停采集")
        self.browser_search_btn_pause.setToolTip(
            "采集中：在「下一个详情 nm 或同款 nm」拉取前停住（不是等整批跑完）。"
            "停住后按钮变为「继续采集」，点此恢复。"
        )
        self.browser_search_btn_pause.clicked.connect(self._on_browser_search_pause_clicked)
        bar_translate_bottom.addWidget(self.browser_search_btn_pause)
        self.browser_search_btn_clear = QPushButton("清空列队")
        self.browser_search_btn_clear.setToolTip(
            "仅清空「待执行」列队并更新本机 browser_search_queue.json；"
            "已采集完成的行会保留在表中，且已写入数据库的批次不受影响。"
        )
        self.browser_search_btn_clear.clicked.connect(self._on_browser_search_clear_queue_clicked)
        bar_translate_bottom.addWidget(self.browser_search_btn_clear)
        bar_translate_bottom.addStretch()
        control_layout.addLayout(bar_translate_bottom)

        # 待执行任务列队展示（与内存 _browser_search_queue 同步）
        browser_queue_bar = QHBoxLayout()
        browser_queue_bar.addWidget(QLabel("任务列队"))
        self.browser_search_queue_count_label = QLabel("共 0 条")
        self.browser_search_queue_count_label.setStyleSheet("color: #666; font-size: 12px;")
        browser_queue_bar.addWidget(self.browser_search_queue_count_label)
        browser_queue_bar.addStretch()
        control_layout.addLayout(browser_queue_bar)

        self.browser_search_queue_table = QTableWidget()
        self.browser_search_queue_table.setColumnCount(6)
        self.browser_search_queue_table.setHorizontalHeaderLabels(
            ["序号", "搜索词", "采集页数", "采集数量", "地址", "状态"]
        )
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.browser_search_queue_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.browser_search_queue_table.setAlternatingRowColors(True)
        self.browser_search_queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.browser_search_queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.browser_search_queue_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.browser_search_queue_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.browser_search_queue_table.customContextMenuRequested.connect(
            self._on_browser_search_queue_context_menu
        )
        self.browser_search_queue_table.setMaximumHeight(280)
        self.browser_search_queue_table.setMinimumHeight(120)
        self.browser_search_queue_table.verticalHeader().setVisible(False)
        control_layout.addWidget(self.browser_search_queue_table, 1)

        collect_log_bar = QHBoxLayout()
        collect_log_bar.addWidget(QLabel("采集日志"))
        collect_log_bar.addStretch()
        btn_collect_log_clear = QPushButton("清空日志")
        btn_collect_log_clear.setToolTip("清空下方文本框中的日志（不影响列队与数据库）")
        btn_collect_log_clear.clicked.connect(self._clear_collect_log)
        collect_log_bar.addWidget(btn_collect_log_clear)
        btn_collect_log_copy = QPushButton("复制全部")
        btn_collect_log_copy.setToolTip("复制当前日志全文到剪贴板")
        btn_collect_log_copy.clicked.connect(self._copy_collect_log)
        collect_log_bar.addWidget(btn_collect_log_copy)
        control_layout.addLayout(collect_log_bar)
        self.collect_log_text = QTextEdit()
        self.collect_log_text.setReadOnly(True)
        self.collect_log_text.setPlaceholderText("加入列队、开始/暂停采集、列表与详情进度将记录在此…")
        self.collect_log_text.setMinimumHeight(100)
        self.collect_log_text.setMaximumHeight(220)
        self.collect_log_text.setStyleSheet(
            "QTextEdit { background: #fff; color: #222; font-family: Consolas, 'Courier New', monospace; "
            "font-size: 11px; border: 1px solid #ccc; border-radius: 4px; }"
        )
        control_layout.addWidget(self.collect_log_text, 0)

        view_inner = QWidget()
        view_inner.setMinimumWidth(0)
        view_inner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view_layout = QVBoxLayout(view_inner)
        view_layout.setContentsMargins(0, 0, 0, 0)
        view_layout.setSpacing(0)

        if QWebEngineView is not None and QWebEngineProfile is not None:
            profile = _create_wb_profile()
            if profile is None:
                profile = QWebEngineProfile.defaultProfile()
            _apply_wb_webengine_desktop_user_agent(profile)
            self._wb_profile = profile
            try:
                from PyQt6.QtNetwork import QNetworkCookie

                def _on_cs_added(c):
                    if not isinstance(c, QNetworkCookie):
                        return
                    try:
                        dom = bytes(c.domain()).decode("utf-8", errors="replace").lstrip(".").lower()
                        if dom.strip() and not cookie_domain_matches_wb(dom):
                            return
                        nm = bytes(c.name()).decode("latin-1", errors="replace")
                        val = bytes(c.value()).decode("latin-1", errors="replace")
                        if nm:
                            self._wb_session_cookie_by_name[nm] = val
                    except Exception:
                        pass

                profile.cookieStore().cookieAdded.connect(_on_cs_added)
            except Exception:
                pass
            # ---- Cookie 自动推送 Web 端 ----
            try:
                self._wb_cookie_pushed_meta = (None, None)
                self._wb_cookie_auto_push_timer = QTimer(self)
                self._wb_cookie_auto_push_timer.setSingleShot(False)
                # 5 分钟一次：足够覆盖 _cp 等防爬键的常规刷新，不至于过度打扰浏览器
                self._wb_cookie_auto_push_timer.setInterval(5 * 60 * 1000)
                self._wb_cookie_auto_push_timer.timeout.connect(self._wb_cookie_auto_push_tick)
                self._wb_cookie_auto_push_timer.start()
                # 启动后 25 秒先推一次，给页面加载和 cookieAdded 累积留出时间
                QTimer.singleShot(25 * 1000, self._wb_cookie_auto_push_tick)
            except Exception as e:
                print(f"[WB Cookie] 自动推送 timer 启动失败: {e}", flush=True)
            # ---- 浏览器多标签 ----
            # self._browser_tabs 是 QTabWidget；self.webview 改成 @property，永远指向当前可见 tab 的 QWebEngineView。
            # 这样所有老代码继续按 self.webview 用（urlChanged/setUrl/页面 JS 注入等），新代码也能拿到当前 tab。
            self._browser_tabs = QTabWidget()
            self._browser_tabs.setObjectName("wb_browser_tabs")
            self._browser_tabs.setDocumentMode(True)
            self._browser_tabs.setMovable(True)
            self._browser_tabs.setTabsClosable(True)
            self._browser_tabs.setUsesScrollButtons(True)
            self._browser_tabs.setElideMode(Qt.TextElideMode.ElideRight)
            self._browser_tabs.tabCloseRequested.connect(self._on_browser_tab_close_requested)
            self._browser_tabs.currentChanged.connect(self._on_browser_tab_changed)
            view_layout.addWidget(self._browser_tabs, 1)

            # 首个标签：复刻原启动逻辑（含中文 search 译俄）
            _init_u = _wb_canonicalize_navigation_url(
                self.url_edit.text().strip() or DEFAULT_WB_SELLER_URL
            )
            if self._wb_zh_maybe_start_chinese_search_translate(_init_u, reason="startup"):
                self._make_browser_tab(DEFAULT_WB_SELLER_URL, focus=True)
            else:
                self.url_edit.setText(_init_u)
                self._make_browser_tab(_init_u, focus=True)
        else:
            self._browser_tabs = None
            self._wb_profile = None
            lab = QLabel("未安装 PyQt6-WebEngine，无法使用内嵌浏览器。请安装: pip install PyQt6 PyQt6-WebEngine")
            lab.setStyleSheet("color: #c00; padding: 20px;")
            view_layout.addWidget(lab, 1)

        view_panel = QWidget()
        view_panel.setMinimumWidth(0)
        view_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view_h = QHBoxLayout(view_panel)
        view_h.setContentsMargins(0, 0, 0, 0)
        view_h.setSpacing(0)
        self._browser_expand_strip = QFrame()
        self._browser_expand_strip.setObjectName("wb_browser_expand_strip")
        self._browser_expand_strip.setFixedWidth(26)
        self._browser_expand_strip.setStyleSheet(
            "#wb_browser_expand_strip { background: #ececec; border-right: 1px solid #ccc; }"
        )
        strip_l = QVBoxLayout(self._browser_expand_strip)
        strip_l.setContentsMargins(2, 8, 2, 8)
        strip_l.addStretch()
        self._btn_expand_collect_panel = QPushButton("<")
        self._btn_expand_collect_panel.setObjectName("wb_collect_panel_toggle_btn")
        self._btn_expand_collect_panel.setFixedWidth(22)
        self._btn_expand_collect_panel.setToolTip("展开采集功能区（地址栏、列队、日志等）")
        self._btn_expand_collect_panel.clicked.connect(self._expand_collect_control_panel)
        strip_l.addWidget(self._btn_expand_collect_panel)
        strip_l.addStretch()
        self._browser_expand_strip.hide()
        view_h.addWidget(self._browser_expand_strip, 0)
        view_h.addWidget(view_inner, 1)

        browser_splitter.addWidget(control_panel)
        browser_splitter.addWidget(view_panel)
        browser_splitter.setStretchFactor(0, 0)
        browser_splitter.setStretchFactor(1, 1)
        browser_splitter.setSizes([350, 10000])
        browser_layout.addWidget(browser_splitter, 1)
        self.content_stack.addWidget(browser_page)

        # 页 1：本机 Web（8765）内嵌 SPA；侧栏「web管理」进入采集发布
        self.content_stack.addWidget(self._create_web_admin_page())

        main_layout.addWidget(self.content_stack, 1)
        self._update_token_label()
        self._refresh_desktop_auth_user_info()
        self._on_top_nav_clicked(0)
        self._enable_global_text_select_and_copy(self)
        # 代理：启动时把 Qt 应用级 ApplicationProxy 应用一次（让 Python urllib / Qt 内部 HTTP 立即走代理）。
        # chromium WebEngine 已经在模块顶部通过 --proxy-server 命令行接管，这里仅补 Qt-自身网络。
        try:
            self._apply_runtime_proxy(_wb_load_proxy_config())
        except Exception as _e_p:
            _desktop_log(f"[proxy] startup apply failed: {_e_p!r}")
        # 收藏夹：启动后立刻预读本地缓存（菜单瞬开），并安排一次后台同步覆盖为服务端权威数据。
        # 等 600ms 是为了让 wbweb 子进程有时间起来；首次拉失败也无所谓，下次开菜单还会再尝试。
        try:
            self._bookmarks_cache_items = self._bookmarks_load_cache_from_disk()
        except Exception:
            self._bookmarks_cache_items = []
        QTimer.singleShot(600, self._bookmarks_async_full_refresh)

    def _zh_to_ru_search_enabled(self) -> bool:
        try:
            cb = getattr(self, "zh_to_ru_search_checkbox", None)
            return bool(cb and cb.isChecked())
        except Exception:
            return False

    def _on_menu_translate_clicked(self) -> None:
        """手动：翻译当前页可见菜单 DOM（单次）。"""
        wv = getattr(self, "webview", None)
        if not wv:
            return
        try:
            url = wv.url().toString()
        except Exception:
            return
        if not self._is_wb_domain(url):
            try:
                self.statusBar().showMessage("当前非 Wildberries 页面，无法翻译菜单", 4000)
            except Exception:
                pass
            return
        if self._web_translate_busy:
            try:
                self.statusBar().showMessage("菜单翻译进行中，请稍候", 2500)
            except Exception:
                pass
            return
        self._web_translate_busy = True
        try:
            self._apply_web_translation_for_wb_menus()
        except Exception:
            self._web_translate_busy = False

    def _on_collect_instructions_clicked(self):
        """汉转俄 + 列队采集、单品/整店采集、同步 Cookie 的简要说明。"""
        text = (
            "采集说明\n\n"
            "1. 开启「汉转俄搜索」后，在本系统内嵌的 Wildberries 网页搜索框输入中文关键字，"
            "系统会自动转换为俄语并打开对应搜索页；搜索完成后，地址栏会带上当前搜索条件链接。"
            "此时可点击「加入列队」把该条件加入任务列队；可换关键词再次搜索并重复加入列队。"
            "列队添加完毕后，点击「开始采集」，系统会按列队自动拉列表并入库（含同款扩展）。\n\n"
            "2. 「单品或整店采集」：在上方输入框填写商品详情链接或 nmID，或卖家店铺链接"
            "（https://www.wildberries.ru/seller/数字）。"
            "点击「单品或整店采集」后，系统会立即开始采集，不经过「加入列队」："
            "整店会先拉卖家目录全部分页，再按与列队相同的详情+同款规则入库；"
            "单品则直接拉 card.json 并入库（含同款全部 SKU）。\n\n"
            "3. 当出现采集日志失败时，请点击「同步Cookie」；同步成功后可重新开始采集，一般即可恢复正常。"
        )
        box = QMessageBox(self)
        box.setWindowTitle("采集说明")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def _on_zh_to_ru_search_toggled(self, checked: bool):
        en = bool(checked)
        try:
            set_zh_to_ru_search_enabled(en)
        except Exception:
            pass

    def _exchange_rate_convert_ui_enabled(self) -> bool:
        try:
            cb = getattr(self, "exchange_rate_convert_checkbox", None)
            return bool(cb and cb.isChecked())
        except Exception:
            return False

    def _on_title_translate_clicked(self) -> None:
        """手动：翻译当前页已采集到的商品标题等（单次）。"""
        wv = getattr(self, "webview", None)
        if not wv:
            return
        try:
            url = wv.url().toString()
        except Exception:
            return
        if not self._is_wb_domain(url):
            try:
                self.statusBar().showMessage("当前非 Wildberries 页面，无法翻译标题", 4000)
            except Exception:
                pass
            return
        self._wb_run_product_overlay_scan(do_title=True, do_fx=False)

    def _on_detail_translate_clicked(self) -> None:
        """手动：翻译详情弹层内规格表与描述（单次）。"""
        wv = getattr(self, "webview", None)
        if not wv:
            return
        try:
            url = wv.url().toString()
        except Exception:
            return
        if not self._is_wb_domain(url):
            try:
                self.statusBar().showMessage("当前非 Wildberries 页面，无法翻译详情", 4000)
            except Exception:
                pass
            return
        self._wb_run_details_modal_translate_once()

    def _on_exchange_rate_convert_toggled(self, checked: bool):
        try:
            set_exchange_rate_convert_enabled(bool(checked))
        except Exception:
            pass
        self._wb_schedule_fx_overlay_scan(200, followups=False)

    def _wb_schedule_fx_overlay_scan(self, delay_ms: int = 350, *, followups: bool = False) -> None:
        """勾选「汇率转换」时：页面加载/跳转后自动补扫卢布→¥（不含标题翻译）。"""
        if not getattr(self, "webview", None):
            return
        if not self._exchange_rate_convert_ui_enabled():
            return
        t = getattr(self, "_wb_product_overlay_timer", None)
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(lambda: self._wb_run_product_overlay_scan(do_title=False, do_fx=True))
            self._wb_product_overlay_timer = t
        try:
            t.stop()
        except Exception:
            pass
        base = max(120, int(delay_ms))
        t.start(base)
        if followups:
            for off in (1300, 3000, 5800, 9500):
                QTimer.singleShot(base + off, self._wb_run_product_overlay_fx_only)

    def _wb_run_product_overlay_fx_only(self) -> None:
        """列表页补扫：只打卢布→人民币，不等标题翻译、不占 _wb_product_overlay_busy。"""
        wv = getattr(self, "webview", None)
        if not wv or not self._exchange_rate_convert_ui_enabled():
            return
        try:
            url = wv.url().toString()
        except Exception:
            return
        if not self._is_wb_domain(url):
            return
        rate_fast = peek_fresh_cny_rub_rate_from_cache()
        if rate_fast is None:
            rate_fast = float(get_cny_rub_rate())
        js_fx = _wb_build_product_overlay_apply_js(
            {"titleMap": {}, "rate": rate_fast, "doTitle": False, "doFx": True}
        )
        try:
            wv.page().runJavaScript(js_fx)
        except Exception:
            pass

    def _wb_run_product_overlay_scan(self, *, do_title: bool = False, do_fx: bool | None = None) -> None:
        if getattr(self, "_wb_product_overlay_busy", False):
            return
        wv = getattr(self, "webview", None)
        if not wv:
            return
        try:
            url = wv.url().toString()
        except Exception:
            return
        if not self._is_wb_domain(url):
            return
        if do_fx is None:
            do_fx = self._exchange_rate_convert_ui_enabled()
        if not do_title and not do_fx:
            return
        self._wb_product_overlay_busy = True

        def on_collect(result):
            try:
                if isinstance(result, str):
                    try:
                        result = json.loads(result)
                    except Exception:
                        self._wb_product_overlay_busy = False
                        return
                if not isinstance(result, dict):
                    self._wb_product_overlay_busy = False
                    return
                titles = result.get("titleTexts")
                if not isinstance(titles, list):
                    titles = []
                title_list = [str(x) for x in titles if x]
                need_title_thread = bool(do_title and title_list)

                # 汇率：不用等网络。先缓存/配置价立即打标；API 在后台线程刷新供次日用。
                if do_fx:
                    rate_fast = peek_fresh_cny_rub_rate_from_cache()
                    if rate_fast is None:
                        rate_fast = float(get_cny_rub_rate())
                    js_fx = _wb_build_product_overlay_apply_js(
                        {
                            "titleMap": {},
                            "rate": rate_fast,
                            "doTitle": False,
                            "doFx": True,
                        }
                    )
                    try:
                        wv.page().runJavaScript(js_fx)
                    except Exception:
                        pass
                    threading.Thread(target=lambda: get_live_cny_rub_rate_cached(), daemon=True).start()

                if need_title_thread:

                    def worker():
                        try:
                            mapping = resolve_product_title_zh_batch(title_list)
                            js_t = _wb_build_product_overlay_apply_js(
                                {
                                    "titleMap": mapping if do_title else {},
                                    "rate": float(get_cny_rub_rate()),
                                    "doTitle": True,
                                    "doFx": False,
                                }
                            )
                            QTimer.singleShot(0, partial(self._wb_exec_overlay_apply_js, js_t))
                        except Exception:
                            QTimer.singleShot(0, lambda: setattr(self, "_wb_product_overlay_busy", False))

                    threading.Thread(target=worker, daemon=True).start()
                else:
                    self._wb_product_overlay_busy = False
            except Exception:
                self._wb_product_overlay_busy = False

        try:
            wv.page().runJavaScript(_WB_OVERLAY_COLLECT_TITLES_JS, on_collect)
        except Exception:
            self._wb_product_overlay_busy = False

    def _wb_run_details_modal_translate_once(self) -> None:
        if getattr(self, "_wb_product_overlay_busy", False):
            try:
                self.statusBar().showMessage("上一项翻译尚未结束，请稍候", 3000)
            except Exception:
                pass
            return
        wv = getattr(self, "webview", None)
        if not wv:
            return
        self._wb_product_overlay_busy = True

        def on_collect(result):
            try:
                if isinstance(result, str):
                    try:
                        result = json.loads(result)
                    except Exception:
                        self._wb_product_overlay_busy = False
                        return
                if not isinstance(result, dict):
                    self._wb_product_overlay_busy = False
                    return
                raw = result.get("detailTexts")
                if not isinstance(raw, list):
                    raw = []
                text_list = [str(x) for x in raw if x]
                if not text_list:
                    self._wb_product_overlay_busy = False
                    try:
                        self.statusBar().showMessage(
                            "未采集到详情弹层文案：请先在商品页打开「Характеристики и описание」弹窗后再点",
                            6000,
                        )
                    except Exception:
                        pass
                    return

                def worker():
                    try:
                        mapping = _wb_detail_zh_map_from_texts(text_list)
                        js_d = _wb_build_details_modal_apply_js(
                            {"detailMap": mapping, "doDetails": True}
                        )
                        QTimer.singleShot(0, partial(self._wb_exec_overlay_apply_js, js_d))
                    except Exception:
                        QTimer.singleShot(0, lambda: setattr(self, "_wb_product_overlay_busy", False))

                threading.Thread(target=worker, daemon=True).start()
            except Exception:
                self._wb_product_overlay_busy = False

        try:
            wv.page().runJavaScript(_WB_DETAILS_MODAL_COLLECT_JS, on_collect)
        except Exception:
            self._wb_product_overlay_busy = False

    def _wb_exec_overlay_apply_js(self, js: str) -> None:
        wv = getattr(self, "webview", None)
        if not wv:
            self._wb_product_overlay_busy = False
            return

        def _done(_=None):
            self._wb_product_overlay_busy = False

        try:
            wv.page().runJavaScript(js, _done)
        except Exception:
            self._wb_product_overlay_busy = False

    def _build_wb_catalog_search_url(self, keyword: str) -> str:
        """Wildberries 关键词搜索页（与 wb_v4_http 合成规则一致）。"""
        kw = (keyword or "").strip()
        return "https://www.wildberries.ru/catalog/0/search.aspx?" + urlencode(
            [("search", kw)], encoding="utf-8", quote_via=quote
        )

    @staticmethod
    def _wb_text_has_cjk(s: str) -> bool:
        if not (s or "").strip():
            return False
        return bool(re.search(r"[\u3400-\u9FFF\uF900-\uFAFF]", s))

    def _wb_zh_parse_search_keyword_from_wb_url(self, url_s: str) -> tuple[str | None, str]:
        """从 WB search.aspx URL 解析 search= 关键词；返回 (词, 原因码)。"""
        try:
            canon = _wb_canonicalize_navigation_url((url_s or "").strip())
            p = urlparse(canon)
            net = (p.netloc or "").lower()
            if "wildberries" not in net:
                return None, "not-wb"
            path = (p.path or "").lower()
            if "search.aspx" not in path:
                return None, "not-search"
            qs = parse_qs(p.query or "", keep_blank_values=True)
            for key in ("search", "query", "text"):
                vals = qs.get(key)
                if vals and str(vals[0]).strip():
                    return unquote(str(vals[0]).strip()), key
            return None, "no-param"
        except Exception:
            return None, "parse-err"

    def _wb_zh_should_intercept_wb_search_url(self, url_s: str) -> bool:
        """Qt 导航层：是否拦下该 URL（含中文搜索词且开启汉转俄搜索）。"""
        if not self._zh_to_ru_search_enabled():
            return False
        kw, _why = self._wb_zh_parse_search_keyword_from_wb_url(url_s)
        if kw is None:
            return False
        return self._wb_text_has_cjk(kw)

    def _wb_zh_on_search_navigation_blocked(self, url_s: str) -> None:
        kw, why = self._wb_zh_parse_search_keyword_from_wb_url(url_s)
        if kw is None:
            return
        self._wb_zh_translate_keyword_to_navigate_async(kw, reason=f"nav-block:{why}")

    def _wb_zh_maybe_start_chinese_search_translate(self, url: str, *, reason: str) -> bool:
        """WB search.aspx 且 search= 含中文且已开汉转俄：启动译俄后导航；返回 True 表示已接管（勿再 setUrl 中文）。"""
        if not self._zh_to_ru_search_enabled():
            return False
        if not self._wb_zh_should_intercept_wb_search_url(url):
            return False
        kw, _why = self._wb_zh_parse_search_keyword_from_wb_url(url)
        if not kw:
            return False
        self._wb_zh_translate_keyword_to_navigate_async(kw, reason=reason)
        return True

    def _wb_zh_translate_keyword_to_navigate_async(self, kw_zh: str, *, reason: str = "") -> None:
        """DeepSeek 先译出俄文关键词，再在 finish 里写入地址栏俄文 URL 并 setUrl（不在此之前把中文 URL 写进地址栏）。"""
        kw_zh = (kw_zh or "").strip()
        if not kw_zh or not self._wb_text_has_cjk(kw_zh):
            return
        if not self._zh_to_ru_search_enabled():
            return
        if not getattr(self, "webview", None):
            return
        if getattr(self, "_search_zh_to_ru_busy", False):
            return
        self._search_zh_to_ru_busy = True
        wv = self.webview
        try:
            print(f"[WB-ZH] search-translate start reason={reason!r} kw={kw_zh[:48]!r}", flush=True)
        except Exception:
            pass

        def worker():
            ru_try = ""
            try:
                try:
                    from wb_charc_translate import translate_search_query_zh_to_ru_via_deepseek
                except ImportError:
                    from wb.wb_charc_translate import translate_search_query_zh_to_ru_via_deepseek

                ru_try = translate_search_query_zh_to_ru_via_deepseek(kw_zh)
            except Exception as exc:
                try:
                    print(f"[WB-ZH] search zh→ru error: {exc}", flush=True)
                except Exception:
                    pass
            final = (ru_try or "").strip()
            QTimer.singleShot(0, partial(self._wb_zh_finish_search_translate_navigate, wv, final))

        threading.Thread(target=worker, daemon=True).start()

    def _wb_zh_finish_search_translate_navigate(self, wv, final: str) -> None:
        try:
            if wv is not getattr(self, "webview", None):
                return
            fin = (final or "").strip()
            if not fin or self._wb_text_has_cjk(fin):
                try:
                    print(
                        "[WB-ZH] search-translate: 未得到不含中文的俄文关键词，已取消导航",
                        flush=True,
                    )
                except Exception:
                    pass
                return
            page = self.webview.page() if self.webview else None
            if page is not None and hasattr(page, "_wb_zh_allow_next_search_nav"):
                page._wb_zh_allow_next_search_nav = True
            url = self._build_wb_catalog_search_url(fin)
            # 译成俄文后再写入地址栏并导航（此前不把中文 search URL 写进地址栏）
            if hasattr(self, "url_edit") and self.url_edit is not None:
                self.url_edit.setText(url)
            if self.webview:
                self.webview.setUrl(QUrl(url))
            try:
                print(f"[WB-ZH] search navigate: {url[:160]}", flush=True)
            except Exception:
                pass
        finally:
            self._search_zh_to_ru_busy = False

    def _wb_zh_log_apply_result(self, result) -> None:
        """js_apply 返回的统计，用于判断联想 DOM 是否命中、是否写入中文。"""
        try:
            if isinstance(result, dict):
                print(
                    "[WB-ZH] js-apply-stats: "
                    f"burgerMainEls={result.get('burgerMainEls')} burgerMainApplied={result.get('burgerMainApplied')} "
                    f"topSkipped={result.get('topSkipped')} diamondsOpen={result.get('diamondsDropdownOpen')} "
                    f"burgerDropActive={result.get('burgerDropOpen')}",
                    flush=True,
                )
            else:
                print(f"[WB-ZH] js-apply-done: result={result!r}", flush=True)
        except Exception:
            pass

    def _apply_web_translation_for_wb_menus(self):
        """抓取顶部菜单、侧栏菜单的文本 -> 查缓存/DeepSeek -> 注入中文替换。"""
        if not getattr(self, "webview", None):
            self._web_translate_busy = False
            return

        _menu_js = "true"

        js_collect = r"""
(() => {
  const menuOn = __WB_MENU_ON__;

  // 带箭头、会展开二级的类目 <a> 由 React 管理；改其文本节点易触发重渲染导致二级层打不开，故不参与采集/替换。
  // 卖家页/移动布局常无 --subcategory，用箭头/svg、href 等兜底判断「有下级」。
  const skipBurgerExpandableMainLink = (el) => {
    try {
      if (!el || !el.classList || !el.classList.contains('menu-burger__main-list-link')) return false;
      if (el.classList.contains('menu-burger__main-list-link--disable-link')) return true;
      const li = el.closest('li.menu-burger__main-list-item');
      if (li && li.classList.contains('menu-burger__main-list-item--subcategory')) return true;
      if (li) {
        if (li.querySelector('svg, [class*="arrow"], [class*="chevron"], [class*="Arrow"], [class*="Chevron"]'))
          return true;
        const href = (el.getAttribute('href') || '').trim();
        const hlow = href.toLowerCase();
        if (!href || href === '#' || hlow.indexOf('javascript:') === 0) return true;
      }
    } catch (e) {}
    return false;
  };

  const selectorsMenu = [
    // 区域1：顶部 diamonds 菜单 + 下拉项
    '.simple-menu__diamonds-wrap .simple-menu__diamonds a',
    '.simple-menu__diamonds-wrap .simple-menu__diamonds span.diamondsItemDropdown',
    '.simple-menu__diamonds-wrap .simple-menu__diamonds .diamondsDropdownList a',
    // 区域2：汉堡一级列表（须与顶部 diamonds 分开 apply：侧栏打开时原逻辑会跳过整块 top）
    '.menu-burger__main.j-menu-burger-main a.menu-burger__main-list-link',
    '.menu-burger__main-list a.menu-burger__main-list-link',
    'a.menu-burger__main-list-link',
    '.menu-burger__main.j-menu-burger-main .menu-burger__geo-item--city',
    '.menu-burger__main .menu-burger__geo-item--city',
    // 区域2：侧栏展开层（2级 / 3级；移动窄屏可能没有 #menuBurger）
    '#menuBurger.menu-burger .menu-burger__drop .menu-burger__title-name',
    '#menuBurger.menu-burger .menu-burger__drop button.menu-burger__title-link',
    '#menuBurger.menu-burger .menu-burger__drop .menu-burger__link',
    '.menu-burger .menu-burger__drop .menu-burger__title-name',
    '.menu-burger .menu-burger__drop button.menu-burger__title-link',
    '.menu-burger .menu-burger__drop .menu-burger__link',
    '.menu-burger .menu-burger__drop a.menu-burger__link',
    '.menu-burger__drop .menu-burger__title-name',
    '.menu-burger__drop button.menu-burger__title-link',
    '.menu-burger__drop .menu-burger__link',
    '.menu-burger__drop a',
    '.menu-burger__list a',
    'a.menu-burger__list-link',
    '.search-catalog .menu-burger__link',
    '.search-catalog a.menu-burger__list-link'
  ];
  const selectors = [];
  if (menuOn) selectors.push(...selectorsMenu);
  const uniq = new Set();
  const out = [];
  for (const sel of selectors) {
    document.querySelectorAll(sel).forEach(el => {
      if (skipBurgerExpandableMainLink(el)) return;
      let src = (el.dataset && el.dataset.zhSrc) ? el.dataset.zhSrc : (el.textContent || '');
      src = (src || '').replace(/\s+/g, ' ').trim();
      if (!src) return;
      // 记录原文，避免二次替换后丢失 key
      if (el.dataset) el.dataset.zhSrc = src;
      if (!uniq.has(src)) { uniq.add(src); out.push(src); }
    });
  }
  const acRoot = document.querySelector('.j-search-catalog-autocomplete.search-catalog__autocomplete') ||
    document.querySelector('.j-search-catalog-autocomplete') ||
    document.querySelector('.search-catalog__autocomplete');
  let acRect = 'none';
  try {
    if (acRoot) {
      const r = acRoot.getBoundingClientRect();
      acRect = Math.round(r.width) + 'x' + Math.round(r.height);
    }
  } catch (e0) {}
  const phraseInJ = document.querySelectorAll('.j-search-catalog-autocomplete .autocomplete__phrase').length;
  const phraseInPopup = document.querySelectorAll(
    '.popup-search__hints .autocomplete__phrase, .popup-search__body .autocomplete__phrase'
  ).length;
  const phraseAll = document.querySelectorAll('.autocomplete__phrase').length;
  const acSample = [];
  try {
    document.querySelectorAll('.j-search-catalog-autocomplete .autocomplete__phrase').forEach((el, i) => {
      if (i < 4) acSample.push((el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 48));
    });
  } catch (e1) {}
  return {
    texts: out,
    dbg: {
      acRoot: !!acRoot,
      acRect: acRect,
      phraseInJ: phraseInJ,
      phraseInPopup: phraseInPopup,
      phraseAll: phraseAll,
      textsTotal: out.length,
      acSample: acSample
    }
  };
})();
"""
        js_collect_ready = js_collect.replace("__WB_MENU_ON__", _menu_js)

        def _on_collected(payload):
            try:
                dbg: dict = {}
                if isinstance(payload, dict) and "texts" in payload:
                    texts = payload.get("texts")
                    dbg = payload.get("dbg") if isinstance(payload.get("dbg"), dict) else {}
                elif isinstance(payload, list):
                    texts = payload
                else:
                    texts = []
                if dbg:
                    try:
                        print(
                            "[WB-ZH] collect-dom: "
                            f"acRoot={dbg.get('acRoot')} acRect={dbg.get('acRect')} "
                            f"phraseInJ={dbg.get('phraseInJ')} phraseInPopup={dbg.get('phraseInPopup')} "
                            f"phraseAll={dbg.get('phraseAll')} "
                            f"textsTotal={dbg.get('textsTotal')} sample={dbg.get('acSample')}",
                            flush=True,
                        )
                    except Exception:
                        pass
                if not isinstance(texts, list) or not texts:
                    try:
                        print(
                            f"[WB-ZH] collect-empty: payload_type={type(payload).__name__} texts_len={len(texts) if isinstance(texts, list) else 'n/a'}",
                            flush=True,
                        )
                    except Exception:
                        pass
                    self._web_translate_busy = False
                    return
                clean: list[str] = []
                seen: set[str] = set()
                for x in texts:
                    s = str(x or "").strip()
                    if not s:
                        continue
                    if s in seen:
                        continue
                    seen.add(s)
                    clean.append(s)
                if not clean:
                    try:
                        print("[WB-ZH] clean-empty", flush=True)
                    except Exception:
                        pass
                    self._web_translate_busy = False
                    return
                # 限制本轮条数，避免页面异常时无限膨胀
                clean = clean[:400]
                try:
                    print(f"[WB-ZH] collect-ok: count={len(clean)}", flush=True)
                except Exception:
                    pass
                try:
                    try:
                        import wb_db
                    except ImportError:
                        import wb.wb_db as wb_db
                    try:
                        from wb_charc_translate import translate_labels_via_deepseek
                    except ImportError:
                        from wb.wb_charc_translate import translate_labels_via_deepseek
                except Exception:
                    try:
                        print("[WB-ZH] import-fail: wb_db/wb_charc_translate", flush=True)
                    except Exception:
                        pass
                    self._web_translate_busy = False
                    return

                cached = wb_db.charc_label_zh_batch_get(clean)
                missing = [s for s in clean if s not in cached]
                try:
                    print(f"[WB-ZH] cache: hit={len(cached)}, missing={len(missing)}", flush=True)
                except Exception:
                    pass
                if missing:
                    # 分批请求，避免一次 prompt 过长
                    for i in range(0, len(missing), 40):
                        chunk = missing[i : i + 40]
                        part = translate_labels_via_deepseek(chunk, mode="charc")
                        if part:
                            wb_db.charc_label_zh_upsert_many(part)
                            cached.update(part)

                mapping = {k: (cached.get(k) or k) for k in clean}
                try:
                    same_cnt = sum(1 for k, v in mapping.items() if (k or "").strip() == (v or "").strip())
                    print(f"[WB-ZH] mapping-ready: total={len(mapping)}, changed={len(mapping)-same_cnt}", flush=True)
                except Exception:
                    pass
                import json as _json
                mp = _json.dumps(mapping, ensure_ascii=False)
                _ma = "true"
                js_apply = f"""
(() => {{
  const menuOn = __WB_MENU_ON__;
  // 手动「菜单翻译」：当前可见 DOM 单次替换。
  const diamondsDropdownOpen = !!document.querySelector(
    '.simple-menu__diamonds-wrap .simple-menu__diamonds .diamondsDropdownList:not(.hide)'
  );

  const burgerDropOpen = !!document.querySelector(
    '.menu-burger__drop.j-menu-burger-drop.menu-burger__drop--active, ' +
    '.menu-burger__drop.menu-burger__drop--active, ' +
    '.menu-burger__drop--active'
  );

  function setZhLabel(el, zh) {{
    if (!el || !zh || typeof zh !== 'string' || !zh.trim()) return;
    const z = zh.trim();
    if (el.dataset && el.dataset.zhApplied === '1') return;
    const plain = (el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (plain === z) {{
      if (el.dataset) el.dataset.zhApplied = '1';
      return;
    }}
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null);
    const textNodes = [];
    let n;
    while ((n = w.nextNode())) {{
      if (n.nodeValue && n.nodeValue.replace(/\\s+/g, '').length) textNodes.push(n);
    }}
    if (textNodes.length === 0) {{
      el.appendChild(document.createTextNode(z));
    }} else {{
      textNodes[0].nodeValue = z;
      for (let i = 1; i < textNodes.length; i++) textNodes[i].nodeValue = '';
    }}
    if (el.dataset) el.dataset.zhApplied = '1';
  }}

  const mapping = {mp};
  const skipBurgerExpandableMainLink = (el) => {{
    try {{
      if (!el || !el.classList || !el.classList.contains('menu-burger__main-list-link')) return false;
      if (el.classList.contains('menu-burger__main-list-link--disable-link')) return true;
      const li = el.closest('li.menu-burger__main-list-item');
      if (li && li.classList.contains('menu-burger__main-list-item--subcategory')) return true;
      if (li) {{
        if (li.querySelector('svg, [class*="arrow"], [class*="chevron"], [class*="Arrow"], [class*="Chevron"]'))
          return true;
        const href = (el.getAttribute('href') || '').trim();
        const hlow = href.toLowerCase();
        if (!href || href === '#' || hlow.indexOf('javascript:') === 0) return true;
      }}
    }} catch (e) {{}}
    return false;
  }};
  const selectorsDiamonds = [
    '.simple-menu__diamonds-wrap .simple-menu__diamonds a',
    '.simple-menu__diamonds-wrap .simple-menu__diamonds span.diamondsItemDropdown',
    '.simple-menu__diamonds-wrap .simple-menu__diamonds .diamondsDropdownList a'
  ];
  const selectorsBurgerMain = [
    '.menu-burger__main.j-menu-burger-main a.menu-burger__main-list-link',
    '.menu-burger__main-list a.menu-burger__main-list-link',
    'a.menu-burger__main-list-link',
    '.menu-burger__main.j-menu-burger-main .menu-burger__geo-item--city',
    '.menu-burger__main .menu-burger__geo-item--city'
  ];
  const selectorsDrop = [
    '#menuBurger.menu-burger .menu-burger__drop .menu-burger__title-name',
    '#menuBurger.menu-burger .menu-burger__drop button.menu-burger__title-link',
    '#menuBurger.menu-burger .menu-burger__drop .menu-burger__link',
    '.menu-burger .menu-burger__drop .menu-burger__title-name',
    '.menu-burger .menu-burger__drop button.menu-burger__title-link',
    '.menu-burger .menu-burger__drop .menu-burger__link',
    '.menu-burger .menu-burger__drop a.menu-burger__link',
    '.menu-burger__drop .menu-burger__title-name',
    '.menu-burger__drop button.menu-burger__title-link',
    '.menu-burger__drop .menu-burger__link',
    '.menu-burger__drop a',
    '.menu-burger__list a',
    'a.menu-burger__list-link',
    '.search-catalog .menu-burger__link',
    '.search-catalog a.menu-burger__list-link'
  ];

  const stats = {{ topSkipped: false, burgerMainEls: 0, burgerMainApplied: 0 }};
  const run = (sels) => {{
    for (const sel of sels) {{
      document.querySelectorAll(sel).forEach(el => {{
        const src = (el.dataset && el.dataset.zhSrc)
          ? el.dataset.zhSrc
          : (el.textContent || '').replace(/\\s+/g, ' ').trim();
        if (!src) return;
        if (el.dataset) el.dataset.zhSrc = src;
        const zh = mapping[src];
        if (!zh || typeof zh !== 'string' || !zh.trim()) return;
        setZhLabel(el, zh.trim());
      }});
    }}
  }};
  const runBurgerMain = (sels) => {{
    for (const sel of sels) {{
      document.querySelectorAll(sel).forEach(el => {{
        if (skipBurgerExpandableMainLink(el)) return;
        stats.burgerMainEls += 1;
        const src = (el.dataset && el.dataset.zhSrc)
          ? el.dataset.zhSrc
          : (el.textContent || '').replace(/\\s+/g, ' ').trim();
        if (!src) return;
        if (el.dataset) el.dataset.zhSrc = src;
        const zh = mapping[src];
        if (!zh || typeof zh !== 'string' || !zh.trim()) return;
        setZhLabel(el, zh.trim());
        stats.burgerMainApplied += 1;
      }});
    }}
  }};

  // 仅跳过顶部 diamonds（避免下拉展开时改顶部竞态）；汉堡一级列表始终 apply（侧栏/二级层打开时不能再跳过）
  if (diamondsDropdownOpen) stats.topSkipped = true;
  if (menuOn) {{
    if (!burgerDropOpen && !diamondsDropdownOpen) run(selectorsDiamonds);
    runBurgerMain(selectorsBurgerMain);
    run(selectorsDrop);
  }}
  stats.diamondsDropdownOpen = diamondsDropdownOpen;
  stats.burgerDropOpen = burgerDropOpen;
  return stats;
}})();
"""
                js_apply_ready = js_apply.replace("__WB_MENU_ON__", _ma)
                try:
                    self.webview.page().runJavaScript(
                        js_apply_ready,
                        lambda _r: self._wb_zh_log_apply_result(_r),
                    )
                except Exception:
                    pass
            finally:
                self._web_translate_busy = False

        try:
            self.webview.page().runJavaScript(js_collect_ready, _on_collected)
        except Exception:
            self._web_translate_busy = False


    def _enable_global_text_select_and_copy(self, widget: QWidget):
        """递归：所有 QLabel 可选中文本，所有 QTableWidget 右键复制选中/当前单元格。"""
        if widget is None:
            return
        if isinstance(widget, QLabel):
            try:
                widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            except Exception:
                pass
        elif isinstance(widget, QTableWidget):
            try:
                widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                if not hasattr(widget, "_copy_menu_connected"):
                    widget._copy_menu_connected = True
                    widget.customContextMenuRequested.connect(
                        lambda pos, t=widget: self._on_table_context_menu(pos, t)
                    )
            except Exception:
                pass
        for child in widget.findChildren(QWidget):
            self._enable_global_text_select_and_copy(child)

    def _on_table_context_menu(self, pos: QPoint, table: QTableWidget):
        """表格右键菜单：复制选中单元格（或当前单元格）到剪贴板。"""
        menu = QMenu(self)
        copy_act = menu.addAction("复制")
        action = menu.exec(table.viewport().mapToGlobal(pos))
        if action != copy_act:
            return
        idx = table.indexAt(pos)
        rows = []
        sel = table.selectedRanges()
        if sel:
            for rng in sel:
                for row in range(rng.topRow(), rng.bottomRow() + 1):
                    cells = []
                    for col in range(rng.leftColumn(), rng.rightColumn() + 1):
                        it = table.item(row, col)
                        cells.append(it.text() if it else "")
                    rows.append("\t".join(cells))
        elif idx.isValid():
            it = table.item(idx.row(), idx.column())
            if it:
                rows.append(it.text())
        if rows and QApplication.clipboard():
            QApplication.clipboard().setText("\n".join(rows))

    def _collect_log_trim_if_needed(self, te) -> None:
        doc = te.document()
        if doc.blockCount() <= 900:
            return
        plain = te.toPlainText()
        lines = plain.split("\n")
        if len(lines) > 900:
            te.setPlainText("\n".join(lines[-700:]))
            sb2 = te.verticalScrollBar()
            sb2.setValue(sb2.maximum())

    def _collect_log_insert_formatted(self, msgs: list[str]) -> None:
        te = getattr(self, "collect_log_text", None)
        if te is None:
            return
        parts: list[str] = []
        for raw in msgs:
            m = (raw or "").rstrip()
            if not m:
                continue
            ts = datetime.now().strftime("%H:%M:%S")
            parts.append(f"[{ts}] {m}")
        if not parts:
            return
        block = "\n".join(parts) + "\n"
        cur = te.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        cur.insertText(block)
        te.setTextCursor(cur)
        sb = te.verticalScrollBar()
        sb.setValue(sb.maximum())
        self._collect_log_trim_if_needed(te)

    def _enqueue_collect_log(self, msg: str) -> None:
        """子线程经 log_line 入队，定时批量刷到控件，减轻主线程重绘。"""
        m = (msg or "").rstrip()
        if not m:
            return
        self._collect_log_buffer.append(m)
        if not self._collect_log_flush_timer.isActive():
            self._collect_log_flush_timer.start()

    def _flush_collect_log_buffer(self) -> None:
        if not self._collect_log_buffer:
            return
        batch = self._collect_log_buffer
        self._collect_log_buffer = []
        self._collect_log_insert_formatted(batch)

    def _append_collect_log(self, msg: str) -> None:
        """主线程：立即写入（用户操作、批次摘要）；高频请用 log_line.emit → 批处理。"""
        self._flush_collect_log_buffer()
        self._collect_log_insert_formatted([(msg or "")])

    def _focus_collect_log(self) -> None:
        """采集结束后滚到日志并聚焦，避免弹窗打断。"""
        try:
            self._expand_collect_control_panel()
        except Exception:
            pass
        te = getattr(self, "collect_log_text", None)
        if te is None:
            return
        try:
            te.setFocus()
        except Exception:
            pass
        sb = te.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _clear_collect_log(self) -> None:
        self._collect_log_buffer.clear()
        if self._collect_log_flush_timer.isActive():
            self._collect_log_flush_timer.stop()
        te = getattr(self, "collect_log_text", None)
        if te is not None:
            te.clear()

    def _copy_collect_log(self) -> None:
        te = getattr(self, "collect_log_text", None)
        if te is None:
            return
        QApplication.clipboard().setText(te.toPlainText())
        try:
            self.statusBar().showMessage("已复制采集日志到剪贴板", 3000)
        except Exception:
            pass

    def _refresh_browser_search_queue_table(self):
        """刷新任务表：已完成历史 + 当前采集中 + 待执行列队。"""
        if not hasattr(self, "browser_search_queue_table") or self.browser_search_queue_table is None:
            return
        hist_cap = 120
        hist = list(getattr(self, "_browser_search_history", []) or [])
        hist_view = hist[-hist_cap:] if len(hist) > hist_cap else hist
        running = getattr(self, "_browser_search_running_rows", None) or []
        with self._browser_search_queue_lock:
            pending = list(self._browser_search_queue)
        rows_out: list[dict] = []
        rows_out.extend(hist_view)
        rows_out.extend(running)
        for it in pending:
            kw = (it.get("keyword") or "").strip()
            if not kw:
                kw = display_keyword_for_collect_url(it.get("url") or "") or "—"
            rows_out.append(
                {
                    "keyword": kw,
                    "pages": int(it.get("pages") or 1),
                    "url": (it.get("url") or "").strip(),
                    "status": "等待",
                    "nm_count": None,
                }
            )
        t = self.browser_search_queue_table
        t.setRowCount(len(rows_out))
        if hasattr(self, "browser_search_queue_count_label") and self.browser_search_queue_count_label is not None:
            nh = len(hist)
            npen = len(pending)
            nrun = sum(
                1 for r in running if isinstance(r, dict) and (r.get("status") == "采集中")
            )
            tip = f"已完成 {nh} 条"
            if nh > hist_cap:
                tip += f"（表内最近 {hist_cap} 条）"
            if nrun:
                tip += f" · 采集中 {nrun}"
            n_batch_wait = sum(
                1 for r in running if isinstance(r, dict) and (r.get("status") == "等待")
            )
            if n_batch_wait:
                tip += f" · 本批排队 {n_batch_wait}"
            tip += f" · 待执行 {npen}"
            self.browser_search_queue_count_label.setText(tip)
        for i, row in enumerate(rows_out):
            kw = row.get("keyword") or "—"
            pages = int(row.get("pages") or 1)
            url = (row.get("url") or "").strip()
            st = row.get("status") or "—"
            nmc = row.get("nm_count")
            if nmc is None:
                nm_txt = "…" if st == "采集中" else "—"
            else:
                nm_txt = str(int(nmc))
            url_disp = url if len(url) <= 120 else url[:117] + "…"
            t.setItem(i, 0, QTableWidgetItem(str(i + 1)))
            t.setItem(i, 1, QTableWidgetItem(kw))
            t.setItem(i, 2, QTableWidgetItem(str(pages)))
            t.setItem(i, 3, QTableWidgetItem(nm_txt))
            t.setItem(i, 4, QTableWidgetItem(url_disp))
            t.setItem(i, 5, QTableWidgetItem(st))

    def _browser_search_queue_resolve_row(self, visual_row: int) -> tuple[str, int]:
        """
        表格行号 → 区段类型与区段内含义下标。
        返回 (history|running|pending|none, index)；history 为 _browser_search_history 全表下标。
        """
        if visual_row < 0:
            return "none", -1
        hist = getattr(self, "_browser_search_history", None) or []
        if not isinstance(hist, list):
            hist = []
        hist_cap = 120
        hvl = min(len(hist), hist_cap)
        off = max(0, len(hist) - hvl)
        running = getattr(self, "_browser_search_running_rows", None) or []
        nrun = len(running) if isinstance(running, list) else 0
        if visual_row < hvl:
            return "history", off + visual_row
        if visual_row < hvl + nrun:
            return "running", visual_row - hvl
        with self._browser_search_queue_lock:
            npend = len(self._browser_search_queue)
        pidx = visual_row - hvl - nrun
        if pidx < 0 or pidx >= npend:
            return "none", -1
        return "pending", pidx

    def _on_browser_search_queue_context_menu(self, pos) -> None:
        """右键删除选中行：已完成历史可从列表移除；待执行可从列队移除；采集中/本批排队不可删。"""
        t = getattr(self, "browser_search_queue_table", None)
        if t is None:
            return
        idx = t.indexAt(pos)
        if not idx.isValid():
            return
        gpos = t.viewport().mapToGlobal(pos)
        menu = QMenu(self)
        act_del = menu.addAction("删除选中列队")
        chosen = menu.exec(gpos)
        if chosen != act_del:
            return
        sel = t.selectionModel().selectedRows()
        rows = sorted({ix.row() for ix in sel}) if sel else [idx.row()]
        if not rows:
            return
        hist_rm: list[int] = []
        pend_rm: list[int] = []
        n_skip_run = 0
        for vr in rows:
            kind, seg_i = self._browser_search_queue_resolve_row(vr)
            if kind == "history":
                hist_rm.append(seg_i)
            elif kind == "pending":
                pend_rm.append(seg_i)
            elif kind == "running":
                n_skip_run += 1
        hist_rm = sorted(set(hist_rm), reverse=True)
        pend_rm = sorted(set(pend_rm), reverse=True)
        removed_h = 0
        removed_p = 0
        hist = getattr(self, "_browser_search_history", None)
        if not isinstance(hist, list):
            hist = []
            self._browser_search_history = hist
        for hi in hist_rm:
            if 0 <= hi < len(self._browser_search_history):
                self._browser_search_history.pop(hi)
                removed_h += 1
        if pend_rm:
            with self._browser_search_queue_lock:
                for pi in pend_rm:
                    if 0 <= pi < len(self._browser_search_queue):
                        self._browser_search_queue.pop(pi)
                        removed_p += 1
            self._persist_browser_search_queue()
        self._refresh_browser_search_queue_table()
        parts = []
        if removed_h:
            parts.append(f"已移除历史 {removed_h} 条")
        if removed_p:
            parts.append(f"已移除待执行 {removed_p} 条")
        if n_skip_run:
            parts.append(f"跳过采集中/本批排队 {n_skip_run} 行（请等批次结束或点「清空列队」）")
        if not parts:
            QMessageBox.information(self, "删除列队", "没有可删除的行。")
            return
        msg = "；".join(parts)
        try:
            self.statusBar().showMessage(msg, 5000)
        except Exception:
            pass
        self._append_collect_log("任务列队：" + msg)

    def _persist_browser_search_queue(self) -> int:
        """将待执行列队写入本机 JSON；超上限则从队首删。返回当前条数。"""
        dropped = 0
        with self._browser_search_queue_lock:
            dropped = _trim_browser_search_queue_front(self._browser_search_queue)
            snapshot = [dict(x) for x in self._browser_search_queue]
            n = len(snapshot)
        if dropped:
            print(
                f"[wb_search_collect] 列队超过 {BROWSER_SEARCH_QUEUE_JSON_MAX} 条，已丢弃队首 {dropped} 条",
                flush=True,
            )
        _save_browser_search_queue_json(snapshot)
        return n

    def _set_browser_search_running_ui(self, running: bool):
        """采集中仍允许「加入列队」（不同关键字可继续排）；禁用开始/页数/详情测试，避免重复开批次。"""
        if hasattr(self, "browser_search_btn_enqueue"):
            self.browser_search_btn_enqueue.setEnabled(True)
        if hasattr(self, "browser_search_btn_refresh_queue"):
            self.browser_search_btn_refresh_queue.setEnabled(True)
        en = not running
        if hasattr(self, "browser_search_pages_spin"):
            self.browser_search_pages_spin.setEnabled(en)
        if hasattr(self, "browser_search_btn_start"):
            self.browser_search_btn_start.setEnabled(en)
            self.browser_search_btn_start.setText("采集中…" if running else "开始采集")
        if hasattr(self, "browser_btn_detail_test"):
            self.browser_btn_detail_test.setEnabled(en)
        self._sync_pause_resume_ui()

    def _browser_search_enqueue_would_duplicate(self, page_url: str, keyword: str) -> tuple[bool, str]:
        """
        与待执行列队、当前执行批次比对：相同 URL 或相同关键字则视为重复，拒绝入队。
        """
        pu = (page_url or "").strip()
        kw = (keyword or "").strip()
        running = getattr(self, "_browser_search_running_rows", None) or []
        for row in running:
            if not isinstance(row, dict):
                continue
            ru = (row.get("url") or "").strip()
            rkw = (row.get("keyword") or "").strip()
            if pu and ru == pu:
                return True, "当前执行批次中已有相同采集链接，请勿重复加入。"
            if kw and rkw == kw:
                return True, f"当前执行批次中已有关键字「{kw}」，请勿重复加入。"
        with self._browser_search_queue_lock:
            pending = list(self._browser_search_queue)
        for it in pending:
            if not isinstance(it, dict):
                continue
            iu = (it.get("url") or "").strip()
            ikw = (it.get("keyword") or "").strip()
            if pu and iu == pu:
                return True, "待执行列队中已有相同采集链接，请勿重复加入。"
            if kw and ikw == kw:
                return True, f"待执行列队中已有关键字「{kw}」，请勿重复加入。"
        return False, ""

    def _sync_pause_resume_ui(self) -> None:
        """暂停/继续：采集中可点暂停；已暂停时同一按钮显示「继续采集」。"""
        btn = getattr(self, "browser_search_btn_pause", None)
        if btn is None:
            return
        busy = bool(getattr(self, "_wb_search_collect_busy", False))
        paused = bool(getattr(self, "_browser_search_pause_requested", False))
        btn.setEnabled(busy)
        btn.setText("继续采集" if paused else "暂停采集")

    def _on_browser_search_enqueue_clicked(self):
        """把地址栏搜索 URL + 采集页数加入内存队列。"""
        if not hasattr(self, "url_edit") or self.url_edit is None:
            return
        raw = (self.url_edit.text() or "").strip()
        page_url = _normalize_wb_search_page_url(raw)
        if not page_url:
            QMessageBox.warning(
                self,
                "加入列队",
                "请填写 wildberries.ru 的搜索页（search.aspx?search=…）或类目路径（/catalog/…）。",
            )
            return
        ok, err = parse_wb_collect_page_url(page_url)
        if not ok:
            QMessageBox.warning(self, "加入列队", err or "链接无效")
            return
        kw = display_keyword_for_collect_url(page_url)
        dup, dup_msg = self._browser_search_enqueue_would_duplicate(page_url, kw)
        if dup:
            QMessageBox.warning(self, "加入列队", dup_msg or "与已有任务重复")
            return
        if page_url != raw:
            self.url_edit.setText(page_url)
        pages = int(self.browser_search_pages_spin.value()) if hasattr(self, "browser_search_pages_spin") else 2
        with self._browser_search_queue_lock:
            self._browser_search_queue.append(
                {"url": page_url, "pages": pages, "keyword": kw}
            )
        n = self._persist_browser_search_queue()
        self._refresh_browser_search_queue_table()
        try:
            self.statusBar().showMessage(f"已加入列队，当前共 {n} 条", 4000)
        except Exception:
            pass
        print(f"[wb_search_collect] 加入列队: pages={pages} url={page_url} 队列={n}", flush=True)
        self._append_collect_log(f"加入列队：「{kw}」{pages} 页，待执行共 {n} 条")

    def _apply_collect_nm_queue_fetch_result(self, j: object, tok: str) -> None:
        """主线程：合并 Web 提交的 nm 批次并入本地列队，并回写 pulled。"""
        btn = getattr(self, "browser_search_btn_refresh_queue", None)
        if btn is not None:
            btn.setEnabled(True)
            btn.setText("刷新列队")
        if not isinstance(j, dict) or not j.get("ok"):
            err = j.get("error") if isinstance(j, dict) else None
            QMessageBox.warning(self, "刷新列队", str(err or "请求失败（本机 8765 是否已启动？）"))
            return
        tasks = j.get("tasks")
        if not isinstance(tasks, list):
            tasks = []
        if not tasks:
            QMessageBox.information(self, "刷新列队", "暂无 Web 端待拉取的列队任务。")
            return
        existing_rid: set[int] = set()
        with self._browser_search_queue_lock:
            for it in self._browser_search_queue:
                r = it.get("remote_task_id")
                if r is None:
                    continue
                try:
                    existing_rid.add(int(r))
                except (TypeError, ValueError):
                    pass
        ack_ids: list[int] = []
        added = 0
        skipped_dup = 0
        for t in tasks:
            if not isinstance(t, dict):
                continue
            try:
                tid = int(t.get("id"))
            except (TypeError, ValueError):
                continue
            if tid in existing_rid:
                skipped_dup += 1
                ack_ids.append(tid)
                continue
            _nm = t.get("nm_ids")
            _nmc = len(_nm) if isinstance(_nm, list) else 0
            raw_item = {
                "kind": "nm_list",
                "nm_ids": _nm,
                "keyword": f"第三方选品·任务 #{tid}（{_nmc} 个 nm）",
                "remote_task_id": tid,
            }
            norm = _normalize_browser_search_queue_item(raw_item)
            if not norm:
                ack_ids.append(tid)
                continue
            with self._browser_search_queue_lock:
                self._browser_search_queue.append(norm)
            existing_rid.add(tid)
            added += 1
            ack_ids.append(tid)
        n = self._persist_browser_search_queue()
        self._refresh_browser_search_queue_table()
        msg = f"已并入 {added} 条 nm 批次列队"
        if skipped_dup:
            msg += f"（跳过本地已有 {skipped_dup} 条）"
        msg += f"，待执行共 {n} 条"
        try:
            self.statusBar().showMessage(msg, 6000)
        except Exception:
            pass
        self._append_collect_log("刷新列队：" + msg)
        if ack_ids:
            tt = (tok or "").strip()

            def _ack_bg():
                return _wb_http_collect_nm_queue_ack(tt, ack_ids)

            def _ack_done(aj: object) -> None:
                if isinstance(aj, dict) and not aj.get("ok"):
                    er = aj.get("error") or ""
                    self._append_collect_log(f"刷新列队：回写服务器状态失败（可下次重试）：{er}")

            run_in_background(_ack_bg, on_done=_ack_done)

    def _on_browser_search_refresh_remote_queue_clicked(self) -> None:
        tok = (self._desktop_session_token_for_web_sync() or "").strip()
        if not tok:
            QMessageBox.warning(
                self,
                "刷新列队",
                "请先登录采集台（桌面登录账号或内嵌网页登录），以便读取你在网页端提交的列队。",
            )
            return
        btn = getattr(self, "browser_search_btn_refresh_queue", None)
        if btn is not None:
            btn.setEnabled(False)
            btn.setText("刷新中…")

        def _on_done(j: object) -> None:
            self._apply_collect_nm_queue_fetch_result(j, tok)

        run_in_background(_wb_http_collect_nm_queue_pending, on_done=_on_done, args=(tok,))

    def _run_keyword_collect_details_for_nm_list(
        self,
        to_detail: list[int],
        existing_db: set[int],
        *,
        collect_entry_value: str,
        collect_entry_type: str = "keyword",
        log=None,
    ) -> tuple[int, int, int, int]:
        """
        与关键词列队采集相同的详情 + 同款扩展入库（detail_card_worker_result）。
        可在后台线程调用；会读取 self._browser_search_pause_requested。
        log：callable(str)，逐条写入采集日志（由主线程信号投递）。
        返回 (detail_saved, detail_fail, detail_skip_price, detail_variant_extra)。
        """
        detail_saved = 0
        detail_fail = 0
        detail_skip_price = 0
        detail_variant_extra = 0
        processed_detail: set[int] = set()
        entry_val = (collect_entry_value or "").strip()
        entry_type = (collect_entry_type or "keyword").strip() or "keyword"
        collect_uid = self._desktop_collect_auth_user_id()
        total = len(to_detail)

        def _L(msg: str) -> None:
            if log is None:
                return
            try:
                log(msg)
            except Exception:
                pass

        if total:
            _L(f"详情：开始处理 {total} 个 nm（card.json + 同款 SKU）")
            try:
                _wb_card_map.prefetch_v4_list_cache_for_nm_ids(
                    [str(x) for x in to_detail],
                    log=log,
                )
            except Exception as e:
                print(f"[wb_search_collect] v4 预取异常: {e}", flush=True)
                _L(f"v4 预取异常（将按条请求）: {e}")

        stats_lock = threading.Lock()
        log_lock = threading.Lock()

        def _L_safe(msg: str) -> None:
            if log is None:
                return
            with log_lock:
                try:
                    log(msg)
                except Exception:
                    pass

        def _wait_collect_pause() -> None:
            while self._browser_search_pause_requested:
                time.sleep(0.15)

        def _apply_detail_payload_count_locked(payload: dict) -> tuple[object, list[int]]:
            nonlocal detail_saved, detail_fail, detail_skip_price
            with stats_lock:
                if not isinstance(payload, dict):
                    detail_fail += 1
                    return None, []
                act = payload.get("action")
                if act == "saved":
                    if payload.get("db_err"):
                        detail_fail += 1
                    elif payload.get("skipped_incomplete"):
                        detail_skip_price += 1
                    else:
                        detail_saved += 1
                elif act == "skip_no_price":
                    detail_skip_price += 1
                else:
                    detail_fail += 1
                dv = payload.get("discover_variant")
                if not isinstance(dv, dict):
                    return payload.get("primary_root"), []
                rest_raw = dv.get("rest")
                if not isinstance(rest_raw, list):
                    return payload.get("primary_root"), []
                rest_ids: list[int] = []
                for x in rest_raw:
                    try:
                        xi = int(x)
                    except (TypeError, ValueError):
                        continue
                    if xi not in rest_ids:
                        rest_ids.append(xi)
                return payload.get("primary_root"), rest_ids

        primary_items: list[tuple[int, int]] = []
        seen_primary: set[int] = set()
        for i, nm in enumerate(to_detail, 1):
            try:
                nm_i = int(nm)
            except (TypeError, ValueError):
                continue
            if nm_i in seen_primary:
                continue
            seen_primary.add(nm_i)
            primary_items.append((i, nm_i))

        def _primary_one(item: tuple[int, int]):
            nonlocal detail_fail
            idx, nm_i = item
            _wait_collect_pause()
            with stats_lock:
                if nm_i in processed_detail:
                    return ("dup", idx, nm_i, None, None, [])
                processed_detail.add(nm_i)
            _L_safe(f"详情 [{idx}/{total}] nm={nm_i} 拉取 card…")
            try:
                payload = _wb_detail_card_worker_mod.detail_card_worker_result(
                    str(nm_i),
                    True,
                    detail_primary_root=None,
                    source_platform="wb",
                    collect_entry_type=entry_type,
                    collect_entry_value=entry_val,
                    auth_user_id=collect_uid,
                )
            except Exception as e:
                with stats_lock:
                    detail_fail += 1
                print(f"[wb_search_collect] 详情 nm={nm_i} 异常: {e}", flush=True)
                _L_safe(f"详情 [{idx}/{total}] nm={nm_i} 异常: {e}")
                return ("exc", idx, nm_i, None, None, [])
            primary_root, rest = _apply_detail_payload_count_locked(payload)
            act = payload.get("action") if isinstance(payload, dict) else None
            _L_safe(
                f"详情 [{idx}/{total}] nm={nm_i} → {act}"
                + (f"，同款待拉 {len(rest)} 个" if rest else "")
            )
            return ("ok", idx, nm_i, payload, primary_root, rest)

        n_pri = len(primary_items)
        if n_pri:
            workers = self._wb_v4_parallel_max_workers(n_pri)
            print(
                f"[wb_search_collect] 详情并发：{n_pri} 个 nm，线程数={workers}（WB_V4_PARALLEL）",
                flush=True,
            )
            _L_safe(f"详情：并发拉取 card（{workers} 线程）…")
            primary_results: list[tuple] = []
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_primary_one, it) for it in primary_items]
                for fut in as_completed(futs):
                    primary_results.append(fut.result())
        else:
            primary_results = []

        variant_by_nm: dict[int, object] = {}
        for res in primary_results:
            if res[0] != "ok":
                continue
            _st, _idx, _nmi, _pl, primary_root, rest = res
            for nm_v in rest:
                if nm_v not in variant_by_nm:
                    variant_by_nm[nm_v] = primary_root

        n_var = len(variant_by_nm)
        if n_var:
            # 同款 SKU 三态去重：在我的采集箱 + 在选品市场 → 跳过；
            #                    不在采集箱 + 在选品市场 → 不重爬，仅认领（一条 INSERT…SELECT）
            #                    不在选品市场 → 走详情 worker
            try:
                variant_nms_all = list(variant_by_nm.keys())
                have_in_my_box_v = user_items_existing_nm_ids(collect_uid, variant_nms_all) if collect_uid else set()
                to_claim_v = [
                    nm_v for nm_v in variant_nms_all
                    if nm_v in existing_db and nm_v not in have_in_my_box_v
                ]
                if to_claim_v and collect_uid:
                    ok_cv, msg_cv, out_cv = batch_import_master_to_user_items(
                        to_claim_v, auth_user_id=collect_uid
                    )
                    if ok_cv:
                        n_claimed_v = int((out_cv or {}).get("imported") or 0)
                        if n_claimed_v:
                            _L_safe(f"同款：自动认领市场已有商品 {n_claimed_v} 个到采集箱")
                    else:
                        _L_safe(f"同款：自动认领失败：{msg_cv}")
            except Exception as _e_vclaim:
                _L_safe(f"同款：自动认领异常：{_e_vclaim}")

            workers_v = self._wb_v4_parallel_max_workers(n_var)
            print(
                f"[wb_search_collect] 同款并发：{n_var} 个 nm，线程数={workers_v}（WB_V4_PARALLEL）",
                flush=True,
            )
            _L_safe(f"同款：并发拉取 card（{workers_v} 线程）…")

            def _variant_one(nm_v: int, primary_root: object) -> None:
                nonlocal detail_fail, detail_variant_extra
                _wait_collect_pause()
                with stats_lock:
                    if nm_v in processed_detail or nm_v in existing_db:
                        skip_v = True
                    else:
                        skip_v = False
                        processed_detail.add(nm_v)
                        detail_variant_extra += 1
                if skip_v:
                    _L_safe(f"同款 nm={nm_v} 已处理或已在库，跳过")
                    return
                _L_safe(f"同款 nm={nm_v} 拉取 card…")
                try:
                    payload_v = _wb_detail_card_worker_mod.detail_card_worker_result(
                        str(nm_v),
                        False,
                        detail_primary_root=primary_root,
                        source_platform="wb",
                        collect_entry_type=entry_type,
                        collect_entry_value=entry_val,
                        auth_user_id=collect_uid,
                    )
                except Exception as e:
                    with stats_lock:
                        detail_fail += 1
                    print(
                        f"[wb_search_collect] 同款详情 nm={nm_v} 异常: {e}",
                        flush=True,
                    )
                    _L_safe(f"同款 nm={nm_v} 异常: {e}")
                    return
                _apply_detail_payload_count_locked(payload_v)
                act_v = (
                    payload_v.get("action") if isinstance(payload_v, dict) else None
                )
                _L_safe(f"同款 nm={nm_v} → {act_v}")

            with ThreadPoolExecutor(max_workers=workers_v) as ex:
                futs_v = [
                    ex.submit(_variant_one, nv, variant_by_nm[nv])
                    for nv in variant_by_nm
                ]
                for fut in as_completed(futs_v):
                    fut.result()

        return detail_saved, detail_fail, detail_skip_price, detail_variant_extra

    def _on_browser_search_pause_clicked(self):
        if not getattr(self, "_wb_search_collect_busy", False):
            self._append_collect_log("当前无进行中的采集，无需暂停")
            try:
                self.statusBar().showMessage("当前没有在采集", 3000)
            except Exception:
                pass
            return
        if self._browser_search_pause_requested:
            self._browser_search_pause_requested = False
            self._append_collect_log("已继续采集（后台线程将从下一行日志继续输出）")
            try:
                self.statusBar().showMessage("已继续采集", 4000)
            except Exception:
                pass
        else:
            self._browser_search_pause_requested = True
            self._append_collect_log(
                "已请求暂停：将在「下一个详情 nm 或同款 nm」拉取前停住；"
                "此时日志可能暂时不更新，点「继续采集」恢复。"
            )
            try:
                self.statusBar().showMessage("已暂停，点「继续采集」恢复", 6000)
            except Exception:
                pass
        self._sync_pause_resume_ui()

    def _on_browser_search_clear_queue_clicked(self):
        with self._browser_search_queue_lock:
            k = len(self._browser_search_queue)
            self._browser_search_queue.clear()
        self._persist_browser_search_queue()
        self._refresh_browser_search_queue_table()
        try:
            self.statusBar().showMessage(f"已清空列队（{k} 条）", 4000)
        except Exception:
            pass
        print(f"[wb_search_collect] 清空列队 {k} 条", flush=True)
        self._append_collect_log(f"清空待执行列队 {k} 条")

    def _on_browser_search_start_clicked(self):
        """取出队列任务顺序执行 v18 catalog 采集。"""
        if getattr(self, "_wb_search_collect_busy", False):
            return
        with self._browser_search_queue_lock:
            if not self._browser_search_queue:
                QMessageBox.information(self, "开始采集", "队列为空，请先点「加入列队」。")
                return
            batch = list(self._browser_search_queue)
            self._browser_search_queue.clear()
        self._persist_browser_search_queue()
        row_states: list[dict] = []
        for _ in batch:
            row_states.append({"status": "等待", "nm_count": None})
        if row_states:
            row_states[0]["status"] = "采集中"
        self._browser_search_running_rows = _build_browser_search_running_rows_display(
            batch, row_states
        )
        self._refresh_browser_search_queue_table()
        self._browser_search_pause_requested = False
        self._wb_search_collect_busy = True
        self._set_browser_search_running_ui(True)
        print(f"[wb_search_collect] 开始批次，共 {len(batch)} 个任务", flush=True)
        self._append_collect_log(f"── 开始采集批次，共 {len(batch)} 个任务 ──")

        def work():
            results: list[dict] = []
            _sig = self._wb_search_collect_signals
            emit_log = lambda m: _sig.log_line.emit(m)
            row_states = [{"status": "等待", "nm_count": None} for _ in range(len(batch))]
            # 三态去重 + 自动认领需要拿到当前账号 uid（与 _run_keyword_collect_details_for_nm_list 同源）
            try:
                collect_uid = self._desktop_collect_auth_user_id()
            except Exception:
                collect_uid = None

            def emit_running_rows() -> None:
                _sig.running_rows_changed.emit(
                    _build_browser_search_running_rows_display(batch, row_states)
                )

            try:
                for i, item in enumerate(batch):
                    while self._browser_search_pause_requested:
                        time.sleep(0.15)
                    for j in range(len(batch)):
                        if j < i:
                            if row_states[j].get("status") not in ("已完成", "失败"):
                                row_states[j]["status"] = "已完成"
                        elif j == i:
                            row_states[j]["status"] = "采集中"
                            row_states[j]["nm_count"] = None
                        else:
                            row_states[j]["status"] = "等待"
                            row_states[j]["nm_count"] = None
                    emit_running_rows()
                    url = (item.get("url") or "").strip()
                    pages = int(item.get("pages") or 1)
                    _kw = (item.get("keyword") or "").strip() or display_keyword_for_collect_url(url) or "—"
                    _kind = str(item.get("kind") or "").strip().lower()
                    is_nm_list = _kind == "nm_list" or (
                        isinstance(item.get("nm_ids"), list) and len(item.get("nm_ids") or []) > 0
                    )
                    if is_nm_list:
                        raw_list = []
                        for x in item.get("nm_ids") or []:
                            try:
                                raw_list.append(int(x))
                            except (TypeError, ValueError):
                                pass
                        if not raw_list:
                            _sig.log_line.emit(f"任务 {i + 1}/{len(batch)}：跳过（nm 列表为空）")
                            row_states[i]["status"] = "失败"
                            row_states[i]["nm_count"] = None
                            emit_running_rows()
                            continue
                        print(
                            f"[wb_search_collect] 任务 {i+1}/{len(batch)} nm_list count={len(raw_list)}",
                            flush=True,
                        )
                        _sig.log_line.emit(
                            f"任务 {i + 1}/{len(batch)}「{_kw}」：Web 批次共 {len(raw_list)} 个 nm，跳过 catalog 列表 …"
                        )
                        note = ""
                    else:
                        if not url:
                            _sig.log_line.emit(f"任务 {i + 1}/{len(batch)}：跳过（无 URL）")
                            row_states[i]["status"] = "失败"
                            row_states[i]["nm_count"] = None
                            emit_running_rows()
                            continue
                        print(f"[wb_search_collect] 任务 {i+1}/{len(batch)} pages={pages} {url}", flush=True)
                        _sig.log_line.emit(f"任务 {i + 1}/{len(batch)}「{_kw}」：拉列表 {pages} 页 …")
                        ids: list = []
                        note = ""
                        try:
                            ids, note = collect_search_nm_ids_pages(
                                url,
                                max_pages=pages,
                                timeout_per_page=25.0,
                                log=emit_log,
                            )
                        except Exception as e:
                            note = str(e)
                            _sig.log_line.emit(f"任务 {i + 1}/{len(batch)} 列表异常：{e}")
                        raw_list = ids if isinstance(ids, list) else []
                    seen_local: set[int] = set()
                    list_dedup: list[int] = []
                    for x in raw_list:
                        try:
                            xi = int(x)
                        except (TypeError, ValueError):
                            continue
                        if xi not in seen_local:
                            seen_local.add(xi)
                            list_dedup.append(xi)
                    existing_db = collected_products_existing_nm_ids(list_dedup)
                    # 三态：在选品市场总表 + 在我的采集箱 → 完全跳过；
                    #       在选品市场总表 + 不在采集箱 → 不重爬，仅做轻量「认领」（INSERT…SELECT）；
                    #       不在选品市场总表 → 走详情 worker 正常爬。
                    have_in_my_box = user_items_existing_nm_ids(collect_uid, list_dedup) if collect_uid else set()
                    to_detail = [nm for nm in list_dedup if nm not in existing_db]
                    to_claim = [nm for nm in list_dedup if nm in existing_db and nm not in have_in_my_box]
                    fully_skip_count = len([nm for nm in list_dedup if nm in existing_db and nm in have_in_my_box])
                    claimed_count = 0
                    if to_claim and collect_uid:
                        try:
                            ok_c, msg_c, out_c = batch_import_master_to_user_items(
                                to_claim, auth_user_id=collect_uid
                            )
                            if ok_c:
                                claimed_count = int((out_c or {}).get("imported") or 0)
                            else:
                                _sig.log_line.emit(
                                    f"任务 {i + 1}/{len(batch)}：自动认领失败：{msg_c}"
                                )
                        except Exception as _e_claim:
                            _sig.log_line.emit(
                                f"任务 {i + 1}/{len(batch)}：自动认领异常：{_e_claim}"
                            )
                    if fully_skip_count or claimed_count:
                        _sig.log_line.emit(
                            f"任务 {i + 1}/{len(batch)}："
                            f"采集箱已有 {fully_skip_count} 个跳过，"
                            f"市场已有自动认领到采集箱 {claimed_count} 个，"
                            f"待详情 {len(to_detail)} 个"
                        )
                    _entry_type = "nm_batch" if is_nm_list else "keyword"
                    _entry_val = (item.get("keyword") or "").strip() or (item.get("url") or "")
                    if is_nm_list and item.get("remote_task_id") is not None:
                        _entry_val = f"task:{item.get('remote_task_id')}"
                    detail_saved, detail_fail, detail_skip_price, detail_variant_extra = (
                        self._run_keyword_collect_details_for_nm_list(
                            to_detail,
                            existing_db,
                            collect_entry_value=_entry_val,
                            collect_entry_type=_entry_type,
                            log=emit_log,
                        )
                    )
                    parts = [
                        (note or "").strip(),
                        f"列表去重后 {len(list_dedup)}",
                        f"采集箱已有 {fully_skip_count} 个跳过",
                        f"市场已有自动认领 {claimed_count} 个",
                        f"详情入库成功 {detail_saved}",
                    ]
                    if detail_variant_extra:
                        parts.append(f"同款补充采集 {detail_variant_extra}")
                    if detail_skip_price:
                        parts.append(f"详情无有效价格跳过 {detail_skip_price}")
                    if detail_fail:
                        parts.append(f"详情失败 {detail_fail}")
                    note_out = _collect_note_append_cookie_hint(
                        "；".join(p for p in parts if p)
                    )
                    _sig.log_line.emit(
                        f"任务 {i + 1}/{len(batch)} 完成：{note_out or '（无摘要）'}"
                    )
                    results.append(
                        {
                            "url": url,
                            "pages": pages if not is_nm_list else 1,
                            "ids": raw_list,
                            "note": note_out,
                            "keyword": (item.get("keyword") or "").strip(),
                            "detail_saved": detail_saved,
                        }
                    )
                    row_states[i]["status"] = "已完成"
                    row_states[i]["nm_count"] = len(list_dedup)
                    emit_running_rows()
            except Exception as e:
                _sig.log_line.emit(f"批次异常：{e}")
                _sig.batch_finished.emit(
                    {
                        "results": [],
                        "hist_entries": [],
                        "log_lines": [],
                        "all_fail": True,
                        "total_dedup": 0,
                        "run_id": None,
                        "dberr": str(e),
                    }
                )
                return
            hist_entries, save_payload, log_lines, all_fail, total_dedup = (
                _finalize_browser_search_batch_data(results)
            )
            run_id, dberr = None, ""
            if save_payload:
                run_id, dberr = save_browser_search_catalog_batch(save_payload)
            dberr_s = dberr if isinstance(dberr, str) else str(dberr or "")
            _sig.batch_finished.emit(
                {
                    "results": results,
                    "hist_entries": hist_entries,
                    "log_lines": log_lines,
                    "all_fail": all_fail,
                    "total_dedup": total_dedup,
                    "run_id": run_id,
                    "dberr": dberr_s,
                }
            )

        threading.Thread(target=work, daemon=True, name="wb-search-batch").start()

    def _on_wb_search_running_rows_changed(self, rows: object) -> None:
        """子线程通过信号更新本批任务表：保证仅一条「采集中」。"""
        if not isinstance(rows, list):
            return
        self._browser_search_running_rows = list(rows)
        self._refresh_browser_search_queue_table()

    def _on_wb_search_batch_collect_done(self, payload: object):
        """主线程：批次结束；库已在工作线程写入，此处只更新历史与界面。"""
        self._wb_search_collect_busy = False
        self._set_browser_search_running_ui(False)
        self._browser_search_pause_requested = False
        self._browser_search_running_rows = None
        if not isinstance(payload, dict):
            self._refresh_browser_search_queue_table()
            self._append_collect_log("批次结束：内部错误（无效回调数据）")
            self._focus_collect_log()
            return
        results = payload.get("results")
        if not isinstance(results, list):
            results = []
        hist_entries = payload.get("hist_entries")
        if not isinstance(hist_entries, list):
            hist_entries = []
        log_lines = payload.get("log_lines")
        if not isinstance(log_lines, list):
            log_lines = []
        all_fail = bool(payload.get("all_fail", True))
        try:
            total_dedup = int(payload.get("total_dedup") or 0)
        except (TypeError, ValueError):
            total_dedup = 0
        run_id = payload.get("run_id")
        raw_err = payload.get("dberr")
        if isinstance(raw_err, str):
            dberr = raw_err.strip()
        else:
            dberr = str(raw_err or "").strip()

        if not hist_entries and not results:
            self._refresh_browser_search_queue_table()
            if dberr:
                self._append_collect_log(f"批次结束：{dberr}")
            else:
                self._append_collect_log("批次结束：无执行结果")
            self._focus_collect_log()
            return

        for h in hist_entries:
            if isinstance(h, dict):
                self._browser_search_history.append(h)
        hist_max = 200
        while len(self._browser_search_history) > hist_max:
            self._browser_search_history.pop(0)
        self._refresh_browser_search_queue_table()
        title = "采集失败" if all_fail else "采集完成"
        main_txt = f"共 {len(results)} 个任务，累计 nmID（去重后）: {total_dedup}"
        if run_id is not None:
            main_txt += f"\n已写入数据库：批次 id = {run_id}（表 wb_browser_search_collect_run / _task）"
        elif dberr:
            main_txt += f"\n数据库未写入：{dberr}"
        self._append_collect_log(f"── {title} ── " + main_txt.replace("\n", "；"))
        detail = "\n\n".join(str(x) for x in log_lines)
        if detail.strip():
            self._append_collect_log("── 明细 ──\n" + detail)
        self._focus_collect_log()
        try:
            self.statusBar().showMessage(
                f"{title}：{main_txt.replace(chr(10), ' ')}",
                8000,
            )
        except Exception:
            pass

    def _create_web_admin_page(self):
        """内嵌本机 Web 管理界面（wbweb/api_server，默认 127.0.0.1:8765）。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._embed_shop_combo = None
        self._embed_wh_combo = None
        self._embed_shop_bar_updating = False

        self.web_admin_view = None
        self._web_admin_tabs = None

        if QWebEngineView is not None and QWebEnginePage is not None and QWebEngineProfile is not None:
            tabs = QTabWidget()
            tabs.setObjectName("wb_browser_tabs")
            tabs.setDocumentMode(True)
            tabs.setMovable(True)
            tabs.setTabsClosable(True)
            tabs.setUsesScrollButtons(True)
            tabs.setElideMode(Qt.TextElideMode.ElideRight)
            tabs.tabCloseRequested.connect(self._on_web_admin_tab_close_requested)
            tabs.currentChanged.connect(self._on_web_admin_tab_changed)
            self._web_admin_tabs = tabs

            layout.addWidget(tabs, 1)

            self._make_web_admin_tab(_wb_web_admin_embed_url(), focus=True)
        else:
            miss = QLabel(
                "当前环境无 Qt WebEngine，无法内嵌。\n请使用「系统浏览器打开」访问本机管理页。"
            )
            miss.setWordWrap(True)
            miss.setStyleSheet("color: #666;")
            layout.addWidget(miss, 1)
        return page

    def _embed_api_get_json(self, path_qs: str) -> dict | None:
        """本机 wbweb GET JSON（需 X-Session-Token）。path_qs 须以 / 开头。"""
        tok = (self._desktop_session_token_for_web_sync() or "").strip()
        if not tok:
            return None
        p = (path_qs or "").strip()
        if not p.startswith("/"):
            p = "/" + p
        try:
            b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            url = f"{b.scheme}://{b.netloc}{p}"
            req = urllib.request.Request(url, headers={"X-Session-Token": tok})
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            out = json.loads(raw)
            return out if isinstance(out, dict) else None
        except Exception:
            return None

    def _embed_load_warehouse_combo(self, seller_sid: str) -> None:
        wc = getattr(self, "_embed_wh_combo", None)
        if wc is None:
            return
        sid = (seller_sid or "").strip()
        if not sid:
            self._embed_shop_bar_updating = True
            wc.blockSignals(True)
            wc.clear()
            wc.addItem("未指定（发布时手动选择）", "")
            wc.blockSignals(False)
            self._embed_shop_bar_updating = False
            return

        def _on_data_ready(j: object):
            if not self or not wc:
                return
            self._embed_shop_bar_updating = True
            try:
                wc.blockSignals(True)
                wc.clear()
                wc.addItem("未指定（发布时手动选择）", "")
                if isinstance(j, dict) and j.get("ok"):
                    # 支持 "warehouses" 或 "data" 字段（兼容旧/新版 API 结构）
                    rows = j.get("warehouses") or j.get("data")
                    if isinstance(rows, list):
                        for w in rows:
                            if not isinstance(w, dict):
                                continue
                            wid = w.get("id")
                            nm = (str(w.get("name") or w.get("warehouse_name") or "").strip() 
                                  or (str(wid) if wid is not None else ""))
                            if wid is not None:
                                wc.addItem(nm or "—", str(wid))
                # 恢复之前记住的选择
                locked = _load_desktop_embed_shop_selection()
                target_wid = _resolve_embed_wh_wid_for_sync(wc, locked.get("warehouse_id"), "")
                if target_wid:
                    for i in range(wc.count()):
                        if str(wc.itemData(i) or "").strip() == target_wid:
                            wc.setCurrentIndex(i)
                            break
            finally:
                wc.blockSignals(False)
                self._embed_shop_bar_updating = False

        run_in_background(
            self._embed_api_get_json,
            on_done=_on_data_ready,
            args=("/api/user/shops/warehouses?seller_sid=" + quote(sid, safe=""),)
        )

    def _embed_push_selection_to_webview(self) -> None:
        wv = getattr(self, "web_admin_view", None)
        sc = getattr(self, "_embed_shop_combo", None)
        wc = getattr(self, "_embed_wh_combo", None)
        if wv is None or sc is None or wc is None:
            return
        sid = sc.currentData()
        sid = str(sid).strip() if sid is not None else ""
        wid = wc.currentData()
        wid = str(wid).strip() if wid is not None else ""
        sl = (sc.currentText() or "").strip() or "请选择店铺"
        wl = (wc.currentText() or "").strip() or "未指定（发布时手动选择）"
        js = (
            "(function(){var sid="
            + json.dumps(sid)
            + ",wid="
            + json.dumps(wid)
            + ",sl="
            + json.dumps(sl)
            + ",wl="
            + json.dumps(wl)
            + ";"
            "var hid=document.getElementById('wb-global-shop-sid');"
            "var btn=document.getElementById('wb-global-shop-btn');"
            "var hh=document.getElementById('wb-global-warehouse-id');"
            "var hb=document.getElementById('wb-global-warehouse-btn');"
            "if(hid)hid.value=sid;"
            "if(btn)btn.textContent=sid?sl:'请选择店铺';"
            "if(hh)hh.value=wid;"
            "if(hb){hb.textContent=wid?wl:'未指定（发布时手动选择）';hb.disabled=!sid;}"
            "try{if(hid)hid.dispatchEvent(new Event('change',{bubbles:true}));}catch(e){}"
            "try{document.dispatchEvent(new CustomEvent('wb-global-shop-change',{detail:{seller_sid:sid}}));}catch(e){}"
            "try{document.dispatchEvent(new CustomEvent('wb-global-warehouse-change',{detail:{seller_sid:sid,warehouse_id:wid,warehouse_name:wid?wl:''}}));}catch(e){}"
            "})();"
        )
        try:
            wv.page().runJavaScript(js)
        except Exception:
            pass

    def _persist_embed_shop_bar_lock(self) -> None:
        """写入 desktop_embed_shop_selection.json；未选店铺则删除锁定文件。"""
        sc = getattr(self, "_embed_shop_combo", None)
        wc = getattr(self, "_embed_wh_combo", None)
        if sc is None or wc is None:
            return
        sid = str(sc.currentData() or "").strip()
        wid = str(wc.currentData() or "").strip()
        _save_desktop_embed_shop_selection(sid, wid)

    def _on_embed_desktop_shop_combo_changed(self, _idx: int) -> None:
        if getattr(self, "_embed_shop_bar_updating", False):
            return
        sid = self._embed_shop_combo.currentData()
        sid = str(sid or "").strip()
        self._embed_load_warehouse_combo(sid)
        self._embed_push_selection_to_webview()
        self._persist_embed_shop_bar_lock()

    def _on_embed_desktop_wh_combo_changed(self, _idx: int) -> None:
        if getattr(self, "_embed_shop_bar_updating", False):
            return
        self._embed_push_selection_to_webview()
        self._persist_embed_shop_bar_lock()

    def _embed_desktop_shop_bar_sync_from_network_and_page(self) -> None:
        """加载店铺列表并对齐网页内已选 sid / 仓库（内嵌页异步挂载后再调用）。"""
        wv = getattr(self, "web_admin_view", None)
        sc = getattr(self, "_embed_shop_combo", None)
        wc = getattr(self, "_embed_wh_combo", None)
        if wv is None or sc is None or wc is None:
            return
        j = self._embed_api_get_json("/api/user/shops")
        shops: list = []
        if isinstance(j, dict) and j.get("ok"):
            raw = j.get("shops")
            shops = raw if isinstance(raw, list) else []

        self._embed_shop_bar_updating = True
        try:
            sc.blockSignals(True)
            wc.blockSignals(True)
            sc.clear()
            sc.addItem("请选择店铺", "")
            for s in shops:
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("seller_sid") or "").strip()
                nm = str(s.get("shop_name") or "").strip() or sid
                if sid:
                    sc.addItem(nm, sid)
            wc.clear()
            wc.addItem("未指定（发布时手动选择）", "")
        finally:
            sc.blockSignals(False)
            wc.blockSignals(False)
            self._embed_shop_bar_updating = False

        prefs = _load_desktop_embed_shop_selection()
        locked_sid = str(prefs.get("seller_sid") or "").strip()
        locked_wid = str(prefs.get("warehouse_id") or "").strip()

        def _after_page_vals(raw) -> None:
            page_sid = ""
            page_wid = ""
            try:
                obj = json.loads(raw) if isinstance(raw, str) else {}
            except Exception:
                obj = {}
            if isinstance(obj, dict):
                page_sid = str(obj.get("sid") or "").strip()
                page_wid = str(obj.get("wid") or "").strip()
            choose_sid = _resolve_embed_shop_sid_for_sync(sc, locked_sid, page_sid)
            self._embed_shop_bar_updating = True
            try:
                sc.blockSignals(True)
                idx_s = 0
                for i in range(sc.count()):
                    if str(sc.itemData(i) or "").strip() == choose_sid:
                        idx_s = i
                        break
                sc.setCurrentIndex(idx_s)
                sc.blockSignals(False)
                act_sid = str(sc.currentData() or "").strip()
                self._embed_load_warehouse_combo(act_sid)
                wc.blockSignals(True)
                use_lock_wh = act_sid == locked_sid
                choose_wid = _resolve_embed_wh_wid_for_sync(
                    wc,
                    locked_wid if use_lock_wh else "",
                    page_wid,
                )
                idx_w = 0
                for i in range(wc.count()):
                    if str(wc.itemData(i) or "").strip() == choose_wid:
                        idx_w = i
                        break
                wc.setCurrentIndex(idx_w)
                wc.blockSignals(False)
            finally:
                self._embed_shop_bar_updating = False
            self._embed_push_selection_to_webview()
            self._persist_embed_shop_bar_lock()

        js = (
            "(function(){try{var hs=document.getElementById('wb-global-shop-sid');"
            "var hw=document.getElementById('wb-global-warehouse-id');"
            "return JSON.stringify({sid:hs?String(hs.value||''):'',wid:hw?String(hw.value||''):''});}"
            "catch(e){return '{}';}})()"
        )
        try:
            wv.page().runJavaScript(js, _after_page_vals)
        except Exception:
            _after_page_vals("{}")

    def _desktop_session_token_for_web_sync(self) -> str:
        """内存或桌面会话文件中的 token，供写入 Web 端 localStorage。"""
        t = (getattr(self, "_auth_session_token", None) or "").strip()
        if t:
            return t
        return _load_desktop_auth_session_token()

    def _sync_web_admin_session_storage_from_desktop(self) -> None:
        """
        将桌面登录 token 写入内嵌 Web 的 localStorage（wb_session_token，与 wbweb/spa-app/src/api/http.js 主存一致）。
        历史版本写到 sessionStorage，但 SPA HTTP 层只读 localStorage 且无迁移，会导致内嵌页永远跳 login.html，
        所以这里改为写 localStorage 并清掉 sessionStorage 中的残留。仅写入，不做强制 reload。
        """
        wv = getattr(self, "web_admin_view", None)
        if not wv:
            return
        try:
            url_s = wv.url().toString() or ""
        except Exception:
            return
        try:
            p = urlparse(url_s)
            base = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            if (p.scheme or "").lower() != (base.scheme or "").lower():
                return
            if (p.hostname or "").lower() != (base.hostname or "").lower():
                return
            if (p.port or 0) != (base.port or 0):
                return
        except Exception:
            return

        tok = self._desktop_session_token_for_web_sync()
        tok_js = json.dumps(tok)
        js = (
            "(function(){var t="
            + tok_js
            + ";try{"
            "if(!t){return 'no-desktop-token';}"
            "var cur=localStorage.getItem('wb_session_token')||'';"
            "try{sessionStorage.removeItem('wb_session_token');}catch(e){}"
            "if(cur===t)return 'noop';"
            "localStorage.setItem('wb_session_token',t);return 'set';"
            "}catch(e){return 'err';}})()"
        )

        def _after(val):
            # 只在登录入口页做一次跳转，不 reload 当前页，避免卡死/抖动。
            if val != "set":
                return
            try:
                cur = wv.url().toString() or ""
                p = urlparse(cur)
                b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
                if (p.scheme or "").lower() != (b.scheme or "").lower():
                    return
                if (p.hostname or "").lower() != (b.hostname or "").lower():
                    return
                if (p.port or 0) != (b.port or 0):
                    return
                path = (p.path or "").strip().lower()
            except Exception:
                return
            if _wb_web_admin_url_path_is_entry(path):
                try:
                    wv.setUrl(QUrl(_wb_web_admin_embed_url()))
                except Exception:
                    pass

        try:
            wv.page().runJavaScript(js, _after)
        except Exception:
            pass

    def _on_web_admin_load_finished(self, ok: bool) -> None:
        if not ok:
            return
        self._inject_web_admin_api_origin()
        wv = getattr(self, "web_admin_view", None)
        if wv is None:
            return
        try:
            # SPA 主存在 localStorage；兼容历史 sessionStorage 残留并就地迁移到 localStorage。
            wv.page().runJavaScript(
                "(function(){try{"
                "var t=localStorage.getItem('wb_session_token')||'';"
                "if(t){try{sessionStorage.removeItem('wb_session_token');}catch(e){}return t;}"
                "var legacy=sessionStorage.getItem('wb_session_token')||'';"
                "if(legacy){try{localStorage.setItem('wb_session_token',legacy);}catch(e){}"
                "try{sessionStorage.removeItem('wb_session_token');}catch(e){}return legacy;}"
                "return '';"
                "}catch(e){return '';}})()",
                self._on_embed_web_session_token_read,
            )
        except Exception:
            pass
        try:
            if getattr(self, "_embed_shop_combo", None) is not None:
                QTimer.singleShot(650, self._embed_desktop_shop_bar_sync_from_network_and_page)
        except Exception:
            pass

    def _on_embed_web_session_token_read(self, web_tok_raw) -> None:
        """内嵌 Web 任一页 loadFinished 后：以 localStorage（兼容旧 sessionStorage）为准与桌面内存/文件对齐。"""
        web_tok = (
            web_tok_raw
            if isinstance(web_tok_raw, str)
            else (str(web_tok_raw) if web_tok_raw is not None else "")
        ).strip()
        wv = getattr(self, "web_admin_view", None)
        if wv is None:
            return
        try:
            url_s = wv.url().toString() or ""
            p = urlparse(url_s)
            b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            if (p.scheme or "").lower() != (b.scheme or "").lower():
                return
            if (p.hostname or "").lower() != (b.hostname or "").lower():
                return
            if (p.port or 0) != (b.port or 0):
                return
            path = (p.path or "").strip().lower()
        except Exception:
            return

        is_entry = _wb_web_admin_url_path_is_entry(path)

        desk_mem = (getattr(self, "_auth_session_token", None) or "").strip()
        desk_file = (_load_desktop_auth_session_token() or "").strip()
        desk_tok = desk_mem or desk_file

        if web_tok:
            self._apply_web_session_token_to_desktop(web_tok)
            if is_entry:
                self._ensure_web_admin_entry_page()
            return

        if desk_tok:
            try:
                u = get_user_by_session(desk_tok)
            except Exception:
                u = None
            if isinstance(u, dict) and u.get("id"):
                self._sync_web_admin_session_storage_from_desktop()
                if is_entry:
                    self._ensure_web_admin_entry_page()
                return
            self._auth_session_token = None
            self._auth_user = None
            _clear_desktop_auth_session_token()
            _sync_login_user_to_wb_config(None)
            self._refresh_desktop_auth_user_info()
            return

        self._refresh_desktop_auth_user_info()

    def _apply_web_session_token_to_desktop(self, token: str) -> None:
        """Web 已写入 wb_session_token 时，校验后写回桌面内存、会话文件与 wb_config。"""
        t = (token or "").strip()
        if not t:
            return
        cur = (getattr(self, "_auth_session_token", None) or "").strip()
        if cur == t:
            try:
                lf = (_load_desktop_auth_session_token() or "").strip()
            except Exception:
                lf = ""
            if lf == t:
                self._refresh_desktop_auth_user_info()
                return
        try:
            u = get_user_by_session(t)
        except Exception:
            u = None
        if not isinstance(u, dict) or not u.get("id"):
            return
        self._auth_session_token = t
        self._auth_user = u
        _save_desktop_auth_session_token(t)
        _sync_login_user_to_wb_config(u)
        self._refresh_desktop_auth_user_info()

    def _clear_web_admin_session_storage(self) -> None:
        wv = getattr(self, "web_admin_view", None)
        if wv is None:
            return
        try:
            p = urlparse(wv.url().toString() or "")
            b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            if (p.scheme or "").lower() != (b.scheme or "").lower():
                return
            if (p.hostname or "").lower() != (b.hostname or "").lower():
                return
            if (p.port or 0) != (b.port or 0):
                return
        except Exception:
            return
        # 桌面退出登录：清掉 localStorage 主存与历史 sessionStorage 残留，避免内嵌页拿旧 token 误以为已登录。
        js = (
            "(function(){try{"
            "localStorage.removeItem('wb_session_token');"
            "try{sessionStorage.removeItem('wb_session_token');}catch(e){}"
            "return 1;}catch(e){return 0;}})()"
        )
        try:
            wv.page().runJavaScript(js)
        except Exception:
            pass

    def _inject_web_admin_api_origin(self) -> None:
        wv = getattr(self, "web_admin_view", None)
        if not wv:
            return
        try:
            u = wv.url().toString() or ""
            pu = urlparse(u)
            if pu.scheme and pu.netloc:
                origin = f"{pu.scheme}://{pu.netloc}".rstrip("/")
            else:
                base = urlparse(WB_WEB_ADMIN_LOCAL_URL)
                origin = f"{base.scheme}://{base.netloc}".rstrip("/")
            js = (
                "try{window.WB_WEB_API_ORIGIN="
                + json.dumps(origin)
                + ";window.__WB_QT_DESKTOP_EMBED__=true;}catch(e){}"
            )
            wv.page().runJavaScript(js)
        except Exception:
            pass

    def _ensure_web_admin_entry_page(self) -> None:
        wv = getattr(self, "web_admin_view", None)
        if not wv:
            return
        try:
            u = wv.url().toString() or ""
        except Exception:
            return
        try:
            p = urlparse(u)
            b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            if (p.scheme or "").lower() != (b.scheme or "").lower():
                return
            if (p.hostname or "").lower() != (b.hostname or "").lower():
                return
            if (p.port or 0) != (b.port or 0):
                return
            path = (p.path or "").strip().lower()
        except Exception:
            return
        if _wb_web_admin_url_path_is_entry(path):
            try:
                wv.setUrl(QUrl(_wb_web_admin_embed_url()))
            except Exception:
                pass

    def _refresh_desktop_auth_user_info(self):
        u = self._auth_user if isinstance(self._auth_user, dict) else None
        if u and str(u.get("username") or "").strip():
            self.setWindowTitle(f"客来满跨境电商浏览器（{u.get('username')}）")
        else:
            self.setWindowTitle("客来满跨境电商浏览器")

    def _on_desktop_logout_user(self):
        self._desktop_logout_clear(show_message=True)

    def _desktop_logout_clear(self, *, show_message: bool) -> None:
        """退出：注销服务端会话、清空本机 token、清空内嵌 Web localStorage 与历史 sessionStorage 残留。"""
        tok = (self._auth_session_token or "").strip()
        if not tok and not self._auth_user:
            if show_message:
                QMessageBox.information(self, "退出登录", "当前未登录。")
            return
        if tok:
            try:
                logout_session(tok)
            except Exception:
                pass
        self._auth_session_token = None
        self._auth_user = None
        _clear_desktop_auth_session_token()
        _sync_login_user_to_wb_config(None)
        self._refresh_desktop_auth_user_info()
        self._clear_web_admin_session_storage()
        _save_desktop_embed_shop_selection("", "")
        try:
            sc = getattr(self, "_embed_shop_combo", None)
            wc = getattr(self, "_embed_wh_combo", None)
            if sc is not None and wc is not None:
                self._embed_shop_bar_updating = True
                try:
                    sc.blockSignals(True)
                    wc.blockSignals(True)
                    sc.setCurrentIndex(0)
                    wc.clear()
                    wc.addItem("未指定（发布时手动选择）", "")
                    wc.setCurrentIndex(0)
                finally:
                    sc.blockSignals(False)
                    wc.blockSignals(False)
                    self._embed_shop_bar_updating = False
        except Exception:
            pass
        if show_message:
            QMessageBox.information(self, "退出登录", "已退出账号。内嵌 Web 与桌面已同步。")
        try:
            if self.content_stack.currentIndex() == 1:
                wv = getattr(self, "web_admin_view", None)
                if wv is not None:
                    b = urlparse(WB_WEB_ADMIN_LOCAL_URL)
                    next_q = quote("app/collected-products?wb_embed=1", safe="")
                    login_u = f"{b.scheme}://{b.netloc}/login.html?next={next_q}"
                    QTimer.singleShot(0, lambda: wv.setUrl(QUrl(login_u)))
        except Exception:
            pass

    def _update_token_label(self):
        token = get_api_token()
        if token:
            self.token_label.setText("API Token: 已配置")
            self.token_label.setStyleSheet("color: #4CAF50; font-size: 12px;")
        else:
            self.token_label.setText("API Token: 未配置（请在 wb_config.json 或环境变量 WB_API_TOKEN 中设置）")
            self.token_label.setStyleSheet("color: #f44336; font-size: 12px;")

    def _collapse_collect_control_panel(self):
        """收起采集管理左侧功能区；收起后网页区占满 splitter 右侧。"""
        if getattr(self, "_collect_panel_collapsed", False):
            return
        sp = getattr(self, "_browser_splitter", None)
        if sp is None:
            return
        sizes = sp.sizes()
        if len(sizes) < 2:
            return
        w0, w1 = sizes[0], sizes[1]
        self._collect_panel_saved_width = max(int(w0), 260)
        sp.setSizes([0, max(w0 + w1, 400)])
        self._collect_panel_collapsed = True
        es = getattr(self, "_browser_expand_strip", None)
        if es is not None:
            es.show()

    def _expand_collect_control_panel(self):
        """展开采集管理左侧功能区。"""
        if not getattr(self, "_collect_panel_collapsed", False):
            return
        sp = getattr(self, "_browser_splitter", None)
        if sp is None:
            return
        sw = int(getattr(self, "_collect_panel_saved_width", 350))
        sizes = sp.sizes()
        total = max(sizes[0] + sizes[1], sw + 400)
        sp.setSizes([sw, max(total - sw, 200)])
        self._collect_panel_collapsed = False
        es = getattr(self, "_browser_expand_strip", None)
        if es is not None:
            es.hide()

    @property
    def webview(self):
        """当前浏览器标签页的 QWebEngineView；老代码全部沿用 self.webview 即可。
        无 WebEngine 或没有标签时返回 None。"""
        tabs = getattr(self, "_browser_tabs", None)
        if tabs is None:
            return None
        try:
            cur = tabs.currentWidget()
        except Exception:
            return None
        return cur if isinstance(cur, QWebEngineView) else None

    def _make_browser_tab(self, url: str, *, focus: bool = True):
        """新建一个浏览器标签页：与原 self.webview 同 profile + _WbWebEnginePage，
        信号连接保持一致，确保所有标签行为统一（地址回写、汇率叠加、列队采集等）。"""
        tabs = getattr(self, "_browser_tabs", None)
        if tabs is None or QWebEngineView is None:
            return None
        # 用强制中文右键菜单的子类（_WbZhContextMenuView）替代裸 QWebEngineView。
        # 不可用时退化为父类，逻辑不受影响。
        _ViewCls = _WbZhContextMenuView if _WbZhContextMenuView is not None else QWebEngineView
        view = _ViewCls()
        profile = getattr(self, "_wb_profile", None)
        if profile is None:
            try:
                profile = QWebEngineProfile.defaultProfile()
            except Exception:
                profile = None
        if QWebEnginePage is not None and profile is not None:
            if _WbWebEnginePage is not None:
                view.setPage(_WbWebEnginePage(profile, view, self))
            else:
                view.setPage(QWebEnginePage(profile, view))
        # 媒体/视频开关：profile 已经设过，但部分 PyQt6 版本下 page settings 不会自动继承，
        # 这里在每个 page 上再 apply 一次确保 autoplay / insecure media 等真的生效。
        try:
            page_settings = view.page().settings() if view.page() is not None else None
        except Exception:
            page_settings = None
        if page_settings is not None:
            _apply_wb_webengine_media_settings(page_settings)
        # 代理鉴权：每个新建 page 都接 proxyAuthenticationRequired 信号，让 _on_webengine_proxy_auth
        # 用代理配置里的 user/pass 自动填表，避免每个 tab 弹密码框。
        try:
            view.page().proxyAuthenticationRequired.connect(self._on_webengine_proxy_auth)
        except Exception:
            pass
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # 与原单 view 保持完全一致的信号；多个标签的 urlChanged 都会触发顶部条/地址栏同步，
        # 但 _on_any_webview_url_changed 内会判断「是否是当前可见 tab」，非当前 tab 的变化不会覆盖地址栏。
        try:
            view.urlChanged.connect(self._on_url_changed)
            view.urlChanged.connect(self._on_any_webview_url_changed)
            view.loadFinished.connect(self._on_webview_load_finished)
            view.loadFinished.connect(lambda _ok: self._sync_topbar_history_buttons())
            view.titleChanged.connect(lambda t, v=view: self._on_browser_tab_title_changed(v, t))
        except Exception:
            pass
        idx = tabs.addTab(view, "新标签")
        # 自定义关闭按钮：Fusion + 自定义 stylesheet 下原生 × 图标会被吞掉，
        # 所以这里挂一个明确显示「×」字符的 QPushButton，点击时按 view 反查 index 调关闭逻辑。
        try:
            close_btn = QPushButton("×")
            close_btn.setObjectName("wb_browser_tab_close_btn")
            close_btn.setFixedSize(18, 18)
            close_btn.setToolTip("关闭标签")
            close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            close_btn.clicked.connect(
                lambda _checked=False, v=view: self._on_browser_tab_close_requested(
                    self._browser_tabs.indexOf(v) if self._browser_tabs is not None else -1
                )
            )
            tabs.tabBar().setTabButton(idx, QTabBar.ButtonPosition.RightSide, close_btn)
        except Exception:
            pass
        try:
            target = (url or "").strip() or DEFAULT_WB_SELLER_URL
            view.setUrl(QUrl(target))
        except Exception:
            pass
        if focus:
            try:
                tabs.setCurrentIndex(idx)
            except Exception:
                pass
        return view

    def _on_browser_tab_title_changed(self, view, title: str) -> None:
        tabs = getattr(self, "_browser_tabs", None)
        if tabs is None:
            return
        try:
            i = tabs.indexOf(view)
        except Exception:
            i = -1
        if i < 0:
            return
        t = (title or "").strip() or "新标签"
        # tab 文本太长时 QTabBar 自带 elide，不再手工截断
        try:
            tabs.setTabText(i, t)
            tabs.setTabToolTip(i, t)
        except Exception:
            pass

    def _on_browser_tab_close_requested(self, idx: int) -> None:
        tabs = getattr(self, "_browser_tabs", None)
        if tabs is None or idx < 0 or idx >= tabs.count():
            return
        view = tabs.widget(idx)
        tabs.removeTab(idx)
        try:
            if view is not None:
                view.deleteLater()
        except Exception:
            pass
        # 不允许标签数为 0：保留一个空白页，否则顶部「上一页/刷新/地址栏」点了没目标
        if tabs.count() == 0:
            self._make_browser_tab(DEFAULT_WB_SELLER_URL, focus=True)

    def _make_web_admin_tab(self, url: str, *, focus: bool = True):
        """新建 web 管理标签页。"""
        tabs = getattr(self, "_web_admin_tabs", None)
        if tabs is None or QWebEngineView is None:
            return None
        _ViewCls = _WbZhContextMenuView if _WbZhContextMenuView is not None else QWebEngineView
        view = _ViewCls()
        try:
            profile = QWebEngineProfile.defaultProfile()
        except Exception:
            profile = None
        if profile is not None:
            _ensure_admin_profile_download_handler(profile)
            if _WbWebAdminEnginePage is not None:
                view.setPage(_WbWebAdminEnginePage(profile, view))
            elif QWebEnginePage is not None:
                view.setPage(QWebEnginePage(profile, view))
        try:
            _apply_wb_webengine_media_settings(view.page().settings())
        except Exception:
            pass
        try:
            view.page().proxyAuthenticationRequired.connect(self._on_webengine_proxy_auth)
        except Exception:
            pass
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        try:
            view.loadFinished.connect(self._on_web_admin_load_finished)
            view.urlChanged.connect(self._on_any_webview_url_changed)
            view.loadFinished.connect(lambda _ok: self._sync_topbar_history_buttons())
            view.titleChanged.connect(lambda t, v=view: self._on_web_admin_tab_title_changed(v, t))
        except Exception:
            pass
        idx = tabs.addTab(view, "wb管理")
        try:
            close_btn = QPushButton("×")
            close_btn.setObjectName("wb_browser_tab_close_btn")
            close_btn.setFixedSize(18, 18)
            close_btn.setToolTip("关闭标签")
            close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            close_btn.clicked.connect(
                lambda _checked=False, v=view: self._on_web_admin_tab_close_requested(
                    self._web_admin_tabs.indexOf(v) if self._web_admin_tabs is not None else -1
                )
            )
            tabs.tabBar().setTabButton(idx, QTabBar.ButtonPosition.RightSide, close_btn)
        except Exception:
            pass
        try:
            target = (url or "").strip() or _wb_web_admin_embed_url()
            view.setUrl(QUrl(target))
        except Exception:
            pass
        if focus:
            try:
                tabs.setCurrentIndex(idx)
            except Exception:
                pass
        self.web_admin_view = view
        return view

    def _on_web_admin_tab_title_changed(self, view, title: str) -> None:
        tabs = getattr(self, "_web_admin_tabs", None)
        if tabs is None:
            return
        try:
            i = tabs.indexOf(view)
        except Exception:
            return
        if i < 0:
            return
        t = (title or "").strip() or "wb管理"
        try:
            tabs.setTabText(i, t)
            tabs.setTabToolTip(i, t)
        except Exception:
            pass

    def _on_web_admin_tab_close_requested(self, idx: int) -> None:
        tabs = getattr(self, "_web_admin_tabs", None)
        if tabs is None or idx < 0 or idx >= tabs.count():
            return
        view = tabs.widget(idx)
        tabs.removeTab(idx)
        try:
            if view is not None:
                view.deleteLater()
        except Exception:
            pass
        if tabs.count() == 0:
            self._make_web_admin_tab(_wb_web_admin_embed_url(), focus=True)
            return
        try:
            cur = tabs.currentWidget()
            self.web_admin_view = cur if isinstance(cur, QWebEngineView) else None
        except Exception:
            self.web_admin_view = None
        self._sync_topbar_url_from_current_webview()
        self._sync_topbar_history_buttons()

    def _on_web_admin_tab_changed(self, _idx: int) -> None:
        tabs = getattr(self, "_web_admin_tabs", None)
        if tabs is None:
            self.web_admin_view = None
            return
        try:
            cur = tabs.currentWidget()
            self.web_admin_view = cur if isinstance(cur, QWebEngineView) else None
        except Exception:
            self.web_admin_view = None
        self._sync_topbar_url_from_current_webview()
        self._sync_topbar_history_buttons()

    def _on_browser_tab_changed(self, _idx: int) -> None:
        # 切到另一个 tab：顶部地址栏与上一页/下一页都要刷成新当前页的状态
        try:
            self._sync_topbar_url_from_current_webview()
            self._sync_topbar_history_buttons()
        except Exception:
            pass
        # 注意：左侧「地址」框是采集种子专用，切 tab 不再覆盖它（保留用户上次手填的采集 URL）。
        # 顶部统一地址栏会通过 _sync_topbar_url_from_current_webview 自己同步。

    def _go_url(self):
        raw = (self.url_edit.text() or "").strip() or DEFAULT_WB_SELLER_URL
        url = _wb_canonicalize_navigation_url(raw)
        if self._wb_zh_maybe_start_chinese_search_translate(url, reason="address-bar-open"):
            return
        self.url_edit.setText(url)
        if self.webview:
            self.webview.setUrl(QUrl(url))

    def _on_url_changed(self, qurl):
        if not self.webview or not qurl.isValid():
            return
        # 多标签：后台标签的 urlChanged 也会冒进来，必须只响应当前可见 tab。
        try:
            sender = self.sender()
        except Exception:
            sender = None
        if sender is not None and sender is not self.webview:
            return
        url_s = qurl.toString()
        # 页内跳转到中文 search 时：拦截后走「汉转俄」再 setUrl
        if self._wb_zh_maybe_start_chinese_search_translate(url_s, reason="webview-url-changed"):
            return
        # 注意：左侧「地址」框（self.url_edit）是采集种子专用，不再跟随页面跳转——
        # 用户在 TOP 地址栏跳到淘宝、或站内点链接，都不应改 url_edit。
        # 顶部统一地址栏的同步走 _on_any_webview_url_changed，互不干扰。
        if self._is_wb_domain(url_s):
            self._wb_schedule_fx_overlay_scan(220, followups=True)

    def _parse_nm_from_input(self, s: str):
        """输入 nmID 或商品详情链接时，解析出 nmID。"""
        s = (s or "").strip()
        if not s:
            return None
        if re.fullmatch(r"\d+", s):
            return s
        m = re.search(r"/catalog/(\d+)/detail\.aspx", s)
        if m:
            return m.group(1)
        return None

    def _is_wb_domain(self, url: str) -> bool:
        """当前 URL 是否为 WB 域名（用于同源注入）。"""
        if not url:
            return False
        return "wildberries" in url.lower()

    @staticmethod
    def _wb_nm_vol_part(nm_id: int | str) -> tuple[int, int, int] | None:
        return _wb_card_fetch.nm_vol_part(nm_id)

    @classmethod
    def _wb_card_json_headers(cls) -> dict:
        return _wb_card_fetch.card_json_headers()

    @staticmethod
    def _wb_origin_from_card_request_url(card_url: str) -> str:
        return _wb_card_fetch.origin_from_card_request_url(card_url)

    @classmethod
    def _wb_basket_probe_order(cls, nm_id: int | str) -> list[int]:
        return _wb_card_fetch.basket_probe_order(nm_id)

    @classmethod
    def _wb_http_image_reachable(cls, url: str, headers: dict) -> bool:
        return _wb_card_fetch.http_image_reachable(url, headers)

    @classmethod
    def _wb_probe_basket_image_urls(cls, nm_id: int | str, count: int) -> list[str]:
        return _wb_card_fetch.probe_basket_image_urls(nm_id, count)

    @classmethod
    def _wb_all_image_urls_legacy(cls, nm_id: int | str, count: int) -> list[str]:
        return _wb_card_fetch.all_image_urls_legacy(nm_id, count)

    @classmethod
    def _wb_image_urls_from_card(
        cls,
        card: dict,
        *,
        max_count: int,
        card_source_url: str = "",
    ) -> list[str]:
        return _wb_card_fetch.image_urls_from_card(
            card, max_count=max_count, card_source_url=card_source_url
        )

    @classmethod
    def _wb_card_json_fetch_once(cls, nm_id: int | str) -> tuple[dict | None, str, dict]:
        return _wb_card_fetch.card_json_fetch_once(nm_id)

    @classmethod
    def _wb_resolve_product_image_urls(cls, nm_id: int | str, pics: int) -> list[str]:
        return _wb_card_fetch.resolve_product_image_urls(nm_id, pics)

    @classmethod
    def _wb_main_image_url(cls, nm_id: int | str, index: int = 1) -> str:
        return _wb_card_fetch.main_image_url(nm_id, index)

    def _wb_all_image_urls(self, nm_id: int | str, pics: int) -> list[str]:
        return _wb_card_fetch.resolve_product_image_urls(nm_id, pics)

    @staticmethod
    def _wb_card_json_candidate_urls(nm_id: int | str) -> list[str]:
        return _wb_card_fetch.card_json_candidate_urls(nm_id)

    @staticmethod
    def _wb_kv_from_card_json(card: dict) -> dict:
        return _wb_card_map.kv_from_card_json(card)

    @staticmethod
    def _extract_nm_ids_from_card_json(card, primary_nm: str) -> list[str]:
        return _wb_card_map.extract_nm_ids_from_card_json(card, primary_nm)

    @staticmethod
    def _wb_coerce_kopecks_int(val):
        return _wb_card_map.coerce_kopecks_int(val)

    @classmethod
    def _wb_price_dict_from_size_row(cls, s: dict) -> dict:
        return _wb_card_map.price_dict_from_size_row(s)

    @classmethod
    def _wb_selling_price_kopecks(cls, sell: dict) -> tuple:
        return _wb_card_map.selling_price_kopecks(sell)

    @classmethod
    def _wb_apply_global_price_to_sizes(cls, sizes_norm: list, bas, pr) -> None:
        _wb_card_map.apply_global_price_to_sizes(sizes_norm, bas, pr)

    @classmethod
    def _wb_fetch_prices_card_wbru(cls, nm_id: str) -> tuple:
        return _wb_card_map.fetch_prices_card_wbru(nm_id)

    @classmethod
    def _wb_sizes_v4_shape_from_card(cls, sizes_raw) -> list:
        return _wb_card_map.sizes_v4_shape_from_card(sizes_raw)

    @classmethod
    def _wb_sizes_have_effective_price(cls, sizes_norm) -> bool:
        return _wb_card_map.sizes_have_effective_price(sizes_norm)

    @classmethod
    def _wb_v4_product_matching_nm(cls, data: dict, n_expect: int) -> dict | None:
        return _wb_card_map.v4_product_matching_nm(data, n_expect)

    @classmethod
    def _wb_sizes_norm_from_v4_product(cls, v4_product: dict) -> list:
        return _wb_card_map.sizes_norm_from_v4_product(v4_product)

    @classmethod
    def _wb_merge_v4_prices_into_sizes_norm(cls, sizes_norm: list, v4_product: dict) -> bool:
        return _wb_card_map.merge_v4_prices_into_sizes_norm(sizes_norm, v4_product)

    @classmethod
    def _wb_try_v4_list_fill_prices(cls, nm_id: str, n_expect: int, sizes_norm: list) -> list:
        return _wb_card_map.try_v4_list_fill_prices(nm_id, n_expect, sizes_norm)

    @staticmethod
    def _wb_card_layer_merged(card: dict) -> dict:
        return _wb_card_map.card_layer_merged(card)

    @classmethod
    def _wb_product_dict_from_card(cls, card: dict, nm_id: str):
        return _wb_card_map.product_dict_from_card(card, nm_id)

    @classmethod
    def _wb_card_imt_group_id(cls, nm_id: str):
        return _wb_card_map.card_imt_group_id(nm_id)

    @staticmethod
    def _wb_v4_parallel_max_workers(n_tasks: int) -> int:
        return _wb_card_fetch.v4_parallel_max_workers(n_tasks)

    def _wb_reset_specs_extract_session(self):
        """新一次「拉详情」任务开始时清空商详参数采集队列。"""
        self._specs_controller.reset_session()

    def _wb_enqueue_specs_extract(self, nm_id: str):
        """v4 入库后对每个 nm 排队用 card.json 拉取 WB 特征表。"""
        self._specs_controller.enqueue(nm_id)

    @staticmethod
    def _wb_normalize_pasted_cookie_header(raw: str) -> str:
        return _wb_normalize_cookie_header_plain(raw)

    def _wb_status_bar_safe(self, msg: str, ms: int) -> None:
        try:
            self.statusBar().showMessage(msg, ms)
        except Exception:
            pass

    def _wb_probe_v4_list_after_cookie(self, nm_for_fetch: str, *, verb_past: str) -> None:
        """后台试拉 v4/list；verb_past 用于状态栏，如「已同步」「已导入」。"""
        start_v4_list_probe_after_cookie(
            nm_for_fetch=nm_for_fetch,
            verb_past=verb_past,
            status_bar_show=self._wb_status_bar_safe,
        )

    def _push_wb_cookie_to_web(self, cookie: str, source: str = "desktop_push") -> None:
        """将 Cookie 推送到本机 Web 端按当前登录用户存放（后台线程）。"""
        ck = (cookie or "").strip()
        if not ck:
            return
        tok = self._desktop_session_token_for_web_sync()
        if not tok:
            print("[WB Cookie] 推送 Web 跳过：无桌面登录 token", flush=True)
            return
        last_meta = getattr(self, "_wb_cookie_pushed_meta", None) or (None, None)

        def _do_push():
            res = _wb_http_push_wb_cookie(tok, ck, source=source)
            if isinstance(res, dict) and res.get("ok"):
                self._wb_cookie_pushed_meta = (ck, source)
                print(
                    f"[WB Cookie] 推送 Web 成功（source={source}，{len(ck)} 字节）",
                    flush=True,
                )
            else:
                err = (res or {}).get("error") if isinstance(res, dict) else "unknown"
                print(f"[WB Cookie] 推送 Web 失败: {err}", flush=True)

        # 同 Cookie + 同来源连续重发跳过，减少噪声
        if last_meta == (ck, source):
            return
        threading.Thread(target=_do_push, daemon=True).start()

    def _wb_cookie_auto_push_tick(self) -> None:
        """周期性静默同步 Cookie 并推送到 Web（不弹对话框、不写 wb_config.json）。"""
        prof = getattr(self, "_wb_profile", None)
        if prof is None:
            return
        if getattr(self, "_wb_cookie_sync_busy", False):
            return
        page = self.webview.page() if getattr(self, "webview", None) else None
        cache = dict(getattr(self, "_wb_session_cookie_by_name", {}) or {})

        def _on_done(header: str) -> None:
            h = (header or "").strip()
            if not h:
                return
            # 同步到运行时（与手动 Sync 一致），方便 Python 侧任何 fallback 使用
            try:
                set_wb_cookie_runtime(h)
            except Exception:
                pass
            self._push_wb_cookie_to_web(h, source="desktop_auto")

        try:
            schedule_collect_wb_cookie_header(
                prof, _on_done, page=page, session_cookie_cache=cache, timeout_ms=4500
            )
        except Exception as e:
            print(f"[WB Cookie] 自动推送 tick 异常: {e}", flush=True)

    def _on_import_wb_cookie_clicked(self):
        run_wb_cookie_import_flow(
            WbCookieImportBindings(
                parent=self,
                get_initial_cookie=lambda: get_wb_cookie_for_www() or "",
                normalize_cookie=self._wb_normalize_pasted_cookie_header,
                set_cookie_runtime=set_wb_cookie_runtime,
                save_cookie_to_config=save_wb_cookie,
                get_nm_for_v4_probe=lambda: self._parse_nm_from_input(self.wb_detail_test_input.text())
                or "681383048",
                start_v4_list_probe=lambda nm, vp: self._wb_probe_v4_list_after_cookie(nm, verb_past=vp),
                status_bar_show=self._wb_status_bar_safe,
                push_cookie_to_web=self._push_wb_cookie_to_web,
            )
        )

    def _on_sync_wb_cookie_clicked(self):
        start_wb_cookie_sync_flow(
            WbCookieSyncBindings(
                parent=self,
                get_webengine_profile=lambda: getattr(self, "_wb_profile", None),
                get_cookie_sync_busy=lambda: self._wb_cookie_sync_busy,
                set_cookie_sync_busy=lambda v: setattr(self, "_wb_cookie_sync_busy", v),
                schedule_collect_cookie_header=schedule_collect_wb_cookie_header,
                set_cookie_runtime=set_wb_cookie_runtime,
                get_nm_for_v4_probe=lambda: self._parse_nm_from_input(self.wb_detail_test_input.text())
                or "681383048",
                start_v4_list_probe=lambda nm, vp: self._wb_probe_v4_list_after_cookie(nm, verb_past=vp),
                status_bar_show=self._wb_status_bar_safe,
                get_webengine_page=lambda: self.webview.page()
                if getattr(self, "webview", None)
                else None,
                get_session_cookie_cache=lambda: dict(
                    getattr(self, "_wb_session_cookie_by_name", {}) or {}
                ),
                save_cookie_to_config=save_wb_cookie,
                push_cookie_to_web=self._push_wb_cookie_to_web,
            )
        )

    def _on_wb_seller_catalog_pull_clicked(self, seller_referer_url: str):
        """
        卖家店铺页：拉取 __internal 目录全部分页 nmID，再按关键词采集同款规则入库（不走列队）。
        """
        ref = (seller_referer_url or "").strip()
        if not ref:
            return
        if getattr(self, "_wb_search_collect_busy", False):
            QMessageBox.warning(
                self,
                "拉取",
                "当前仍有采集任务在执行（地址栏列队或另一项整店），请等待结束后再试。",
            )
            return
        sp_sid, _ = parse_wb_seller_supplier_url(ref)
        kw_label = f"整店 seller={sp_sid}" if sp_sid is not None else "整店"
        self._wb_reset_specs_extract_session()
        self._browser_search_pause_requested = False
        self._wb_search_collect_busy = True
        self._set_browser_search_running_ui(True)
        self._browser_search_running_rows = [
            {
                "keyword": kw_label,
                "pages": 0,
                "url": ref,
                "status": "采集中",
                "nm_count": None,
            }
        ]
        self._refresh_browser_search_queue_table()
        self._append_collect_log(f"── 整店拉取开始：{ref}（目录全部分页 → 详情+同款） ──")
        print(f"[wb_seller_collect] 整店开始 url={ref}", flush=True)

        def work():
            _sig = self._wb_search_collect_signals
            emit_log = lambda m: _sig.log_line.emit(m)
            results: list[dict] = []
            try:
                collect_uid = self._desktop_collect_auth_user_id()
            except Exception:
                collect_uid = None
            try:
                _sig.log_line.emit(f"整店：请求卖家目录 API（分页直至无更多）…")
                raw_list, note_list, pages_fetched = collect_seller_catalog_nm_ids_all_pages(
                    ref, timeout_per_page=25.0, log=emit_log
                )
                seen_local: set[int] = set()
                list_dedup: list[int] = []
                for x in raw_list or []:
                    try:
                        xi = int(x)
                    except (TypeError, ValueError):
                        continue
                    if xi not in seen_local:
                        seen_local.add(xi)
                        list_dedup.append(xi)
                if not list_dedup:
                    note_out = _collect_note_append_cookie_hint(
                        (note_list or "").strip() or "目录未返回 nmID"
                    )
                    _sig.log_line.emit(f"整店：{note_out}")
                    results.append(
                        {
                            "url": ref,
                            "pages": int(pages_fetched or 0),
                            "ids": [],
                            "note": note_out,
                            "keyword": kw_label,
                            "detail_saved": 0,
                        }
                    )
                else:
                    _sig.log_line.emit(
                        f"整店：目录共 {len(list_dedup)} 个 nm（{pages_fetched} 页），开始详情+同款 …"
                    )
                    existing_db = collected_products_existing_nm_ids(list_dedup)
                    # 三态去重：见关键词分支同款注释
                    have_in_my_box = user_items_existing_nm_ids(collect_uid, list_dedup) if collect_uid else set()
                    to_detail = [nm for nm in list_dedup if nm not in existing_db]
                    to_claim = [nm for nm in list_dedup if nm in existing_db and nm not in have_in_my_box]
                    fully_skip_count = len([nm for nm in list_dedup if nm in existing_db and nm in have_in_my_box])
                    claimed_count = 0
                    if to_claim and collect_uid:
                        try:
                            ok_c, msg_c, out_c = batch_import_master_to_user_items(
                                to_claim, auth_user_id=collect_uid
                            )
                            if ok_c:
                                claimed_count = int((out_c or {}).get("imported") or 0)
                            else:
                                _sig.log_line.emit(f"整店：自动认领失败：{msg_c}")
                        except Exception as _e_claim:
                            _sig.log_line.emit(f"整店：自动认领异常：{_e_claim}")
                    if fully_skip_count or claimed_count:
                        _sig.log_line.emit(
                            f"整店："
                            f"采集箱已有 {fully_skip_count} 个跳过，"
                            f"市场已有自动认领 {claimed_count} 个，"
                            f"待详情 {len(to_detail)} 个"
                        )
                    detail_saved, detail_fail, detail_skip_price, detail_variant_extra = (
                        self._run_keyword_collect_details_for_nm_list(
                            to_detail,
                            existing_db,
                            collect_entry_value=ref,
                            collect_entry_type="seller_page",
                            log=emit_log,
                        )
                    )
                    parts = [
                        (note_list or "").strip(),
                        f"目录去重后 {len(list_dedup)}",
                        f"采集箱已有 {fully_skip_count} 个跳过",
                        f"市场已有自动认领 {claimed_count} 个",
                        f"详情入库成功 {detail_saved}",
                    ]
                    if detail_variant_extra:
                        parts.append(f"同款补充采集 {detail_variant_extra}")
                    if detail_skip_price:
                        parts.append(f"详情无有效价格跳过 {detail_skip_price}")
                    if detail_fail:
                        parts.append(f"详情失败 {detail_fail}")
                    note_out = _collect_note_append_cookie_hint(
                        "；".join(p for p in parts if p)
                    )
                    _sig.log_line.emit(f"整店完成：{note_out or '（无摘要）'}")
                    results.append(
                        {
                            "url": ref,
                            "pages": int(pages_fetched or 0),
                            "ids": list(raw_list) if isinstance(raw_list, list) else [],
                            "note": note_out,
                            "keyword": kw_label,
                            "detail_saved": detail_saved,
                        }
                    )
            except Exception as e:
                _sig.log_line.emit(f"整店异常：{e}")
                results.append(
                    {
                        "url": ref,
                        "pages": 0,
                        "ids": [],
                        "note": f"整店异常: {e}",
                        "keyword": kw_label,
                        "detail_saved": 0,
                    }
                )
            hist_entries, save_payload, log_lines, all_fail, total_dedup = (
                _finalize_browser_search_batch_data(results)
            )
            run_id, dberr = None, ""
            if save_payload:
                run_id, dberr = save_browser_search_catalog_batch(save_payload)
            dberr_s = dberr if isinstance(dberr, str) else str(dberr or "")
            _sig.batch_finished.emit(
                {
                    "results": results,
                    "hist_entries": hist_entries,
                    "log_lines": log_lines,
                    "all_fail": all_fail,
                    "total_dedup": total_dedup,
                    "run_id": run_id,
                    "dberr": dberr_s,
                }
            )

        threading.Thread(target=work, daemon=True, name="wb-seller-catalog").start()

    def _on_wb_detail_test_clicked(self):
        """单品：拉 basket card.json 入库（含同款）；店铺链接：整店目录 + 同款规则批量入库。"""
        raw_in = (self.wb_detail_test_input.text() or "").strip()
        _sp_sid, seller_ref = parse_wb_seller_supplier_url(raw_in)
        if _sp_sid is not None and seller_ref:
            self._on_wb_seller_catalog_pull_clicked(seller_ref)
            return
        if not self.webview:
            return
        nm_id = self._parse_nm_from_input(raw_in)
        if not nm_id:
            try:
                self.statusBar().showMessage(
                    "请输入 nmID、商品详情链接，或卖家店铺链接（…/seller/数字）",
                    6000,
                )
            except Exception:
                pass
            return

        self._wb_reset_specs_extract_session()

        def _tip(msg: str):
            print(f"[WB card] nm={nm_id} {msg}", flush=True)
            try:
                self.statusBar().showMessage(msg, 8000)
            except Exception:
                pass

        self._wb_detail_nm_queue = []
        self._wb_detail_primary_root = None
        try:
            current_url = self.webview.url().toString()
        except Exception:
            current_url = ""
        if self._is_wb_domain(current_url):
            _tip("已触发（含同款）：正在拉取 card.json，请稍候…")
            self._run_wb_detail_test(nm_id, all_skus_first_json_discover=True)
        else:
            _tip("当前非 WB 页：正在打开 wildberries.ru，加载完成后自动拉 card…")
            self._wb_detail_test_pending_nm = nm_id
            self._wb_detail_pending_discover_after_home = True
            self.webview.setUrl(QUrl("https://www.wildberries.ru/"))

    def _on_webview_load_finished(self, ok: bool):
        """页面加载完成后：从首页进入时触发含同款首包；否则处理 pending 的拉取（同为含同款流程）。"""
        if not ok:
            return
        if not self.webview:
            return
        # 多标签：仅当前可见 tab 触发后续的页面 JS 注入；否则后台 tab 的 load 会去操作错的 webview。
        try:
            sender = self.sender()
        except Exception:
            sender = None
        if sender is not None and sender is not self.webview:
            return

        url = ""
        try:
            url = self.webview.url().toString()
        except Exception:
            pass
        if not self._is_wb_domain(url):
            return

        self._wb_schedule_fx_overlay_scan(320, followups=True)

        if self._wb_detail_pending_discover_after_home and self._wb_detail_test_pending_nm:
            nm_id = self._wb_detail_test_pending_nm
            self._wb_detail_test_pending_nm = None
            self._wb_detail_pending_discover_after_home = False
            self._run_wb_detail_test(nm_id, all_skus_first_json_discover=True)
            return

        if not self._wb_detail_test_pending_nm:
            return
        nm_id = self._wb_detail_test_pending_nm
        self._wb_detail_test_pending_nm = None
        self._run_wb_detail_test(nm_id, all_skus_first_json_discover=True)

    def _desktop_collect_auth_user_id(self) -> int | None:
        """当前桌面登录用户 wb_users.id；写入个人采集箱，避免与 resolve_wb_sync_user_id 串号。"""
        u = getattr(self, "_auth_user", None)
        if not isinstance(u, dict):
            return None
        try:
            v = int(u.get("id"))
            return v if v > 0 else None
        except (TypeError, ValueError):
            return None

    def _wb_detail_card_worker_result(
        self,
        nm_id: str,
        all_skus_first_json_discover: bool,
        *,
        source_platform: str = "wb",
        collect_entry_type: str | None = "manual",
        collect_entry_value: str | None = None,
    ) -> dict:
        """后台线程：card.json → product_dict、主图、写库（实现见 services.detail_card_worker）。"""
        return _wb_detail_card_worker_mod.detail_card_worker_result(
            nm_id,
            all_skus_first_json_discover,
            detail_primary_root=getattr(self, "_wb_detail_primary_root", None),
            source_platform=source_platform,
            collect_entry_type=collect_entry_type,
            collect_entry_value=collect_entry_value,
            auth_user_id=self._desktop_collect_auth_user_id(),
        )

    def _wb_detail_v4_apply_after_worker(
        self,
        nm_id: str,
        all_skus_first_json_discover: bool,
        payload: dict,
        run_next_in_queue,
    ) -> None:
        """主线程：打印日志、排队商详参数、继续同款队列或下一 nm（逻辑见 services.detail_card_apply）。"""
        cbs = DetailApplyCallbacks(
            run_next_in_queue=run_next_in_queue,
            set_detail_primary_root=lambda v: setattr(self, "_wb_detail_primary_root", v),
            set_detail_nm_queue=lambda q: setattr(self, "_wb_detail_nm_queue", q),
            start_parallel_variant_fetch=self._wb_start_parallel_variant_fetch,
            status_bar_show=self._wb_status_bar_safe,
            enqueue_specs_extract=self._wb_enqueue_specs_extract,
        )
        apply_detail_worker_payload(nm_id, all_skus_first_json_discover, payload, cbs)

    def _wb_start_parallel_variant_fetch(self, nm_ids: list) -> None:
        """
        同款多个 nm：并行 HTTP 拉各 nm 的 basket card.json 并写库（纯 Python，不经过 v4/detail）。
        线程数：环境变量 WB_V4_PARALLEL（默认 6，最大 16）。
        """
        raw = [str(x).strip() for x in (nm_ids or []) if str(x).strip().isdigit()]
        seen: set[str] = set()
        ordered: list[str] = []
        for s in raw:
            if s not in seen:
                seen.add(s)
                ordered.append(s)
        if not ordered:
            return
        n = len(ordered)
        workers = self._wb_v4_parallel_max_workers(n)
        print(
            f"[WB 同款全部SKU] 并行拉取 card.json：{n} 个 nm，并发={workers} "
            f"（WB_V4_PARALLEL 可调）",
            flush=True,
        )
        try:
            self.statusBar().showMessage(
                f"同款全部SKU：并行 card.json ×{n}（{workers} 线程）…", 12000
            )
        except Exception:
            pass

        try:
            _wb_card_map.prefetch_v4_list_cache_for_nm_ids(ordered)
        except Exception as e:
            print(f"[WB 同款全部SKU] v4 预取异常: {e}", flush=True)

        def _fetch_one(nm: str):
            try:
                payload = self._wb_detail_card_worker_result(nm, False)
                act = payload.get("action")
                if act in ("saved", "skip_no_price"):
                    return nm, payload, ""
                err = payload.get("snippet") or payload.get("err") or str(act or "save failed")
                return nm, None, str(err or "save failed")
            except Exception as e:
                return nm, None, repr(e)

        def _batch():
            results: list[tuple] = []
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_fetch_one, nm) for nm in ordered]
                for fut in as_completed(futs):
                    results.append(fut.result())
            rank = {s: i for i, s in enumerate(ordered)}
            results.sort(key=lambda t: rank.get(str(t[0]), 9999))
            QTimer.singleShot(0, partial(self._wb_apply_parallel_variant_results, results))

        threading.Thread(target=_batch, daemon=True).start()

    def _wb_apply_parallel_variant_results(self, results: list) -> None:
        """主线程：日志 + 商详参数队列；清空同款 nm 队列。"""
        ok = 0
        for item in results:
            if not isinstance(item, tuple) or len(item) != 3:
                continue
            nm, payload, err = item
            nm = str(nm).strip()
            if err or payload is None:
                print(f"[WB 同款全部SKU] nm={nm} 并行拉取失败: {err}", flush=True)
                continue
            if not isinstance(payload, dict):
                continue
            self._wb_detail_v4_apply_after_worker(nm, False, payload, lambda: None)
            ok += 1
        self._wb_detail_nm_queue = []
        print(
            f"[WB 同款全部SKU] 并行批次结束：成功 {ok}/{len(results)}，本款流程结束",
            flush=True,
        )
        try:
            self.statusBar().showMessage(f"同款全部SKU：并行完成 {ok}/{len(results)}", 8000)
        except Exception:
            pass

    def _run_wb_detail_test(self, nm_id: str, all_skus_first_json_discover: bool = False):
        """后台线程 HTTP 拉 basket card.json 并入库（不请求 v4/detail，不依赖浏览器注入）。"""
        def _run_next_in_queue():
            """若正在拉「同款全部SKU」，从队列移除当前 nm 并拉下一个。"""
            queue = getattr(self, "_wb_detail_nm_queue", None)
            if not queue or len(queue) == 0:
                return
            queue = [x for x in queue if str(x) != str(nm_id)]
            self._wb_detail_nm_queue = queue
            if queue:
                next_nm = queue[0]
                print(f"[WB 同款全部SKU] 继续拉取 {next_nm}，剩余 {len(queue)} 个", flush=True)
                self._run_wb_detail_test(next_nm)
            else:
                print(f"[WB 同款全部SKU] 本商品全部 SKU 已拉取完毕", flush=True)
                self._wb_detail_nm_queue = []

        def _worker():
            try:
                payload = self._wb_detail_card_worker_result(
                    nm_id,
                    all_skus_first_json_discover,
                    source_platform="wb",
                    collect_entry_type="manual",
                    collect_entry_value=str(nm_id),
                )
            except Exception as e:
                payload = {"action": "exception", "err": repr(e)}
            QTimer.singleShot(
                0,
                partial(
                    self._wb_detail_v4_apply_after_worker,
                    nm_id,
                    all_skus_first_json_discover,
                    payload,
                    _run_next_in_queue,
                ),
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _activate_web_admin_embed_page(self, html_path: str) -> None:
        """各 Web 侧栏项共用 web_admin_view，按 html 路径切换 URL 并同步桌面 token。"""
        hp = (html_path or "").strip().lstrip("/")
        wv = getattr(self, "web_admin_view", None)
        if wv is None:
            return
        target = _wb_web_embed_page(hp)
        try:
            u = wv.url().toString() or ""
        except Exception:
            u = ""
        if not u or u in ("about:blank", "chrome://qt/"):
            try:
                wv.setUrl(QUrl(target))
            except Exception:
                pass
        else:
            try:
                cur = u.split("#")[0]
            except Exception:
                cur = u
            if cur != target:
                try:
                    wv.setUrl(QUrl(target))
                except Exception:
                    pass

    def _on_top_nav_clicked(self, idx: int):
        """顶部导航按钮：切换 stacked 页；Web 项共用 content_stack 索引 1 的 web_admin_view。"""
        stack_collect = 0
        stack_web = 1
        meta = getattr(self, "_top_nav_meta", None)
        if not meta or idx < 0 or idx >= len(meta):
            return
        kind, html_path = meta[idx]
        for i, b in enumerate(getattr(self, "_top_nav_buttons", []) or []):
            try:
                b.setChecked(i == idx)
            except Exception:
                pass
        if kind == "collect":
            self.content_stack.setCurrentIndex(stack_collect)
        elif kind == "web" and html_path:
            self.content_stack.setCurrentIndex(stack_web)
            self._activate_web_admin_embed_page(html_path)
        # 切页后同步顶部地址栏、上一页/下一页可用态、新建标签按钮可用态
        self._sync_topbar_url_from_current_webview()
        self._sync_topbar_history_buttons()
        nt_btn = getattr(self, "_topbar_new_tab_btn", None)
        if nt_btn is not None:
            nt_btn.setEnabled(kind in ("collect", "web"))

    def _current_topbar_webview(self):
        """返回当前可见页对应的 QWebEngineView（采集管理 / web 管理），不可用时 None。"""
        try:
            idx = self.content_stack.currentIndex()
        except Exception:
            return None
        if idx == 0:
            return getattr(self, "webview", None)
        if idx == 1:
            return getattr(self, "web_admin_view", None)
        return None

    def _sync_topbar_url_from_current_webview(self):
        """把顶部地址栏文本对齐到当前 WebView 的 URL。用户正在编辑时不覆盖。"""
        edit = getattr(self, "_top_url_edit", None)
        if edit is None:
            return
        if getattr(self, "_top_url_edit_user_editing", False):
            return
        wv = self._current_topbar_webview()
        url_s = ""
        if wv is not None:
            try:
                url_s = wv.url().toString() or ""
            except Exception:
                url_s = ""
        if url_s in ("about:blank", "chrome://qt/"):
            url_s = ""
        try:
            edit.blockSignals(True)
            edit.setText(url_s)
        finally:
            edit.blockSignals(False)

    def _sync_topbar_history_buttons(self):
        """根据当前 WebView 的历史栈启停「上一页 / 下一页」。"""
        wv = self._current_topbar_webview()
        can_back = False
        can_fwd = False
        if wv is not None:
            try:
                hist = wv.history()
                can_back = bool(hist.canGoBack())
                can_fwd = bool(hist.canGoForward())
            except Exception:
                pass
        bk = getattr(self, "_topbar_back_btn", None)
        fw = getattr(self, "_topbar_forward_btn", None)
        if bk is not None:
            bk.setEnabled(can_back)
        if fw is not None:
            fw.setEnabled(can_fwd)

    def _on_topbar_new_tab_clicked(self):
        """顶部「新建标签」：按当前页新建对应标签。"""
        try:
            idx = self.content_stack.currentIndex()
        except Exception:
            idx = 0
        try:
            if idx == 1:
                self._make_web_admin_tab(_wb_web_admin_embed_url(), focus=True)
            else:
                self._make_browser_tab(DEFAULT_WB_SELLER_URL, focus=True)
        except Exception:
            pass

    def _on_topbar_back_clicked(self):
        wv = self._current_topbar_webview()
        if wv is None:
            return
        try:
            wv.back()
        except Exception:
            pass

    def _on_topbar_forward_clicked(self):
        wv = self._current_topbar_webview()
        if wv is None:
            return
        try:
            wv.forward()
        except Exception:
            pass

    def _on_topbar_refresh_clicked(self):
        """顶部「刷新」：重载当前可见 WebView（采集管理 / web 管理 都生效）。"""
        wv = self._current_topbar_webview()
        if wv is None:
            return
        try:
            wv.reload()
        except Exception:
            pass

    def _on_topbar_url_open(self):
        """顶部「打开」/ 回车：把地址栏 URL 加载到当前可见 WebView。
        采集管理页与 web 管理页都直接 setUrl 当前 view，不再写左侧 url_edit
        ——左侧那个是采集种子专用，跟浏览器导航解耦。"""
        edit = getattr(self, "_top_url_edit", None)
        if edit is None:
            return
        raw = (edit.text() or "").strip()
        if not raw:
            return
        # 用户输入完成后允许后续 urlChanged 再次回填
        self._top_url_edit_user_editing = False
        try:
            idx = self.content_stack.currentIndex()
        except Exception:
            idx = -1
        if idx == 0:
            # 采集管理 tab：保留 WB 汉转俄拦截 + URL 规范化（_go_url 里的同款逻辑）
            url = _wb_canonicalize_navigation_url(raw)
            if self._wb_zh_maybe_start_chinese_search_translate(url, reason="topbar-address-bar-open"):
                return
            wv = self.webview
            if wv is not None:
                try:
                    wv.setUrl(QUrl(url))
                except Exception:
                    pass
            return
        if idx == 1:
            wv = getattr(self, "web_admin_view", None)
            if wv is None:
                return
            url = _wb_canonicalize_navigation_url(raw)
            try:
                wv.setUrl(QUrl(url))
            except Exception:
                pass

    def _on_topbar_open_external_clicked(self):
        """顶部「系统浏览器打开」：打开当前可见 WebView 的 URL；
        当前页没合法 URL 时回退到本机 web 管理入口。"""
        wv = self._current_topbar_webview()
        if wv is not None:
            try:
                us = wv.url().toString() or ""
                if us and us not in ("about:blank", "chrome://qt/"):
                    QDesktopServices.openUrl(QUrl(us))
                    return
            except Exception:
                pass
        QDesktopServices.openUrl(QUrl(WB_WEB_ADMIN_ENTRY_URL))

    def _on_any_webview_url_changed(self, _qurl):
        """任一内嵌 WebView 的 URL 变了：若是当前可见页，刷新顶部地址栏与历史按钮。"""
        self._sync_topbar_url_from_current_webview()
        self._sync_topbar_history_buttons()

    # ───────── 收藏夹（按账号服务端同步，走 wbweb /api/user/bookmarks）─────────
    # 设计：UI 永远只读「本地 JSON 缓存」，开菜单/管理对话框都瞬开；
    # 任何写操作先乐观更新缓存 + 持久化，再后台线程发 HTTP 同步到服务端；
    # 启动 / 切账号 / 用户主动「重试」时触发一次后台全量拉取覆盖缓存。
    def _bookmarks_cache_dir(self) -> str:
        try:
            base = _wbweb_logs_dir()
        except Exception:
            base = os.path.dirname(os.path.abspath(__file__))
        return base

    def _bookmarks_cache_path(self) -> str:
        uid = 0
        try:
            u = getattr(self, "_auth_user", None)
            if isinstance(u, dict):
                uid = int(u.get("id") or 0)
        except Exception:
            uid = 0
        return os.path.join(self._bookmarks_cache_dir(), f"wb_bookmarks_cache_{uid}.json")

    def _bookmarks_load_cache_from_disk(self) -> list[dict]:
        path = self._bookmarks_cache_path()
        try:
            with open(path, "r", encoding="utf-8") as f:
                obj = json.load(f) or {}
            arr = obj.get("items")
            if isinstance(arr, list):
                return [b for b in arr if isinstance(b, dict) and b.get("url")]
        except FileNotFoundError:
            pass
        except Exception as e:
            _desktop_log(f"[bookmarks] load cache failed: {e!r}")
        return []

    def _bookmarks_save_cache_to_disk(self, items: list[dict]) -> None:
        path = self._bookmarks_cache_path()
        try:
            uid = 0
            u = getattr(self, "_auth_user", None)
            if isinstance(u, dict):
                uid = int(u.get("id") or 0)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {"user_id": uid, "items": items, "saved_at": datetime.now().isoformat()},
                    f, ensure_ascii=False,
                )
        except Exception as e:
            _desktop_log(f"[bookmarks] save cache failed: {e!r}")

    def _bookmarks_get_cache(self) -> list[dict]:
        if getattr(self, "_bookmarks_cache_items", None) is None:
            self._bookmarks_cache_items = self._bookmarks_load_cache_from_disk()
        # 永远返回副本避免外部 mutate
        return list(self._bookmarks_cache_items or [])

    def _bookmarks_set_cache(self, items: list[dict]) -> None:
        self._bookmarks_cache_items = list(items or [])
        self._bookmarks_save_cache_to_disk(self._bookmarks_cache_items)

    def _bookmarks_async_full_refresh(self) -> None:
        """后台线程拉服务端权威数据，成功后覆盖本地缓存。失败静默 + 写日志。"""
        if getattr(self, "_bookmarks_refresh_busy", False):
            return
        self._bookmarks_refresh_busy = True

        def _do_get():
            return self._bookmarks_api_request("GET", "/api/user/bookmarks")

        def _on_done(res):
            self._bookmarks_refresh_busy = False
            if not isinstance(res, tuple) or len(res) != 2:
                return
            resp, err = res
            if resp is None:
                _desktop_log(f"[bookmarks] async refresh failed: {err}")
                return
            if not resp.get("ok"):
                _desktop_log(f"[bookmarks] async refresh ok=false: {resp.get('error') or err}")
                return
            arr = resp.get("bookmarks")
            if not isinstance(arr, list):
                return
            items = [b for b in arr if isinstance(b, dict) and b.get("url")]
            self._bookmarks_set_cache(items)

        run_in_background(_do_get, on_done=_on_done)

    def _bookmarks_optimistic_add(self, url: str, title: str) -> dict:
        """本地立即插入（乐观更新）；返回新条目。后台 POST 完成后会用真实 id 替换。"""
        items = self._bookmarks_get_cache()
        url_n = (url or "").strip()
        title_n = (title or "").strip()
        # 同 URL 去重：已在本地缓存里就直接返回它（不再追加）
        for it in items:
            if (it.get("url") or "").strip() == url_n:
                if title_n and not (it.get("title") or "").strip():
                    it["title"] = title_n
                self._bookmarks_set_cache(items)
                return it
        # 临时 id：用负的 -now_ms，便于后续区分服务端真实 id（>0）
        import time as _t
        tmp_id = -int(_t.time() * 1000)
        new_item = {
            "id": tmp_id,
            "title": title_n,
            "url": url_n,
            "sort_order": (items[-1].get("sort_order") if items else 0) + 1,
            "created_at": datetime.now().isoformat(),
            "_pending": True,
        }
        items.append(new_item)
        self._bookmarks_set_cache(items)
        return new_item

    def _bookmarks_async_post_add(self, item: dict) -> None:
        """乐观插入后，后台真正发 POST；成功就把 tmp_id 换成 server id。"""
        url_n = (item.get("url") or "").strip()
        title_n = (item.get("title") or "").strip()
        tmp_id = int(item.get("id") or 0)

        def _do_post():
            return self._bookmarks_api_request(
                "POST", "/api/user/bookmarks", {"url": url_n, "title": title_n}
            )

        def _on_done(res):
            if not isinstance(res, tuple) or len(res) != 2:
                return
            resp, err = res
            if resp is None or not resp.get("ok"):
                _desktop_log(f"[bookmarks] async POST add failed: {err or (resp or {}).get('error')}")
                # 不强制回滚：保留本地缓存，下次后台 refresh 时若服务端真没有，会被覆盖
                return
            real_id = int(resp.get("id") or 0)
            if real_id <= 0:
                return
            items = self._bookmarks_get_cache()
            for it in items:
                if int(it.get("id") or 0) == tmp_id:
                    it["id"] = real_id
                    it.pop("_pending", None)
                    break
            self._bookmarks_set_cache(items)

        run_in_background(_do_post, on_done=_on_done)

    def _bookmarks_optimistic_update(
        self, bookmark_id: int, *, title: str | None = None, url: str | None = None
    ) -> dict | None:
        """本地缓存里就地改 title / url；title 或 url 为 None 表示该字段不变。返回更新后的条目。"""
        items = self._bookmarks_get_cache()
        bid = int(bookmark_id)
        new_url = (url or "").strip() if url is not None else None
        new_title = (title or "").strip() if title is not None else None
        # 改 URL 时本地也做一次去重保护：若新 URL 已被另一行占了，拒绝
        if new_url is not None:
            for it in items:
                if int(it.get("id") or 0) != bid and (it.get("url") or "").strip() == new_url:
                    return None
        target = None
        for it in items:
            if int(it.get("id") or 0) == bid:
                if new_url is not None:
                    it["url"] = new_url
                if new_title is not None:
                    it["title"] = new_title
                target = it
                break
        if target is not None:
            self._bookmarks_set_cache(items)
        return target

    def _bookmarks_async_post_update(
        self, bookmark_id: int, *, title: str | None = None, url: str | None = None
    ) -> None:
        """乐观更新后，后台真正发 POST /api/user/bookmarks/update；失败仅写日志（不强行回滚）。"""
        bid = int(bookmark_id)
        # 临时 id（来自尚未上报服务端的乐观新增项）：直接转成「先撤掉旧的、再加新的」方案不必要复杂，
        # 这里跳过 update —— 等待原始 POST add 完成时它会用最新 title/url 上报（其实它早已固定，
        # 所以更稳妥的语义：tmp_id 的更新留到下次后台 refresh 由用户感知）。
        if bid <= 0:
            return
        body: dict = {"id": bid}
        if title is not None:
            body["title"] = title
        if url is not None:
            body["url"] = url
        if len(body) <= 1:
            return

        def _do_post():
            return self._bookmarks_api_request("POST", "/api/user/bookmarks/update", body)

        def _on_done(res):
            if not isinstance(res, tuple) or len(res) != 2:
                return
            resp, err = res
            if resp is None or not resp.get("ok"):
                _desktop_log(
                    f"[bookmarks] async POST update id={bid} failed: "
                    f"{err or (resp or {}).get('error')}"
                )

        run_in_background(_do_post, on_done=_on_done)

    def _bookmarks_optimistic_delete(self, bookmark_id: int) -> dict | None:
        items = self._bookmarks_get_cache()
        removed = None
        out = []
        for it in items:
            if int(it.get("id") or 0) == int(bookmark_id):
                removed = it
                continue
            out.append(it)
        if removed is not None:
            self._bookmarks_set_cache(out)
        return removed

    def _bookmarks_async_post_delete(self, bookmark_id: int, removed_item: dict | None) -> None:
        bid = int(bookmark_id)
        # tmp_id（<=0）从未到达过服务端，无需 POST 删除
        if bid <= 0:
            return

        def _do_post():
            return self._bookmarks_api_request(
                "POST", "/api/user/bookmarks/delete", {"id": bid}
            )

        def _on_done(res):
            if not isinstance(res, tuple) or len(res) != 2:
                return
            resp, err = res
            if resp is None or not resp.get("ok"):
                _desktop_log(f"[bookmarks] async POST delete failed: {err or (resp or {}).get('error')}")
                # 回滚：把刚刚乐观删除的条目放回缓存
                if removed_item is not None:
                    items = self._bookmarks_get_cache()
                    if not any(int(x.get("id") or 0) == bid for x in items):
                        items.append(removed_item)
                        items.sort(key=lambda x: int(x.get("sort_order") or 0))
                        self._bookmarks_set_cache(items)

        run_in_background(_do_post, on_done=_on_done)

    def _bookmarks_api_request(
        self, method: str, path: str, body: dict | None = None, *, timeout: float = 6.0
    ) -> tuple[dict | None, str]:
        """对 wbweb 本机 API 发一次带 X-Session-Token 的请求。
        返回 (json_dict_or_None, error_message)：
        - 成功 → (dict, "")
        - 失败 → (None, "可读错误说明")
        把失败原因显式返回是为了让 UI 区分「无收藏」和「请求失败」。"""
        tok = (self._desktop_session_token_for_web_sync() or "").strip()
        if not tok:
            return None, "桌面未拿到登录 token（请重新登录后再试）"
        try:
            base = urlparse(WB_WEB_ADMIN_LOCAL_URL)
            url = f"{base.scheme}://{base.netloc}{path}"
        except Exception as e:
            return None, f"URL 拼接失败：{e!r}"
        data_bytes = None
        headers = {"X-Session-Token": tok, "Accept": "application/json"}
        if body is not None:
            try:
                data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json; charset=utf-8"
            except Exception as e:
                return None, f"请求体序列化失败：{e!r}"
        try:
            req = urllib.request.Request(url, data=data_bytes, method=method.upper(), headers=headers)
            with urllib.request.urlopen(req, timeout=max(0.5, float(timeout))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                code = int(getattr(resp, "status", None) or resp.getcode() or 0)
        except urllib.error.HTTPError as he:
            try:
                raw = (he.read() or b"").decode("utf-8", errors="replace")
            except Exception:
                raw = ""
            _desktop_log(f"[bookmarks] {method} {path} HTTP {he.code}: {raw[:300]}")
            return None, f"HTTP {he.code}：{raw[:200] or he.reason or '后端返回错误'}"
        except Exception as e:
            _desktop_log(f"[bookmarks] {method} {path} failed: {e!r}")
            return None, f"请求失败：{e!r}（本机 8765 是否启动？）"
        try:
            obj = json.loads(raw) if raw else {}
        except Exception as e:
            return None, f"响应非 JSON（HTTP {code}）：{raw[:200]} / {e!r}"
        if not isinstance(obj, dict):
            return None, f"响应非对象（HTTP {code}）：{raw[:200]}"
        return obj, ""

    def _on_topbar_star_clicked(self):
        """顶部「★ 收藏」按钮：本地立即入缓存（瞬时响应），后台异步同步到服务端。"""
        url, title = self._current_view_url_and_title()
        if not url:
            QMessageBox.information(self, "收藏夹", "当前页面没有可收藏的 URL（about:blank 或空白页）。")
            return
        new_item = self._bookmarks_optimistic_add(url, title)
        # 后台同步到服务端；UI 不等
        self._bookmarks_async_post_add(new_item)
        # 反馈：按钮短暂变成「✓ 已收藏」，1.6s 后还原；同时状态栏写一条
        btn = getattr(self, "_topbar_star_btn", None)
        if btn is not None:
            try:
                btn.setText("✓ 已收藏")
                btn.setEnabled(False)
                QTimer.singleShot(1600, lambda b=btn: (b.setText("★ 收藏"), b.setEnabled(True)))
            except Exception:
                pass
        try:
            self.statusBar().showMessage(f"已加入收藏夹：{title or url}", 4000)
        except Exception:
            pass

    # ───────── 清除缓存（Chrome「删除浏览数据」对应物）─────────
    # ───────── ⋮ 更多菜单（代理 IP / 清除缓存）─────────
    def _on_topbar_more_clicked(self) -> None:
        """三点按钮：弹出 Chrome 风格菜单，包含「代理 IP / 清除缓存」两个不常用动作。"""
        btn = getattr(self, "_topbar_more_btn", None)
        if btn is None:
            return
        menu = QMenu(self)
        menu.setObjectName("wb_topbar_more_menu")

        # 代理 IP（菜单项文案动态显示当前状态）
        cfg = _wb_load_proxy_config()
        if cfg.get("enabled"):
            host = (cfg.get("host") or "").strip()
            port = cfg.get("port")
            scheme = (cfg.get("scheme") or "http").strip().lower()
            short = host if len(host) <= 24 else (host[:21] + "…")
            proxy_label = f"代理 IP ✓  {scheme}://{short}:{port}"
        else:
            proxy_label = "代理 IP（未启用）"
        act_proxy = menu.addAction(proxy_label)
        act_proxy.triggered.connect(self._on_topbar_proxy_clicked)

        menu.addSeparator()
        act_clear = menu.addAction("清除缓存…")
        act_clear.triggered.connect(self._on_topbar_clear_clicked)

        try:
            pos = btn.mapToGlobal(btn.rect().bottomLeft())
        except Exception:
            pos = None
        if pos is not None:
            menu.exec(pos)
        else:
            menu.exec()

    def _refresh_topbar_proxy_btn_label(self) -> None:
        """兼容旧调用：以前是顶栏直接显示代理状态；现在收进 ⋮ 菜单，这里成为 no-op。"""
        return

    def _on_topbar_proxy_clicked(self):
        """打开代理配置弹窗：协议 / Host / Port / 用户名 / 密码 + 测试 / 保存 / 关闭代理。"""
        from PyQt6.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
            QComboBox, QCheckBox, QPushButton,
        )
        cfg = _wb_load_proxy_config()
        dlg = QDialog(self)
        dlg.setWindowTitle("代理 IP 配置")
        dlg.resize(440, 320)
        v = QVBoxLayout(dlg)

        v.addWidget(QLabel(
            "为内嵌浏览器配置代理（淘宝、WB、各网页都会走此代理）。\n"
            "支持 HTTP / HTTPS / SOCKS5，凭据可填可不填。"
        ))

        cb_enable = QCheckBox("启用代理")
        cb_enable.setChecked(bool(cfg.get("enabled")))
        v.addWidget(cb_enable)

        h_scheme = QHBoxLayout()
        h_scheme.addWidget(QLabel("协议："))
        cmb = QComboBox()
        cmb.addItems(["http", "https", "socks5"])
        cur_scheme = (cfg.get("scheme") or "http").strip().lower()
        if cur_scheme in ("http", "https", "socks5"):
            cmb.setCurrentText(cur_scheme)
        h_scheme.addWidget(cmb, 1)
        v.addLayout(h_scheme)

        h_host = QHBoxLayout()
        h_host.addWidget(QLabel("Host："))
        ed_host = QLineEdit(cfg.get("host") or "")
        ed_host.setPlaceholderText("如 9.142.220.211")
        h_host.addWidget(ed_host, 1)
        v.addLayout(h_host)

        h_port = QHBoxLayout()
        h_port.addWidget(QLabel("Port："))
        ed_port = QLineEdit(str(cfg.get("port") or ""))
        ed_port.setPlaceholderText("如 5875")
        ed_port.setMaxLength(5)
        h_port.addWidget(ed_port, 1)
        v.addLayout(h_port)

        h_user = QHBoxLayout()
        h_user.addWidget(QLabel("用户名："))
        ed_user = QLineEdit(cfg.get("username") or "")
        ed_user.setPlaceholderText("可选")
        h_user.addWidget(ed_user, 1)
        v.addLayout(h_user)

        h_pass = QHBoxLayout()
        h_pass.addWidget(QLabel("密码："))
        ed_pass = QLineEdit(cfg.get("password") or "")
        ed_pass.setPlaceholderText("可选")
        ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        h_pass.addWidget(ed_pass, 1)
        v.addLayout(h_pass)

        tip = QLabel(
            "提示：保存后需要重启应用才能让内嵌浏览器（chromium 内核）使用新代理；"
            "Qt 自身网络（如内部 HTTP 客户端）即时生效。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#888; font-size:11px;")
        v.addWidget(tip)

        h_btns = QHBoxLayout()
        btn_test = QPushButton("测试连接")
        btn_disable = QPushButton("关闭代理")
        btn_save = QPushButton("保存并应用")
        btn_close = QPushButton("关闭")
        btn_save.setDefault(True)
        h_btns.addWidget(btn_test)
        h_btns.addWidget(btn_disable)
        h_btns.addStretch(1)
        h_btns.addWidget(btn_save)
        h_btns.addWidget(btn_close)
        v.addLayout(h_btns)

        def _read_form() -> dict:
            try:
                port_i = int((ed_port.text() or "").strip() or "0")
            except (TypeError, ValueError):
                port_i = 0
            return {
                "enabled": bool(cb_enable.isChecked()),
                "scheme": cmb.currentText().strip().lower() or "http",
                "host": (ed_host.text() or "").strip(),
                "port": port_i,
                "username": (ed_user.text() or ""),
                "password": (ed_pass.text() or ""),
            }

        def _validate(c: dict) -> tuple[bool, str]:
            if not c.get("enabled"):
                return True, ""
            if c.get("scheme") not in ("http", "https", "socks5"):
                return False, "协议必须是 http / https / socks5"
            if not c.get("host"):
                return False, "Host 不能为空"
            p = c.get("port") or 0
            if p <= 0 or p > 65535:
                return False, "Port 必须在 1-65535 之间"
            return True, ""

        def _do_test():
            c = _read_form()
            ok, msg = _validate(c)
            if not ok:
                QMessageBox.warning(dlg, "代理 IP", msg)
                return
            self._proxy_test_via_python(c, dlg)

        def _do_save():
            c = _read_form()
            ok, msg = _validate(c)
            if not ok:
                QMessageBox.warning(dlg, "代理 IP", msg)
                return
            _wb_save_proxy_config(c)
            self._apply_runtime_proxy(c)
            self._refresh_topbar_proxy_btn_label()
            QMessageBox.information(
                dlg, "代理 IP",
                "已保存。\nQt 自身网络立即生效；内嵌浏览器内核（chromium）需重启应用才完全切换。",
            )
            dlg.accept()

        def _do_disable():
            # 关闭代理时仅关闭开关，保留当前填写的协议/主机/端口/账号/密码，便于后续一键再启用。
            c = _read_form()
            c["enabled"] = False
            _wb_save_proxy_config(c)
            self._apply_runtime_proxy(c)
            self._refresh_topbar_proxy_btn_label()
            QMessageBox.information(dlg, "代理 IP", "已关闭代理。重启应用让内嵌浏览器一起切回直连。")
            dlg.accept()

        btn_test.clicked.connect(_do_test)
        btn_save.clicked.connect(_do_save)
        btn_disable.clicked.connect(_do_disable)
        btn_close.clicked.connect(dlg.reject)
        dlg.exec()

    def _proxy_test_via_python(self, cfg: dict, parent_dlg) -> None:
        """用纯 Python urllib 走该代理打一下 https://ipinfo.io，看实际出口 IP，验证可达性。"""
        import urllib.request
        import urllib.error
        import json as _json
        scheme = cfg.get("scheme") or "http"
        host = cfg.get("host") or ""
        port = int(cfg.get("port") or 0)
        user = cfg.get("username") or ""
        pwd = cfg.get("password") or ""
        if scheme == "socks5":
            QMessageBox.information(
                parent_dlg, "代理 IP",
                "Python urllib 不原生支持 SOCKS5（需第三方库）。\n"
                "保存后由内嵌浏览器测试即可：访问 https://ifconfig.me 看出口 IP。",
            )
            return
        cred = f"{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(pwd, safe='')}@" if user else ""
        proxy_url = f"{scheme}://{cred}{host}:{port}"
        try:
            handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            opener = urllib.request.build_opener(handler)
            req = urllib.request.Request(
                "https://ipinfo.io/json",
                headers={"User-Agent": "wb-proxy-test"},
            )
            with opener.open(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            data = _json.loads(raw) if raw else {}
            ip_out = data.get("ip") or "?"
            country = data.get("country") or "?"
            QMessageBox.information(
                parent_dlg, "代理 IP",
                f"测试通过。\n出口 IP: {ip_out}\n国家: {country}\n"
                "（这是 Qt 自身网络的测试；内嵌浏览器要重启后才同步生效）",
            )
        except urllib.error.HTTPError as he:
            QMessageBox.warning(parent_dlg, "代理 IP", f"代理 HTTP 错误：{he.code} {he.reason}")
        except Exception as e:
            QMessageBox.warning(parent_dlg, "代理 IP", f"代理测试失败：{e!r}")

    def _apply_runtime_proxy(self, cfg: dict) -> None:
        """运行时把 Qt 应用级代理切到新值。chromium WebEngine 内核此处无法热切，需重启。"""
        try:
            from PyQt6.QtNetwork import QNetworkProxy
        except Exception:
            return
        if not cfg or not cfg.get("enabled"):
            try:
                QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
            except Exception:
                pass
            self._proxy_runtime_creds = None
            return
        scheme = (cfg.get("scheme") or "http").strip().lower()
        if scheme == "socks5":
            ptype = QNetworkProxy.ProxyType.Socks5Proxy
        elif scheme == "https":
            ptype = QNetworkProxy.ProxyType.HttpProxy  # Qt 把 https tunneling 也当 HttpProxy
        else:
            ptype = QNetworkProxy.ProxyType.HttpProxy
        try:
            p = QNetworkProxy(ptype)
            p.setHostName(str(cfg.get("host") or ""))
            p.setPort(int(cfg.get("port") or 0))
            if cfg.get("username"):
                p.setUser(str(cfg.get("username") or ""))
            if cfg.get("password"):
                p.setPassword(str(cfg.get("password") or ""))
            QNetworkProxy.setApplicationProxy(p)
        except Exception as e:
            _desktop_log(f"[proxy] setApplicationProxy 失败: {e!r}")
        # 内嵌 webview 收到 401 代理鉴权时由 _on_webengine_proxy_auth 提供凭据
        self._proxy_runtime_creds = (
            (cfg.get("username") or ""),
            (cfg.get("password") or ""),
        ) if cfg.get("username") else None

    def _on_webengine_proxy_auth(self, _request_url, authenticator, _proxy_host) -> None:
        """所有 QWebEnginePage.proxyAuthenticationRequired 的统一处理：从配置带凭据。"""
        creds = getattr(self, "_proxy_runtime_creds", None)
        if not creds:
            return
        try:
            authenticator.setUser(creds[0])
            authenticator.setPassword(creds[1])
        except Exception:
            pass

    def _on_topbar_clear_clicked(self):
        """弹一个 Chrome 风格的「删除浏览数据」对话框。"""
        dlg = QDialog(self)
        dlg.setWindowTitle("清除浏览数据")
        dlg.resize(520, 340)
        v = QVBoxLayout(dlg)
        tip = QLabel(
            "选中要清理的项目并点击「删除数据」。\n"
            "提示：Cookies / 站点数据被清后，本机已登录的店铺、淘宝、WB 等会需要重新登录。"
        )
        tip.setStyleSheet("color: #666; font-size: 12px;")
        v.addWidget(tip)

        cb_history = QCheckBox("浏览记录（已访问链接）")
        cb_cache = QCheckBox("缓存的图片和文件（HTTP cache）")
        cb_cookies = QCheckBox("Cookies（会让你登出）")
        cb_storage = QCheckBox("站点数据（localStorage / sessionStorage / IndexedDB）")
        # 默认勾选「不影响登录」的两项；Cookies/站点数据 默认不勾，避免误把登录态清掉
        cb_cache.setChecked(True)
        cb_history.setChecked(True)
        for c in (cb_history, cb_cache, cb_cookies, cb_storage):
            v.addWidget(c)

        h = QHBoxLayout()
        h.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_apply = QPushButton("删除数据")
        btn_apply.setDefault(True)
        h.addWidget(btn_cancel)
        h.addWidget(btn_apply)
        v.addLayout(h)

        def _do_apply():
            picks = {
                "history": cb_history.isChecked(),
                "cache": cb_cache.isChecked(),
                "cookies": cb_cookies.isChecked(),
                "storage": cb_storage.isChecked(),
            }
            if not any(picks.values()):
                QMessageBox.information(dlg, "清除浏览数据", "请至少勾选一项。")
                return
            # 确认（涉及登录态时强提醒）
            if picks["cookies"] or picks["storage"]:
                ans = QMessageBox.question(
                    dlg,
                    "确认",
                    "确认要清除吗？已登录的网站（淘宝 / WB / 本机 web 管理）会被登出。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
            self._do_clear_browsing_data(**picks)
            dlg.accept()
            try:
                self.statusBar().showMessage("浏览数据已清理", 3000)
            except Exception:
                pass

        btn_cancel.clicked.connect(dlg.reject)
        btn_apply.clicked.connect(_do_apply)
        dlg.exec()

    def _do_clear_browsing_data(self, *, history: bool, cache: bool, cookies: bool, storage: bool) -> None:
        """对内嵌浏览器的所有 profile 应用清理动作（默认 profile + WB_Seller）。"""
        if QWebEngineProfile is None:
            return
        profiles = []
        try:
            profiles.append(QWebEngineProfile.defaultProfile())
        except Exception:
            pass
        wb_prof = getattr(self, "_wb_profile", None)
        if wb_prof is not None and wb_prof not in profiles:
            profiles.append(wb_prof)

        for prof in profiles:
            if prof is None:
                continue
            if history:
                try:
                    prof.clearAllVisitedLinks()
                except Exception as e:
                    _desktop_log(f"[clear] visited links failed: {e!r}")
            if cache:
                try:
                    prof.clearHttpCache()
                except Exception as e:
                    _desktop_log(f"[clear] http cache failed: {e!r}")
            if cookies:
                try:
                    cs = prof.cookieStore()
                    if cs is not None:
                        cs.deleteAllCookies()
                except Exception as e:
                    _desktop_log(f"[clear] cookies failed: {e!r}")

        if storage:
            # localStorage / sessionStorage / IndexedDB 是 per-page 的，必须在每个活动 view 里跑 JS。
            # 跑完后顺手 reload 一下让站点重新初始化。
            js = (
                "(function(){try{localStorage.clear();}catch(e){}"
                "try{sessionStorage.clear();}catch(e){}"
                "try{if(window.indexedDB&&indexedDB.databases){"
                "indexedDB.databases().then(function(dbs){dbs.forEach(function(d){"
                "try{indexedDB.deleteDatabase(d.name);}catch(e){}});});}}catch(e){}"
                "return 1;})()"
            )
            for v in self._iter_all_active_webviews():
                try:
                    v.page().runJavaScript(js)
                except Exception:
                    pass

        # 缓存清完，让所有当前 tab 重新加载一遍生效
        for v in self._iter_all_active_webviews():
            try:
                v.reload()
            except Exception:
                pass

    def _iter_all_active_webviews(self):
        """遍历当前所有活动 QWebEngineView：所有浏览器 tab + web 管理页。"""
        out = []
        tabs = getattr(self, "_browser_tabs", None)
        if tabs is not None:
            try:
                for i in range(tabs.count()):
                    w = tabs.widget(i)
                    if isinstance(w, QWebEngineView):
                        out.append(w)
            except Exception:
                pass
        admin_tabs = getattr(self, "_web_admin_tabs", None)
        if admin_tabs is not None:
            try:
                for i in range(admin_tabs.count()):
                    w = admin_tabs.widget(i)
                    if isinstance(w, QWebEngineView) and w not in out:
                        out.append(w)
            except Exception:
                pass
        else:
            admin = getattr(self, "web_admin_view", None)
            if admin is not None and admin not in out:
                out.append(admin)
        return out

    def _on_topbar_bookmarks_clicked(self):
        """点开收藏夹下拉：完全从本地 JSON 缓存渲染（瞬开），同时后台异步刷新一次。
        新增动作请用旁边的「★ 收藏」按钮。"""
        btn = getattr(self, "_topbar_bookmarks_btn", None)
        if btn is None:
            return
        bookmarks = self._bookmarks_get_cache()
        # 同时安排一次后台同步，下次开菜单就是最新数据
        self._bookmarks_async_full_refresh()

        menu = QMenu(self)
        menu.setObjectName("wb_topbar_bookmarks_menu")

        if not bookmarks:
            empty = menu.addAction("（暂无收藏，点击左侧「★ 收藏」按钮添加）")
            empty.setEnabled(False)
            menu.addSeparator()
            sync_act = menu.addAction("立即从服务端同步")
            sync_act.triggered.connect(self._bookmarks_sync_now_blocking)
            mgr = menu.addAction("管理收藏夹…")
            mgr.triggered.connect(self._open_bookmarks_manager_dialog)
        else:
            for b in bookmarks:
                title = (b.get("title") or "").strip()
                url = (b.get("url") or "").strip()
                if not url:
                    continue
                label = title or url
                if len(label) > 60:
                    label = label[:60] + "…"
                # 标记一下还没同步上去的临时项
                if b.get("_pending"):
                    label = "⏳ " + label
                act = menu.addAction(label)
                act.setToolTip(url)
                act.triggered.connect(
                    lambda _checked=False, u=url: self._open_bookmark_url(u)
                )
            menu.addSeparator()
            sync_act = menu.addAction("立即从服务端同步")
            sync_act.triggered.connect(self._bookmarks_sync_now_blocking)
            mgr = menu.addAction("管理收藏夹…")
            mgr.triggered.connect(self._open_bookmarks_manager_dialog)

        try:
            pos = btn.mapToGlobal(btn.rect().bottomLeft())
        except Exception:
            pos = None
        if pos is not None:
            menu.exec(pos)
        else:
            menu.exec()

    def _bookmarks_sync_now_blocking(self):
        """用户主动选「立即从服务端同步」：阻塞拉一次（顺手把错误明确报出来）。"""
        resp, err = self._bookmarks_api_request("GET", "/api/user/bookmarks")
        if resp is None:
            QMessageBox.warning(self, "收藏夹", f"同步失败：{err}")
            return
        if not resp.get("ok"):
            QMessageBox.warning(self, "收藏夹", f"后端拒绝：{resp.get('error') or err}")
            return
        arr = resp.get("bookmarks")
        items = []
        if isinstance(arr, list):
            items = [b for b in arr if isinstance(b, dict) and b.get("url")]
        self._bookmarks_set_cache(items)
        try:
            self.statusBar().showMessage(f"已同步收藏夹：共 {len(items)} 条", 3000)
        except Exception:
            pass

    def _current_view_url_and_title(self) -> tuple[str, str]:
        wv = self._current_topbar_webview()
        if wv is None:
            return "", ""
        try:
            url = wv.url().toString() or ""
            title = wv.title() or ""
        except Exception:
            return "", ""
        if url in ("about:blank", "chrome://qt/"):
            return "", ""
        return url, title

    def _open_bookmark_url(self, url: str):
        """点击一条收藏：在当前可见 WebView 加载它（采集页 / web 管理页都行）。"""
        u = (url or "").strip()
        if not u:
            return
        wv = self._current_topbar_webview()
        if wv is None:
            return
        try:
            wv.setUrl(QUrl(u))
        except Exception:
            pass

    def _add_current_page_to_bookmarks(self, url: str, title: str):
        """老的入口（仍被 _on_topbar_star_clicked 保留兼容），统一走乐观更新 + 异步同步。"""
        u = (url or "").strip()
        if not u:
            QMessageBox.information(self, "收藏夹", "当前页面没有有效 URL，无法收藏。")
            return
        new_item = self._bookmarks_optimistic_add(u, (title or "").strip())
        self._bookmarks_async_post_add(new_item)
        try:
            self.statusBar().showMessage("已加入收藏夹", 3000)
        except Exception:
            pass

    def _open_bookmarks_manager_dialog(self):
        """管理对话框：标题 / URL 双向可编辑（双击单元格）+ 「保存修改」+「删除选中」。
        完全用本地缓存渲染（瞬开）；后台同步一次最新数据；写操作先乐观更新本地、再异步到服务端。"""
        # 后台同步：不阻塞 UI
        self._bookmarks_async_full_refresh()
        bookmarks = self._bookmarks_get_cache()
        dlg = QDialog(self)
        dlg.setWindowTitle("收藏夹管理")
        dlg.resize(640, 460)
        v = QVBoxLayout(dlg)
        tip = QLabel(
            "双击单元格可编辑「标题」或「URL」。\n"
            "改完点「保存修改」即写本地缓存并后台同步到服务端；选中行点「删除选中」可移除。"
        )
        tip.setStyleSheet("color: #666; font-size: 12px;")
        v.addWidget(tip)
        tbl = QTableWidget(len(bookmarks), 2, dlg)
        tbl.setHorizontalHeaderLabels(["标题", "URL"])
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # 启用双击 / F2 / 选中后键入开始编辑；点击外部不会编辑
        tbl.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )

        def _populate_row(i: int, b: dict):
            t_item = QTableWidgetItem((b.get("title") or "").strip())
            u_item = QTableWidgetItem((b.get("url") or "").strip())
            bid = int(b.get("id") or 0)
            t_item.setData(Qt.ItemDataRole.UserRole, bid)
            # UserRole+1 存原始 (title, url) 元组，用于「保存修改」时计算 diff
            orig = ((b.get("title") or "").strip(), (b.get("url") or "").strip())
            t_item.setData(Qt.ItemDataRole.UserRole + 1, orig)
            tbl.setItem(i, 0, t_item)
            tbl.setItem(i, 1, u_item)

        for i, b in enumerate(bookmarks):
            _populate_row(i, b)
        v.addWidget(tbl, 1)
        h = QHBoxLayout()
        h.addStretch(1)
        btn_save = QPushButton("保存修改")
        btn_del = QPushButton("删除选中")
        btn_close = QPushButton("关闭")
        h.addWidget(btn_save)
        h.addWidget(btn_del)
        h.addWidget(btn_close)
        v.addLayout(h)

        def _do_delete():
            rows = sorted({idx.row() for idx in tbl.selectedIndexes()}, reverse=True)
            if not rows:
                return
            for r in rows:
                it = tbl.item(r, 0)
                if it is None:
                    continue
                bid = int(it.data(Qt.ItemDataRole.UserRole) or 0)
                if bid == 0:
                    continue
                # 乐观删除：本地立即移除 + 持久化；后台真去服务端 DELETE，失败则回滚
                removed = self._bookmarks_optimistic_delete(bid)
                self._bookmarks_async_post_delete(bid, removed)
                tbl.removeRow(r)

        def _do_save():
            # 必须先收尾还在编辑中的单元格，否则 currentEditor 的内容拿不到
            try:
                ed = tbl.currentItem()
                if ed is not None:
                    tbl.closePersistentEditor(ed)
            except Exception:
                pass
            try:
                tbl.clearFocus()
            except Exception:
                pass

            changed_cnt = 0
            failed: list[int] = []
            for r in range(tbl.rowCount()):
                t_it = tbl.item(r, 0)
                u_it = tbl.item(r, 1)
                if t_it is None or u_it is None:
                    continue
                bid = int(t_it.data(Qt.ItemDataRole.UserRole) or 0)
                if bid == 0:
                    continue
                orig = t_it.data(Qt.ItemDataRole.UserRole + 1) or ("", "")
                try:
                    orig_title, orig_url = str(orig[0] or ""), str(orig[1] or "")
                except Exception:
                    orig_title, orig_url = "", ""
                cur_title = (t_it.text() or "").strip()
                cur_url = (u_it.text() or "").strip()
                if cur_title == orig_title and cur_url == orig_url:
                    continue  # 无变化
                if not cur_url:
                    failed.append(bid)
                    continue
                # 仅传 diff 字段，便于服务端日志清晰
                kw: dict = {}
                if cur_title != orig_title:
                    kw["title"] = cur_title
                if cur_url != orig_url:
                    kw["url"] = cur_url
                updated = self._bookmarks_optimistic_update(bid, **kw)
                if updated is None:
                    failed.append(bid)
                    continue
                self._bookmarks_async_post_update(bid, **kw)
                # 把本行的「原始」更新成新值，便于下一次再点保存只 push 增量
                t_it.setData(Qt.ItemDataRole.UserRole + 1, (cur_title, cur_url))
                changed_cnt += 1
            if failed:
                QMessageBox.warning(
                    dlg,
                    "收藏夹",
                    f"以下 id 保存失败（URL 为空或与其它行重复）：{failed}",
                )
            try:
                self.statusBar().showMessage(f"已保存 {changed_cnt} 条收藏修改", 3000)
            except Exception:
                pass

        btn_save.clicked.connect(_do_save)
        btn_del.clicked.connect(_do_delete)
        btn_close.clicked.connect(dlg.accept)
        dlg.exec()


def _resolve_wbweb_api_server_path() -> str:
    """定位 wbweb/api_server.py（源码 / PyInstaller _MEIPASS）。"""
    candidates = [
        os.path.join(_WB_DIR, "wbweb", "api_server.py"),
        os.path.join(_WB_DIR, "wb", "wbweb", "api_server.py"),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass.strip():
        candidates.extend(
            [
                os.path.join(meipass, "wb", "wbweb", "api_server.py"),
                os.path.join(meipass, "wbweb", "api_server.py"),
            ]
        )
    for p in candidates:
        if os.path.isfile(p):
            return p
    raise FileNotFoundError("未找到 wbweb/api_server.py（已尝试）: " + " | ".join(candidates))


def _exec_wbweb_api_server_main() -> None:
    """在当前进程中导入并阻塞运行 api_server.main()（仅用于子进程）。"""
    import importlib.util

    path = _resolve_wbweb_api_server_path()
    _desktop_log(f"[wbweb] using api_server path={path}")
    wbweb_dir = os.path.dirname(path)
    if "wbweb" not in sys.modules:
        import types as _types

        _wbweb_pkg = _types.ModuleType("wbweb")
        _wbweb_pkg.__path__ = [wbweb_dir]
        _wbweb_pkg.__package__ = "wbweb"
        sys.modules["wbweb"] = _wbweb_pkg
    spec = importlib.util.spec_from_file_location("wbweb.api_server", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 wbweb.api_server spec")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wbweb.api_server"] = mod
    spec.loader.exec_module(mod)
    _desktop_log("[wbweb] api_server imported, entering main()")
    mod.main()


def _wbweb_api_child_main() -> None:
    """子进程入口：只跑 HTTP 服务，不创建 QApplication。"""
    try:
        _exec_wbweb_api_server_main()
    except OSError as e:
        errn = getattr(e, "errno", None)
        err = str(e).lower()
        if errn in (98, 48) or errn == 10048 or "address already in use" in err or "只允许使用一次" in str(e):
            print(
                "[wbweb-child] Web 端口已被占用（若桌面已启动或其它实例占用可忽略）",
                flush=True,
            )
            _desktop_log("[wbweb-child] port already in use")
        else:
            print(f"[wbweb-child] Web 服务 OSError: {e}", flush=True)
            _desktop_log(f"[wbweb-child] OSError: {e!r}")
        raise SystemExit(1) from e
    except Exception as e:
        print(f"[wbweb-child] Web 服务异常: {e}", flush=True)
        _desktop_log(f"[wbweb-child] Exception: {e!r}")
        _desktop_log(traceback.format_exc())
        raise SystemExit(1) from e


def _wbweb_logs_dir() -> str:
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(os.path.abspath(sys.executable))
        else:
            base = _WB_DIR
    except Exception:
        base = _WB_DIR
    d = os.path.join(base, "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _rotate_log_file_if_large(path: str, *, max_bytes: int = 10 * 1024 * 1024, backup_count: int = 5) -> None:
    """
    子进程用 stdout 追加写日志，没有自轮转能力。每次启动前调一次本函数：
    若 path 体积 ≥ max_bytes，按 RotatingFileHandler 的方式滚动一轮：
      path.log.(N-1) → path.log.N（最老的丢弃），...，path.log → path.log.1
    不存在或读不到的文件都忽略（静默）。
    """
    try:
        if not os.path.exists(path):
            return
        size = os.path.getsize(path)
        if size < max_bytes:
            return
        # 从旧到新依次平移
        for i in range(backup_count, 0, -1):
            src = f"{path}.{i}" if i > 1 else path
            dst = f"{path}.{i + 1}" if i < backup_count else None
            if i == backup_count:
                # 最旧的直接删
                oldest = f"{path}.{backup_count}"
                if os.path.exists(oldest):
                    try:
                        os.remove(oldest)
                    except OSError:
                        pass
                continue
            src_i = f"{path}.{i}"
            dst_i = f"{path}.{i + 1}"
            if os.path.exists(src_i):
                try:
                    os.replace(src_i, dst_i)
                except OSError:
                    pass
        # 当前文件 → .1
        try:
            os.replace(path, f"{path}.1")
        except OSError:
            pass
    except Exception:
        # 轮转失败不应阻塞启动
        pass


def _tcp_port_accepting_connections(host: str, port: int, timeout_sec: float = 0.35) -> bool:
    import socket

    try:
        with socket.create_connection((host, int(port)), timeout=max(0.1, float(timeout_sec))):
            return True
    except OSError:
        return False


# Windows 上把子进程加进一个 KILL_ON_JOB_CLOSE 的 Job Object：父进程任何形式退出（正常、崩溃、taskkill）
# Windows 内核都会自动杀掉作业里的所有进程，从根上消灭孤儿子进程。
_WBWEB_KILL_ON_CLOSE_JOB = None


def _ensure_kill_on_close_job_handle():
    """惰性创建一个 KILL_ON_JOB_CLOSE 的 Job 句柄。失败返回 None。仅 Windows 有意义。"""
    global _WBWEB_KILL_ON_CLOSE_JOB
    if sys.platform != "win32":
        return None
    if _WBWEB_KILL_ON_CLOSE_JOB is not None:
        return _WBWEB_KILL_ON_CLOSE_JOB
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION + JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        # JobObjectExtendedLimitInformation = 9
        ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            try:
                kernel32.CloseHandle(job)
            except Exception:
                pass
            return None
        _WBWEB_KILL_ON_CLOSE_JOB = job
        return job
    except Exception as e:
        _desktop_log(f"[wbweb] job object init failed: {e!r}")
        return None


def _assign_process_to_kill_on_close_job(pid: int) -> bool:
    """把 pid 加进 KILL_ON_JOB_CLOSE 作业；失败返回 False。仅 Windows 有意义。"""
    if sys.platform != "win32":
        return False
    job = _ensure_kill_on_close_job_handle()
    if not job:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # PROCESS_SET_QUOTA(0x0100) | PROCESS_TERMINATE(0x0001) 即可 AssignProcessToJobObject
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        h = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, int(pid))
        if not h:
            return False
        try:
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            ok = bool(kernel32.AssignProcessToJobObject(job, h))
            return ok
        finally:
            try:
                kernel32.CloseHandle(h)
            except Exception:
                pass
    except Exception as e:
        _desktop_log(f"[wbweb] assign job failed: {e!r}")
        return False


def _wbweb_pid_file_path() -> str:
    return os.path.join(_wbweb_logs_dir(), "wbweb_subprocess.pid")


def _read_wbweb_pid_file() -> int:
    try:
        with open(_wbweb_pid_file_path(), "r", encoding="utf-8") as f:
            s = (f.read() or "").strip()
        return int(s) if s.isdigit() else 0
    except Exception:
        return 0


def _write_wbweb_pid_file(pid: int) -> None:
    try:
        with open(_wbweb_pid_file_path(), "w", encoding="utf-8") as f:
            f.write(str(int(pid)))
    except Exception as e:
        _desktop_log(f"[wbweb] write pid file failed: {e!r}")


def _clear_wbweb_pid_file() -> None:
    try:
        os.remove(_wbweb_pid_file_path())
    except FileNotFoundError:
        pass
    except Exception as e:
        _desktop_log(f"[wbweb] clear pid file failed: {e!r}")


def _kill_pid_if_alive(pid: int, *, label: str = "wbweb-orphan") -> bool:
    """尝试 terminate→kill 指定 PID；返回是否真的杀了一个活进程。跨平台。"""
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            PROCESS_TERMINATE = 0x0001
            SYNCHRONIZE = 0x00100000
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            h = kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, int(pid))
            if not h:
                return False
            try:
                kernel32.TerminateProcess.restype = wintypes.BOOL
                kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, ctypes.c_uint)
                ok = bool(kernel32.TerminateProcess(h, 1))
                if ok:
                    kernel32.WaitForSingleObject.restype = wintypes.DWORD
                    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
                    kernel32.WaitForSingleObject(h, 3000)
                _desktop_log(f"[wbweb] killed {label} pid={pid} ok={ok}")
                return ok
            finally:
                try:
                    kernel32.CloseHandle(h)
                except Exception:
                    pass
        else:
            import signal as _sig
            os.kill(int(pid), _sig.SIGTERM)
            for _ in range(20):
                time.sleep(0.1)
                try:
                    os.kill(int(pid), 0)
                except ProcessLookupError:
                    _desktop_log(f"[wbweb] killed {label} pid={pid}")
                    return True
            try:
                os.kill(int(pid), _sig.SIGKILL)
            except Exception:
                pass
            _desktop_log(f"[wbweb] force-killed {label} pid={pid}")
            return True
    except Exception as e:
        _desktop_log(f"[wbweb] kill {label} pid={pid} failed: {e!r}")
        return False


def _reap_orphan_wbweb_subprocess(port: int) -> None:
    """启动前清理上次 session 留下的 wbweb 孤儿子进程：
    若 PID 文件指向的进程还在跑就 terminate 之，并等端口释放（Windows TIME_WAIT 一般 socket 已可被 bind）。
    """
    pid = _read_wbweb_pid_file()
    if pid <= 0:
        return
    killed = _kill_pid_if_alive(pid, label="wbweb-orphan")
    _clear_wbweb_pid_file()
    if not killed:
        return
    # 等端口腾出来（最多 3s），避免新 spawn 立刻又 skip spawn
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not _tcp_port_accepting_connections("127.0.0.1", int(port), timeout_sec=0.2):
            return
        time.sleep(0.15)


def _stop_wbweb_api_child_process() -> None:
    """桌面退出时结束 wbweb 子进程。（Windows 上 Job Object 是兜底，正常路径仍走 terminate→kill 拿确定性。）"""
    global _WBWEB_API_CHILD_PROC
    p = _WBWEB_API_CHILD_PROC
    _WBWEB_API_CHILD_PROC = None
    _clear_wbweb_pid_file()
    if p is None:
        return
    try:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                p.kill()
                try:
                    p.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
    except Exception as e:
        _desktop_log(f"[wbweb] stop child: {e!r}")


def _start_wbweb_api_server_background():
    """
    启动采集管理 Web（wbweb/api_server.py）。
    使用独立子进程跑 http.server，避免与 Qt 同进程线程 serve_forever 在 Windows 上触发致命异常拖垮桌面。
    若端口已有服务监听则视为已运行，不再起子进程。
    环境变量 WB_SKIP_WEB_SERVER=1 可关闭。
    """
    global _WBWEB_API_CHILD_PROC
    skip = (os.environ.get("WB_SKIP_WEB_SERVER") or "").strip().lower()
    if skip in ("1", "true", "yes"):
        print("[wb_browser_ui] 已跳过内嵌 Web 服务（WB_SKIP_WEB_SERVER）", flush=True)
        return
    try:
        port = int(os.environ.get("WB_WEB_PORT", "8765"))
    except Exception:
        port = 8765
    # 先收拾上次 session 留下的孤儿（aboutToQuit 没机会跑的崩溃/taskkill 路径）：
    # 否则 8765 永远被孤儿占着，本次只会 skip spawn，桌面退出时也带不走它。
    _reap_orphan_wbweb_subprocess(port)
    if _tcp_port_accepting_connections("127.0.0.1", port):
        print(
            f"[wb_browser_ui] 127.0.0.1:{port} 已有服务，跳过启动 wbweb 子进程",
            flush=True,
        )
        _desktop_log(f"[wbweb] skip spawn, port {port} already accepting")
        return
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, WBWEB_API_CHILD_FLAG]
    else:
        cmd = [sys.executable, os.path.abspath(__file__), WBWEB_API_CHILD_FLAG]
    log_dir = _wbweb_logs_dir()
    log_path = os.path.join(log_dir, "wbweb_subprocess.log")
    # 启动前轮转：子进程只会 append 到同一个文件，没有运行时轮转能力；
    # 这里在每次启动前若当前 log > WBWEB_LOG_MAX_BYTES(默认 10MB) 就滚动一份 .log.1/.2/...（保留 backupCount 份）
    try:
        _rotate_log_file_if_large(log_path, max_bytes=10 * 1024 * 1024, backup_count=5)
    except Exception as _rot_err:
        _desktop_log(f"[wbweb] rotate log skipped: {_rot_err!r}")
    popen_kw: dict = {
        "stdin": subprocess.DEVNULL,
        "env": os.environ.copy(),
    }
    if sys.platform == "win32":
        popen_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        log_fp = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        log_fp = subprocess.DEVNULL
    try:
        _WBWEB_API_CHILD_PROC = subprocess.Popen(
            cmd,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            **popen_kw,
        )
    except Exception as e:
        print(f"[wb_browser_ui] 无法启动 wbweb 子进程: {e}", flush=True)
        _desktop_log(f"[wbweb] Popen failed: {e!r}")
        if log_fp is not subprocess.DEVNULL:
            try:
                log_fp.close()
            except Exception:
                pass
        return
    child_pid = _WBWEB_API_CHILD_PROC.pid
    # Job Object：父进程任何形式退出（包括 taskkill / 崩溃）Windows 内核都会杀掉子进程。
    job_attached = _assign_process_to_kill_on_close_job(child_pid)
    # PID 文件：兜底场景——本次 Job Object 没装上、或者下次启动前老桌面已经死了，
    # 新桌面靠这个 pid 文件去 reap 孤儿。
    _write_wbweb_pid_file(child_pid)
    print(
        f"[wb_browser_ui] 已启动 wbweb 子进程 pid={child_pid} "
        f"http://127.0.0.1:{port}/ 日志 {log_path}",
        flush=True,
    )
    _desktop_log(
        f"[wbweb] subprocess started pid={child_pid} port={port} job_attached={job_attached} log={log_path}"
    )


def _check_local_web_ready(port: int, timeout_sec: float = 8.0, total_budget_sec: float = 30.0) -> tuple[bool, str]:
    # 远端 RDS 慢时 prewarm_schema 可能 20s+，期间端口已 accept 但 HTTP 还没回。
    # 单次 urlopen 8s 撑不住，改为在 total_budget_sec 内重试，最近一次失败的原因作为详情返回。
    url = f"http://127.0.0.1:{int(port)}/app/collected-products"
    deadline = time.monotonic() + max(float(timeout_sec), float(total_budget_sec))
    last_detail = "no attempt"
    attempt_timeout = max(0.5, float(timeout_sec))
    while True:
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=attempt_timeout) as resp:
                code = int(getattr(resp, "status", None) or resp.getcode() or 0)
            if 200 <= code < 500:
                return True, f"HTTP {code}"
            last_detail = f"HTTP {code}"
        except Exception as e:
            last_detail = repr(e)
        if time.monotonic() >= deadline:
            return False, last_detail
        time.sleep(1.0)


def _warm_wbweb_api_session(port: int, token: str) -> None:
    """登录后对内嵌 Web 发一次 GET /api/auth/me，预热 HTTP 与会话校验路径。"""
    tok = (token or "").strip()
    if not tok:
        return
    url = f"http://127.0.0.1:{int(port)}/api/auth/me"
    try:
        req = urllib.request.Request(url, method="GET")
        req.add_header("X-Session-Token", tok)
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            code = int(getattr(resp, "status", None) or resp.getcode() or 0)
            resp.read(512)
        _desktop_log(f"[wbweb-warm] /api/auth/me http={code}")
    except Exception as e:
        _desktop_log(f"[wbweb-warm] /api/auth/me failed: {e!r}")


def _schedule_local_web_self_check(parent) -> None:
    """启动后延时自检本地 Web 管理端口，失败时弹窗提示并写日志。"""
    try:
        port = int(os.environ.get("WB_WEB_PORT", "8765"))
    except Exception:
        port = 8765

    def _run_check():
        def _bg_check():
            try:
                return _check_local_web_ready(port)
            except Exception as e:
                return False, str(e)

        def _on_check_done(res: object):
            if not isinstance(res, tuple) or len(res) != 2:
                return
            ok, detail = res
            if ok:
                _desktop_log(f"[wbweb-check] ok port={port} detail={detail}")
                return
            log_hint = os.path.join(_wbweb_logs_dir(), "wbweb_subprocess.log")
            msg = (
                f"本机 Web 管理未就绪：127.0.0.1:{port}\n"
                f"原因：{detail}\n\n"
                "没有系统防火墙也可能出现超时，常见还有：\n"
                f"1) wbweb 子进程未起来或已崩溃（看日志：{log_hint}）；\n"
                "2) 8765 被其它程序占用，且该程序对 HTTP 响应很慢或不响应；\n"
                "3) 杀毒/企业安全软件拦截本机回环端口（与「网络防火墙」不是同一项）。\n\n"
                "可尝试：在项目里单独运行 python wb/wbweb/api_server.py，"
                "浏览器打开 http://127.0.0.1:8765/ 是否正常；桌面侧另可查 wb_desktop.log。"
            )
            _desktop_log(f"[wbweb-check] fail port={port} detail={detail}")
            try:
                QMessageBox.warning(parent, "Web 管理端口检查失败", msg)
            except Exception:
                pass

        run_in_background(_bg_check, on_done=_on_check_done)

    # 8s 后再开第一发：留出 wbweb 进程 spawn + httpd.serve_forever 真正起来的余量；
    # 后端 prewarm 改成后台线程后这里其实立刻就能 200，但保留宽限以防 cold cache。
    QTimer.singleShot(8000, _run_check)


def _ensure_desktop_auth_interactive(parent=None) -> tuple[dict | None, str | None]:
    """启动时认证：优先复用本地会话，失效则弹登录/注册对话框。"""
    tok = _load_desktop_auth_session_token()
    if tok:
        try:
            u = get_user_by_session(tok)
        except Exception:
            u = None
        if isinstance(u, dict) and u.get("id"):
            _sync_login_user_to_wb_config(u)
            return u, tok
        _clear_desktop_auth_session_token()
    dlg = DesktopAuthDialog(parent)
    if dlg.exec() != int(QDialog.DialogCode.Accepted):
        return None, None
    u = dlg.user if isinstance(dlg.user, dict) else None
    t = (dlg.session_token or "").strip() or None
    if t:
        _save_desktop_auth_session_token(t)
    if isinstance(u, dict):
        _sync_login_user_to_wb_config(u)
    return u, t


def main():
    if WBWEB_API_CHILD_FLAG in sys.argv:
        try:
            from wb_runtime_diagnostics import install as _wb_install_runtime_diagnostics
        except ImportError:
            from wb.wb_runtime_diagnostics import install as _wb_install_runtime_diagnostics
        _wb_install_runtime_diagnostics()
        _wbweb_api_child_main()
        return
    try:
        from wb_runtime_diagnostics import install as _wb_install_runtime_diagnostics
    except ImportError:
        from wb.wb_runtime_diagnostics import install as _wb_install_runtime_diagnostics
    _wb_install_runtime_diagnostics()
    _start_wbweb_api_server_background()
    app = QApplication(sys.argv)
    try:
        app.aboutToQuit.connect(_stop_wbweb_api_child_process)
    except Exception:
        pass
    # 全局右键菜单翻译：在 QApplication 上装 event filter，所有 QMenu 显示前都过一遍翻译。
    # 这套是最暴力的中文化路径——前几次试 page.contextMenuEvent / page.createStandardContextMenu /
    # view.contextMenuEvent 在用户的 PyQt6 版本上都失效了。事件层在 Qt 内核更深处，没有 Qt 代码能绕过。
    try:
        _wb_install_global_context_menu_translator(app)
    except Exception as _e_ctx:
        _desktop_log(f"[ctxmenu] 安装全局翻译器失败：{_e_ctx!r}")
    try:
        _ensure_default_webengine_profile_storage()
    except Exception:
        pass
    # Windows 部分主题下原生 QCheckBox 指示器难辨认；Fusion 对勾选 √ 绘制稳定
    try:
        _fus = QStyleFactory.create("Fusion")
        if _fus is not None:
            app.setStyle(_fus)
    except Exception:
        pass

    app.setStyleSheet(WB_APP_STYLE)
    app.setApplicationName("WB 俄罗斯")
    auth_user, auth_token = _ensure_desktop_auth_interactive()
    if not auth_user or not auth_token:
        sys.exit(0)
    win = WBBrowserWindow(auth_user=auth_user, auth_token=auth_token)
    _schedule_local_web_self_check(win)
    try:
        _wp = int(os.environ.get("WB_WEB_PORT", "8765"))
    except Exception:
        _wp = 8765
    _at = auth_token if isinstance(auth_token, str) else ""
    QTimer.singleShot(600, lambda: run_in_background(_warm_wbweb_api_session, args=(_wp, _at)))
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
