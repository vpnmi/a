"""千牛气泡通知监听器(QThread 版)。

千牛新消息时屏幕右下角会冒气泡通知。两种格式:

  [格式 A]  老气泡(单条详细):带 tb_id + nick + 时间 + 内容预览
            "1个账号-1个联系人 / 定义新局势 / tb423108116229 / 14s / 桌子"

  [格式 B]  新气泡(聚合)— 用户截图这种,只列 nick + 未读数:
            "从玉服务旗舰店 / 学位211 (1) / 忽略全部 / 打开主页面"

气泡只作 **wake signal**:任一格式监听到 → emit nick → sidebar 切对话 → 让
ChatViewPoller 抓真消息 → AutoReplyWorker 回复。

vs ReceptionScanner: popup-driven 0 干扰(没新消息不切),scanner 30s 兜底。
"""
from __future__ import annotations

import re
import sys
import time

from PySide6.QtCore import QThread, Signal


POLL_INTERVAL_S = 0.1     # 100ms,平均探测延迟 50ms
SIG_TTL_S = 60
QN_PROCESS_NAMES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}

# ⭐ 千牛 9.97 消息通知气泡的 ClassName(独特,直接用来识别)
POPUP_CLASS_NAMES = {"MessageMergeNotifyView"}

TB_ID_RE = re.compile(r'^tb\d{6,}', re.IGNORECASE)
TIME_RE = re.compile(r'^\d+[smh分秒小时]')
UNREAD_COUNT_RE = re.compile(r'^\((\d+)\)$')   # "(1)" / "(12)"
# 千牛气泡顶部统计文字:"1个账号-1个联系人" / "2个账号-5个联系人" 等
ACCOUNT_COUNT_RE = re.compile(r'^\d+个账号-?\d+个联系人?$|^\d+个账号$|^\d+个联系人?$')
# 气泡固定按钮文字 — 出现这些可识别为聚合气泡(格式 B)
AGG_POPUP_BUTTONS = ("忽略全部", "打开主页面", "ignore all")
# 排除项:不是 buyer nick 的杂项文本(气泡里有但不是买家昵称的)
NON_NICK_TEXTS = {
    "忽略全部", "打开主页面", "ignore all", "open all", "ignore", "open",
    "新消息", "未读消息", "1个账号-1个联系人", "1个账号", "1个联系人",
    "消息提醒", "关闭", "钉",  # 千牛 9.97 气泡顶部
    "千牛", "千牛工作台", "接待中心", "AliWorkbench", "AliWorkBench",  # 软件自身
    "已读", "未读", "新", "最新",                     # 状态标签
}
# 状态标签 regex(超时 2 分钟 / 等待 5s 等)— 排除当 content
STATUS_LABEL_RE = re.compile(r'^(超时|等待|响应|延迟|未回复)[\d\s]*[分秒小时m s]+$|^超时[^?!,。]*$')


def _is_private_use_only(s: str) -> bool:
    """判断字符串是否完全是 unicode 私有区字符(U+E000..U+F8FF,
    千牛用图标字体如 U+E630 作 emoji 渲染)— 不是 buyer nick。"""
    if not s:
        return False
    return all(0xE000 <= ord(c) <= 0xF8FF for c in s)


def _find_qn_pids() -> set[int]:
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESS_NAMES:
                    pids.add(p.info['pid'])
            except Exception:
                pass
    except Exception:
        pass
    return pids


def _collect_text(ctrl, depth=0, max_depth=6) -> list[str]:
    if depth > max_depth:
        return []
    out = []
    try:
        n = ctrl.Name
        if n and n.strip():
            out.append(n.strip())
    except Exception:
        pass
    try:
        children = ctrl.GetChildren()
    except Exception:
        children = []
    for c in children:
        try:
            if c.IsOffscreen:
                continue
        except Exception:
            pass
        out.extend(_collect_text(c, depth + 1, max_depth))
    return out


