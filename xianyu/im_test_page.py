#!/usr/bin/env python3
"""
闲鱼 IM 测试页 - 仅打开 https://www.goofish.com/im，带压缩排查诊断。

----------------------------
「压缩」是否浏览器内核问题？—— 简要分析
----------------------------
可能原因归纳为三类，按优先级排查：

1) 视口/DPR（与内核或 Qt 集成有关）
   - QWebEngine 基于 Chromium，但 Qt 会把控件「逻辑像素」交给 Chromium 作为视口。
   - 高 DPI 下若未正确设置设备像素比(DPR)，内核拿到的「逻辑宽度」可能偏小，页面按小屏排版 → 显得压缩。
   - 诊断：看 window.innerWidth 是否接近 Qt 控件宽度；看 devicePixelRatio 是否异常（如远大于 1 且 innerWidth 很小）。

2) 站点自身 CSS / 响应式
   - 闲鱼 IM 可能对中间聊天区、气泡容器设了 max-width 或固定宽度，与内核无关。
   - 诊断：控制台会打印带 max-width 的节点；用 IM_TEST_WIDEN=1 注入放宽后若变宽，则属此类。

3) 内核版本/渲染差异
   - 打包的 Chromium 可能较旧，对 Flexbox/Grid 或某些 CSS 解析与最新 Chrome 不一致，导致布局略窄或换行过早。
   - 诊断：同一 URL 用系统 Chrome 打开对比；若 Chrome 正常而嵌入版压缩，再结合 DPR/视口数据判断是否内核或集成问题。

本脚本会输出：Qt 控件尺寸、页面 innerWidth/body 宽、DPR、viewport meta，便于区分 1) 与 2)，并辅助判断 3)。
----------------------------

用法：
  python im_test_page.py

排查压缩原因：
  1. 看窗口标题栏：会显示 [Qt View 宽×高] 和 [视口 宽×高 body宽 DPR=?]。
     - 若 Qt View 很大但 innerWidth 明显更小 → 怀疑 DPR/视口（内核或集成）。
     - 若 innerWidth 正常但 body 或内容区仍窄 → 多半是页面 CSS（max-width）。
  2. 控制台会打印 DPR、viewport meta、以及带 max-width 的元素。
  3. 尝试放宽页面 max-width： set IM_TEST_WIDEN=1 后重跑（见上）。
"""

import sys
import os

script_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(script_dir)
sys.path.insert(0, script_dir)

try:
    from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QSizePolicy
    from PyQt6.QtCore import QUrl, QEvent
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineSettings
    PYQT_AVAILABLE = True
except ImportError:
    PYQT_AVAILABLE = False

IM_URL = "https://www.goofish.com/im"
# 设置环境变量 IM_TEST_WIDEN=1 时，加载后注入 CSS 放宽页面 max-width，用于排查压缩原因
INJECT_WIDEN_CSS = os.environ.get("IM_TEST_WIDEN", "").lower() in ("1", "true", "yes")

# 油猴脚本路径（与 im_test_page.py 同目录）
USERSCRIPT_PATH = os.path.join(script_dir, "goofish-im-fullpage.user.js")


