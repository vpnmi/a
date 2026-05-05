# 主 UI 文件功能分析（xianyu_browser_ui.py）

主文件约 2609 行，建议按「主标签页」拆成独立文件，避免单文件过大导致卡顿。

---

## 一、主标签结构（3 个）

| 主标签     | 说明                     | 建议独立文件    |
|------------|--------------------------|-----------------|
| IM聊天     | 内嵌浏览器、扫码登录、滑块、油猴 | `ui_tab_im.py`  |
| 功能区     | Cookie + 6 个子 Tab      | `ui_tab_function.py` |
| 商品采集   | 单商品/关键字/整店采集到数据库 | `ui_tab_collect.py`  |

---

## 二、功能区子 Tab（6 个）

| 子 Tab           | 功能概要                     | 主要方法 |
|-----------------|------------------------------|----------|
| 获取商品详情    | 输入商品 ID/URL，获取详情、一键采集发布 | `_fetch_item_detail`, `_on_detail_result`, `_collect_and_publish` |
| 订单详情        | 输入订单号，获取订单详情     | `_fetch_order_detail`, `_on_order_detail_result` |
| 买到的/我卖出的 | 我买到、我卖出、下一页       | `_fetch_order_list`, `_fetch_order_list_next_page`, `_on_order_list_result` |
| 搜索商品        | 关键词搜索、下一页           | `_fetch_search_results`, `_fetch_search_next_page`, `_on_search_result` |
| 店铺商品列表    | 用户 ID/店铺 URL 拉列表、一键复制全店 | `_fetch_shop_item_list`, `_on_shop_item_list_result`, `_copy_whole_shop_and_publish` |
| 发货            | 订单号确认发货；商品 ID 上架/下架/删除 | `_confirm_ship`, `_on_ship_result`, `_upshelf_item_by_id`, `_downshelf_item_by_id`, `_delete_item_by_id` |

---

## 三、商品采集页功能

| 功能       | 说明                     | 主要方法 |
|------------|--------------------------|----------|
| 单商品采集 | 商品 ID/URL → 采集到 DB  | `_collect_single_to_db`, `_build_source_json_from_detail` |
| 关键字采集 | 关键字 → 当前页结果入库   | `_collect_by_keyword` |
| 整店采集   | 店铺链接/user_id → 全店入库 | `_collect_shop_all` |
| 采集日志   | 本页结果输出             | `_collect_log` |

---

## 四、主窗口共用（保留在主文件或 ui_common）

- **Cookie / 日志**：`_log`, `_get_cookie`, `_refresh_cookie`, `_on_cookie_added`, `_parse_document_cookie`, `_get_web_cookie_then`, `_need_cookie`
- **提取 ID**：`_extract_item_id`, `_extract_user_id`, `_extract_order_id`
- **浏览器**：`_current_webview`, `_add_browser_tab`, `_close_browser_tab`, `_browser_back/forward/refresh`, `_on_browser_tab_title`, `_create_popup_page`
- **滑块**：`_check_slider_trigger`, `_on_slider_*`, `_js_detect_slider`, `_js_get_slider_location`, `_js_do_slider_drag`
- **页面 fetch**：`_fetch_publish_via_page_fetch`, `_fetch_delete_via_page_fetch`, `_fetch_downshelf_via_page_fetch`, `_fetch_upshelf_via_page_fetch`, `_fetch_sell_order_via_page_fetch`, `_fetch_buy_order_via_page_fetch`, `_fetch_order_list_via_browser`
- **地址**：`_addr_is_complete`, `_search_address_via_browser`

---

## 五、拆分后主文件职责

- 创建 `QApplication`、主窗口。
- 提供上述「共用」方法（或从 `ui_common` 引入）。
- 调用各 tab 模块的 `build_xxx_tab(self)` 得到 3 个 QWidget，加入 `main_tabs`。
- 主文件仅做组装与桥接，目标行数控制在数百行内。

---

## 六、文件与行数预估

| 文件                 | 内容                     | 预估行数  |
|----------------------|--------------------------|-----------|
| `xianyu_browser_ui.py` | 主入口 + 共用桥方法      | 400～600  |
| `ui_common.py`       | 全局 JS、常量、小工具     | 100～200  |
| `ui_tab_im.py`       | IM 聊天 UI + 浏览器/滑块 | 400～500  |
| `ui_tab_function.py` | 功能区 6 子 Tab UI + 逻辑 | 900～1100 |
| `ui_tab_collect.py`  | 商品采集 UI + 逻辑        | 250～350  |

这样主 UI 文件体积明显减小，后续维护和扩展按 tab 改对应文件即可。