def _is_popup(window, qn_pids: set[int], shop: str = "") -> bool:
    """判断是否千牛气泡。多种格式识别:
       - 格式 D(千牛 9.97 ⭐):ClassName='MessageMergeNotifyView'(直接命中,最可靠)
       - 格式 A(老气泡):含 tb_id + 时间标记
       - 格式 B(聚合):含 "忽略全部"/"打开主页面"
       - 格式 C(中间版):含店铺名 + 时间标记
    """
    try:
        if window.ProcessId not in qn_pids:
            return False
        if window.IsOffscreen:
            return False
        # ⭐ 千牛 9.97 直接按 ClassName 命中
        try:
            cls = window.ClassName or ""
            if cls in POPUP_CLASS_NAMES:
                return True
        except Exception:
            pass
        r = window.BoundingRectangle
        w = r.right - r.left
        h = r.bottom - r.top
        if w < 150 or w > 800 or h < 80 or h > 1000:
            return False
    except Exception:
        return False
    texts = _collect_text(window, max_depth=6)
    if not texts:
        return False
    # 格式 A:有 tb_id + 时间
    has_tb = any(TB_ID_RE.search(t) for t in texts)
    has_time = any(TIME_RE.search(t) for t in texts)
    if has_tb and has_time:
        return True
    # 格式 B:有"忽略全部"/"打开主页面"按钮
    has_agg_btn = any(any(btn in t for btn in AGG_POPUP_BUTTONS) for t in texts)
    if has_agg_btn:
        return True
    # 格式 B 兜底:含本店店铺名 + 任意 "(N)" 未读数
    if shop and any(shop in t for t in texts):
        if any(UNREAD_COUNT_RE.match(t) for t in texts):
            return True
    # 格式 C(单 buyer 新气泡):含店铺名 + 含时间标记(20s/分钟前)
    # 例:['1个账号-1个联系人', '定义新局势', '20s', '你家卖什么?', '从玉服务旗舰店']
    if shop and any(shop in t for t in texts):
        if has_time:
            return True
    return False


def _is_likely_nick(s: str, shop: str = "") -> bool:
    """判定是否像 buyer nick(短 + 无标点)。"""
    if not s or s in NON_NICK_TEXTS:
        return False
    if shop and s == shop:
        return False
    if any(btn in s for btn in AGG_POPUP_BUTTONS):
        return False
    if _is_private_use_only(s):
        return False
    if UNREAD_COUNT_RE.match(s):
        return False
    if ACCOUNT_COUNT_RE.match(s):
        return False
    if TIME_RE.search(s):
        return False
    if len(s) > 20:
        return False
    MSG_PUNCT = ',。!?:;、,.!?:;~~()()[][]"\'<><>《》“”‘’'
    if any(c in MSG_PUNCT for c in s):
        return False
    return True


def _is_likely_content(s: str, shop: str = "") -> bool:
    """判定是否像消息内容(长 或 含标点)。"""
    if not s or s in NON_NICK_TEXTS:
        return False
    if shop and s == shop:
        return False
    if any(btn in s for btn in AGG_POPUP_BUTTONS):
        return False
    if _is_private_use_only(s):
        return False
    if UNREAD_COUNT_RE.match(s):
        return False
    if ACCOUNT_COUNT_RE.match(s):
        return False
    if TIME_RE.search(s):
        return False
    if STATUS_LABEL_RE.match(s):       # 排除"超时2分钟" / "等待 5s" 等状态标签
        return False
    # 长 或 含标点 = 像内容
    MSG_PUNCT = ',。!?:;、,.!?:;~~()()[][]"\'<><>《》“”‘’'
    if len(s) > 20:
        return True
    if any(c in MSG_PUNCT for c in s):
        return True
    return False