def _load_userscript():
    """读取 goofish-im-fullpage.user.js，去掉 UserScript 头后返回脚本内容；文件不存在则返回空字符串"""
    if not os.path.isfile(USERSCRIPT_PATH):
        return ""
    with open(USERSCRIPT_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    lines = content.split("\n")
    out = []
    skip = False
    for line in lines:
        if "==UserScript==" in line:
            skip = True
            continue
        if skip and "==/UserScript==" in line:
            skip = False
            continue
        if not skip:
            out.append(line)
    return "\n".join(out).strip()


def _inject_userscript(page):
    """将油猴脚本内容注入页面并执行（通过 script.textContent + appendChild）"""
    import json as _json
    body = _load_userscript()
    if not body:
        print("[IM测试] 未找到 goofish-im-fullpage.user.js，跳过油猴脚本注入")
        return
    try:
        escaped = _json.dumps(body)
        js = "var s=document.createElement('script');s.textContent=" + escaped + ";document.documentElement.appendChild(s);"
        page.runJavaScript(js, lambda _: None)
        print("[IM测试] 已注入油猴脚本: goofish-im-fullpage.user.js")
    except Exception as e:
        print("[IM测试] 注入油猴脚本失败:", e)


def _diagnose_js():
    """在页面内执行：视口、DPR、viewport meta、body 宽、带 max-width 的元素（用于区分内核/视口 vs 站点 CSS）"""
    return r"""
(function() {
    var w = window.innerWidth, h = window.innerHeight;
    var dpr = typeof window.devicePixelRatio !== 'undefined' ? window.devicePixelRatio : 1;
    var bodyW = document.body ? document.body.clientWidth : 0;
    var docW = document.documentElement ? document.documentElement.clientWidth : 0;
    var screenW = typeof screen !== 'undefined' ? screen.width : 0;
    var viewportMeta = '';
    try {
        var meta = document.querySelector('meta[name="viewport"]');
        if (meta && meta.content) viewportMeta = meta.content;
    } catch (e) {}
    var maxWidthEls = [];
    try {
        var all = document.querySelectorAll('body, #root, [class*="ayout"], [class*="ontent"], [class*="ain"]');
        for (var i = 0; i < Math.min(all.length, 20); i++) {
            var el = all[i];
            var style = window.getComputedStyle(el);
            var mw = style.maxWidth;
            if (mw && mw !== 'none' && mw !== '0px') {
                maxWidthEls.push({ tag: el.tagName, cn: (el.className || '').slice(0, 40), maxWidth: mw });
            }
        }
    } catch (e) { maxWidthEls = [{ err: String(e) }]; }
    return JSON.stringify({
        viewportW: w, viewportH: h, bodyW: bodyW, docW: docW,
        devicePixelRatio: dpr, screenWidth: screenW, viewportMeta: viewportMeta,
        maxWidthEls: maxWidthEls.slice(0, 6)
    });
})();
"""


def _widen_css():
    """尝试放宽常见容器的 max-width（排查是否为站点自身 CSS 导致压缩）"""
    return """
    body, #root, [class*="Layout"], [class*="layout"], [class*="Content"], [class*="content"], [class*="Main"], [class*="main"] { max-width: none !important; }
    """


def _hide_im_ui_css():
    """隐藏闲鱼 IM 页：顶部 header、右侧悬浮导航、满意度调研浮层"""
    return """
    #header, .header-container--aDXdJ7le { display: none !important; }
    .sidebar-item-container--v4xAR42T { display: none !important; }
    .surveyWrap--AIOCv3Ld { display: none !important; }
    """


def _fullscreen_im_css():
    """取消 max-width、左侧留白；右侧聊天区中间填满并可滚动"""
    return """
    #ice-container, #content, .content-container--gIWgkNkm, [class*="im-main"], .ant-layout.ant-layout-has-sider { max-width: none !important; }
    .ant-layout-sider, [class*="conversation-list"], [class*="conv-header"], [class*="conv-list-scroll"], .ant-layout-sider-children { padding-left: 0 !important; margin-left: 0 !important; }
    .ant-layout-content { padding-left: 0 !important; margin-left: 0 !important; }
    .ant-layout.ant-layout-has-sider { height: 100vh !important; display: flex !important; }
    .ant-layout-content {
        display: flex !important; flex-direction: column !important; min-height: 0 !important; flex: 1 1 0 !important;
    }
    #message-list-scrollable, [class*="message-list-reverse"], .scroll-container--WObNWx73 {
        flex: 1 1 0 !important; min-height: 0 !important; overflow-y: auto !important;
    }
    [class*="sendbox"] { flex-shrink: 0 !important; }
    """


def _force_fullwidth_js():
    """仅将 viewport 设为 device-width，便于宽屏铺满"""
    return r"""
    (function(){
        var meta = document.querySelector('meta[name="viewport"]');
        if (meta) meta.setAttribute('content', 'width=device-width, initial-scale=1');
        else {
            var m = document.createElement('meta');
            m.name = 'viewport';
            m.content = 'width=device-width, initial-scale=1';
            document.head.appendChild(m);
        }
    })();
    """


class IMTestPage(QWebEnginePage):
    """加载 IM 页，支持诊断与可选放宽 max-width"""
    def __init__(self, profile, parent=None):
        super().__init__(profile, parent)
        self._main_window = parent
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, True)
        self.loadFinished.connect(self._on_load_finished)

    def _on_load_finished(self, ok):
        if not ok or not self.url().host().endswith("goofish.com"):
            return
        self.runJavaScript(_diagnose_js(), self._on_diagnose_result)
        # 隐藏顶部 header 与右侧悬浮导航，并让聊天区域全屏占满视口
        import json as _json
        hide_css = _json.dumps(_hide_im_ui_css())
        self.runJavaScript(
            "var s=document.createElement('style');s.textContent=" + hide_css + ";document.head.appendChild(s);",
            lambda _: None
        )
        fullscreen_css = _json.dumps(_fullscreen_im_css())
        self.runJavaScript(
            "var s=document.createElement('style');s.textContent=" + fullscreen_css + ";document.head.appendChild(s);",
            lambda _: None
        )
        self.runJavaScript(_force_fullwidth_js(), lambda _: None)
        if INJECT_WIDEN_CSS:
            css_escaped = _json.dumps(_widen_css())
            self.runJavaScript(
                "var s=document.createElement('style');s.textContent=" + css_escaped + ";document.head.appendChild(s);",
                lambda _: None
            )
        # 注入油猴脚本 goofish-im-fullpage.user.js（整页铺满、左侧工具栏、搜索框、右侧面板折叠等）
        _inject_userscript(self)

    def _on_diagnose_result(self, result):
        if self._main_window and hasattr(self._main_window, "_set_diagnose"):
            self._main_window._set_diagnose(result)