def _parse_d(texts: list[str], shop: str = "") -> list[dict]:
    """格式 D(千牛 9.97):分别识别 nick(短无标点)和 content(长或带标点)。
    把 content 也带回来 -> sidebar 可直接用,跳过 scan_once 翻 ChatView UI。

    例:['消息提醒','1个账号-1个联系人','60s','定义新局势','从玉服务旗舰店',
         '好的,我介绍我朋友来购买啊。','忽略全部']
       -> [{'nick': '定义新局势', 'content': '好的,我介绍我朋友来购买啊。'}]
    """
    nicks = []
    contents = []
    for t in texts:
        s = t.strip()
        if _is_likely_nick(s, shop):
            nicks.append(s)
        elif _is_likely_content(s, shop):
            contents.append(s)

    items = []
    # 通常一个气泡 1 个 nick + 1 个 content
    if len(nicks) == 1 and contents:
        items.append({
            'nick': nicks[0],
            'tb_id': nicks[0] if TB_ID_RE.search(nicks[0]) else "",
            'time': "",
            'content': contents[-1],
        })
    else:
        for nick in nicks:
            items.append({
                'nick': nick,
                'tb_id': nick if TB_ID_RE.search(nick) else "",
                'time': "",
                'content': "",
            })
    return items


def _parse_a(texts: list[str]) -> list[dict]:
    """格式 A: 找 tb_id 周围的 nick + 时间 + 内容。"""
    items = []
    n = len(texts)
    i = 0
    while i < n:
        if TB_ID_RE.search(texts[i]):
            tb_id = texts[i]
            nick = texts[i - 1] if i >= 1 else ""
            j = i + 1
            t_str, content = "", ""
            while j < n:
                if TIME_RE.search(texts[j]):
                    t_str = texts[j]
                    if j + 1 < n:
                        content = texts[j + 1]
                    break
                j += 1
            items.append({'nick': nick, 'tb_id': tb_id,
                            'time': t_str, 'content': content})
            i = j + 1 if j < n else n
        else:
            i += 1
    return items


def _parse_c(texts: list[str], shop: str = "") -> list[dict]:
    """格式 C(单 buyer 新气泡):时间标记前是 nick,时间标记后是 content。
    例:['1个账号-1个联系人', '定义新局势', '20s', '你家卖什么?', '从玉服务旗舰店']
       → [{'nick': '定义新局势', 'time': '20s', 'content': '你家卖什么?'}]
    """
    items = []
    n = len(texts)
    for i in range(n):
        if not TIME_RE.search(texts[i]):
            continue
        # nick 紧邻时间之前
        if i == 0: continue
        nick = texts[i - 1].strip()
        if not nick or nick in NON_NICK_TEXTS:
            continue
        if shop and nick == shop:
            continue
        if any(btn in nick for btn in AGG_POPUP_BUTTONS):
            continue
        # content 在时间之后,跳过店铺名 / 状态标签 / 杂项,直到找到真正的消息内容
        # 也兼容"内容在时间之前"的情况(千牛 9.97 popup 文本顺序不固定):
        # 先扫时间之后,没找到再扫整个 texts 用 _is_likely_content 兜底
        content = ""
        for j in range(i + 1, n):
            t = texts[j].strip()
            if not t: continue
            if shop and t == shop: continue
            if t in NON_NICK_TEXTS: continue
            if any(btn in t for btn in AGG_POPUP_BUTTONS): continue
            if STATUS_LABEL_RE.match(t): continue   # 跳过"超时2分钟"等
            if not _is_likely_content(t, shop): continue
            content = t
            break
        # 兜底:全 texts 扫一遍,排除 nick 自身后取 _is_likely_content 第一个
        if not content:
            for t in texts:
                t = t.strip()
                if t == nick: continue
                if _is_likely_content(t, shop):
                    content = t
                    break
        items.append({
            'nick': nick,
            'tb_id': nick if TB_ID_RE.search(nick) else "",
            'time': texts[i],
            'content': content,
        })
    return items


def _parse_b(texts: list[str], shop: str = "") -> list[dict]:
    """格式 B: 提取所有"<nick>" — 出现在 "(N)" 之前的位置。
    跳过店铺名 / 按钮文字 / 已知非 nick 杂项。"""
    items = []
    n = len(texts)
    for i in range(n):
        m = UNREAD_COUNT_RE.match(texts[i])
        if not m:
            continue
        # nick 在 (N) 之前
        if i == 0:
            continue
        cand = texts[i - 1].strip()
        if not cand or cand in NON_NICK_TEXTS:
            continue
        if shop and cand == shop:
            continue
        if any(btn in cand for btn in AGG_POPUP_BUTTONS):
            continue
        # tb_id 也可作 nick(用 _click_buyer_in_list 统一处理 — 它按 TreeItem.Name 找)
        items.append({
            'nick': cand,
            'tb_id': cand if TB_ID_RE.search(cand) else "",
            'time': "",
            'content': "",
            'unread': int(m.group(1)),
        })
    return items