class IMTestWindow(QMainWindow):
    """网页内只显示聊天窗口，无边框无背景"""
    def __init__(self):
        super().__init__()
        self._diagnose_str = ""
        self.setWindowTitle("闲鱼 IM 测试 - goofish.com/im")
        self.setMinimumSize(1280, 800)
        self.resize(1400, 900)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)

        profile = QWebEngineProfile("im_test_profile", self)
        profile.setHttpUserAgent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
        )
        self._view = QWebEngineView(self)
        self._view.setMinimumSize(1280, 760)
        self._view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        page = IMTestPage(profile, self)
        self._view.setPage(page)
        layout.addWidget(self._view)
        self._view.load(QUrl(IM_URL))

        self._view.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self._view and event.type() == QEvent.Type.Resize:
            self._update_title()
        return super().eventFilter(obj, event)

    def _update_title(self):
        # 桌面端模式不再改标题
        pass

    def _set_diagnose(self, result):
        try:
            if result is None:
                self._diagnose_str = "页面未返回诊断"
            else:
                import json
                d = json.loads(result) if isinstance(result, str) else result
                vw, vh = d.get("viewportW", "?"), d.get("viewportH", "?")
                bw = d.get("bodyW", "?")
                dpr = d.get("devicePixelRatio", "?")
                vmeta = (d.get("viewportMeta") or "").strip()[:50]
                self._diagnose_str = "视口 %s×%s body %s DPR %s" % (vw, vh, bw, dpr)
                elist = d.get("maxWidthEls") or []
                if elist:
                    self._diagnose_str += " maxW:%d" % len(elist)
                print("[IM诊断] 视口: %s×%s, body宽: %s, devicePixelRatio: %s, viewport meta: %s" % (vw, vh, bw, dpr, vmeta or "(无)"))
                print("         screen.width: %s" % d.get("screenWidth", "?"))
                for e in elist[:5]:
                    print("  ", e.get("tag"), e.get("cn"), e.get("maxWidth"))
        except Exception as e:
            self._diagnose_str = "诊断解析失败: " + str(e)
        self._update_title()


def main():
    if not PYQT_AVAILABLE:
        print("请先安装 PyQt6 与 PyQt6-WebEngine: pip install PyQt6 PyQt6-WebEngine")
        sys.exit(1)
    if INJECT_WIDEN_CSS:
        print("[IM测试] 已设置 IM_TEST_WIDEN=1，将注入 CSS 放宽页面 max-width")
    app = QApplication(sys.argv)
    w = IMTestWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