class PopupListener(QThread):
    """监听千牛新消息气泡,emit new_popup(nick, tb_id, content_preview)。"""

    new_popup = Signal(str, str, str)    # (nick, tb_id, content)

    def __init__(self, shop: str = "", parent=None):
        super().__init__(parent)
        self.shop = shop
        self._running = True
        self._seen: dict[str, float] = {}

    def stop(self):
        self._running = False
        self.wait(2000)

    def run(self):
        try:
            import uiautomation as auto  # noqa
        except Exception as e:
            print(f"[popup] uiautomation 不可用: {e}", file=sys.stderr)
            return
        print(f"[popup] 气泡监听启动(shop={self.shop})", file=sys.stderr)
        while self._running:
            try:
                self._tick()
            except Exception as e:
                print(f"[popup] tick err: {e}", file=sys.stderr)
            for _ in range(int(POLL_INTERVAL_S * 10)):
                if not self._running: return
                self.msleep(100)

    def _filter_real_buyers(self, items: list[dict]) -> list[dict]:
        """nick 必须在接待列表 TreeItem 里,过滤"千牛"等噪音。
        - 缓存有效(<30s) → 用缓存过滤
        - 缓存过期 → 异步重建,本轮直接放行(不阻塞 tick)
        - 缓存还没初始化(warmup 没完) → 直接放行
        """
        try:
            now = time.time()
            cache = getattr(self, "_buyer_cache", None)
            cache_ts = getattr(self, "_buyer_cache_ts", 0)
            # 异步重建(不阻塞当前 tick)
            if not getattr(self, "_buyer_cache_rebuilding", False):
                if cache is None or now - cache_ts > 30:
                    self._buyer_cache_rebuilding = True
                    import threading
                    def _rebuild():
                        try:
                            from qn_sidebar_qt.reception_scanner import list_reception_buyers
                            self._buyer_cache = set(list_reception_buyers())
                            self._buyer_cache_ts = time.time()
                        except Exception: pass
                        finally:
                            self._buyer_cache_rebuilding = False
                    threading.Thread(target=_rebuild, daemon=True,
                                       name="buyer-cache-rebuild").start()
            if not cache:
                return items   # 缓存还没就绪,黑名单已经过滤大部分噪音了
            return [it for it in items if it["nick"] in cache]
        except Exception:
            return items

    def _tick(self):
        import uiautomation as auto
        qn_pids = _find_qn_pids()
        if not qn_pids:
            return
        try:
            desktop = auto.GetRootControl()
            windows = desktop.GetChildren()
        except Exception:
            return
        now = time.time()

        for w in windows:
            try:
                if not _is_popup(w, qn_pids, shop=self.shop):
                    continue
            except Exception:
                continue
            texts = _collect_text(w, max_depth=6)
            # 优先级:A(完整含 tb_id) → C(时间) → B(未读数聚合) → D(只有 nick - 9.97 默认)
            items = (_parse_a(texts)
                       or _parse_c(texts, shop=self.shop)
                       or _parse_b(texts, shop=self.shop)
                       or _parse_d(texts, shop=self.shop))
            # 过滤:nick 必须在接待列表里(防止 "千牛" 之类的非 buyer 噪音)
            if items:
                items = self._filter_real_buyers(items)
            for it in items:
                nick = it['nick']
                if not nick:
                    continue
                sig = f"{nick}|{it.get('content','')}|{it.get('unread','')}"
                last = self._seen.get(sig, 0)
                if now - last < SIG_TTL_S:
                    continue
                self._seen[sig] = now
                # 简单清理
                if len(self._seen) > 500:
                    cutoff = now - SIG_TTL_S
                    self._seen = {k: v for k, v in self._seen.items() if v > cutoff}
                self.new_popup.emit(nick, it.get('tb_id', ''), it.get('content', ''))
