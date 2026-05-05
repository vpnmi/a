# ui_tab_collected_mgmt.py 拆分与精简建议

## 已完成的优化（本次执行）

- **新建内部包 `ui_tab_collected_mgmt_pkg/`**：`common.py` 抽取 DB/日志/分页/时间/店铺解析/详情缓存/样式常量，主文件从 `ui_tab_collected_mgmt_pkg.common` 导入，减少主文件约 270 行重复。
- **失败列表解析统一**：新增 `parse_fail_ids(fail_ids)`，在 `_update_publish_filter_counts`、`_refresh_table`（failed / pending 分支）三处复用，去掉重复的 for 循环解析。
- **每页条数解析统一**：新增 `parse_page_size_from_combo_text(text)`，商品管理页与数据分析页的「每页 100/300/500」下拉框共用，两处 `_on_*_page_size_changed` 改为调用该函数。
- **按钮样式常量**：在 common 中定义 `BTN_STYLE_ACTIVE`、`BTN_STYLE_PENDING`、`BTN_STYLE_SYNC`、`BTN_STYLE_DOWNSHELF`、`BTN_STYLE_DELETE`、`BTN_STYLE_FETCH`、`BTN_STYLE_NORMAL`，主文件中所有对应 `setStyleSheet` 与 `_set_publish_filter` 内样式均改为使用常量。
- **主入口不变**：仍为 `ui_tab_collected_mgmt.py`，对外 `from ui_tab_collected_mgmt import build_collected_mgmt_tab, build_analytics_tab, ...` 无需修改。

---

## 一、建议的模块拆分

把当前单文件 4000+ 行拆成「一个主入口 + 若干子模块」，主文件只做导入和 `build_*` 入口，具体逻辑在子模块里。

```
ui_tab_collected_mgmt/
  __init__.py           # 对外只暴露 build_collected_mgmt_tab, build_analytics_tab
  common.py             # 纯工具：_db, _mgmt_log, _get_page_size, _get_publish_filter, 时间/格式化等
  table_render.py       # 表格渲染：_render_db_page, _render_shop_page, _apply_db_items_to_table 等
  refresh.py            # 列表加载与刷新：_refresh_table, _load_db_page, _load_shop_page, 缓存/差额逻辑
  filters.py            # 筛选与分页：_set_publish_filter, _update_publish_filter_counts, 上一页/下一页
  publish_flow.py       # 发布流程：_do_publish_selected, _publish_next, 二次确认、AI 改写、批量发布
  batch_actions.py     # 下架/删除/删旧发新：_do_downshelf_from_mgmt, _do_delete_from_mgmt, _do_delete_and_republish
  analytics.py          # 数据分析 Tab：build_analytics_tab, _do_analytics_fetch_*, _apply_analytics_list_result
  build_mgmt.py         # 商品管理 Tab：build_collected_mgmt_tab（只拼 UI，业务调 common/refresh/filters）
```

主入口 `ui_tab_collected_mgmt.py`（或改为 `ui_tab_collected_mgmt/__init__.py`）仅保留：

- 从子模块 import 并 re-export `build_collected_mgmt_tab`, `build_analytics_tab`
- 若有少量只给本页用的胶水代码可保留在主入口，其余一律迁到上述模块

这样单文件行数会明显下降，职责清晰，后续改「列表加载」或「发布」时只需动对应文件。

---

## 二、可抽的重复逻辑（去冗余）

### 2.1 两套 Tab 的 UI 构建重复

- **商品管理**（build_collected_mgmt_tab）和 **数据分析**（build_analytics_tab）里都有：
  - 每页条数：`combo_page_size` 的 100/300/500、`_on_page_size_changed` 的 try/except 解析
  - 上一页/下一页按钮样式、lbl_page
  - 表格 + 操作日志区域

**建议**：抽出共用函数，例如：

- `_add_page_size_combo(main_window, tab_prefix, on_change)`  
  内部创建 QComboBox、解析 100/300/500、绑定 `currentIndexChanged`，避免两处各写一遍。
- `_add_pagination_buttons(main_window, tab_prefix, on_prev, on_next)`  
  创建上一页/下一页 + lbl_page，统一样式。
- 表格列定义若两页结构类似，可用「列配置 list + 统一建表」减少重复。

### 2.2 tab_prefix 与 getattr 的重复

- 大量 `getattr(main_window, f"{tab_prefix}_xxx", None)`、`setattr(main_window, f"{tab_prefix}_xxx", val)`。
- 两套前缀：`collected_mgmt` / `collected_analytics`，逻辑分支几乎一样，只是前缀和部分按钮不同。

**建议**：

- 用 1～2 个「Tab 配置」dict，例如：
  - `TAB_CONFIG = {"collected_mgmt": {"filters": ["all","pending","published","failed"], ...}, "collected_analytics": {...}}`
- 通用逻辑写一份，根据 `tab_prefix` 从配置取「有哪些筛选按钮、是否显示发布选中」等，减少 if/else 和重复的 getattr/setattr。

### 2.3 分页与「当前页」逻辑重复

- `_load_db_page`、`_load_shop_page`、数据分析页的翻页，都是：算 offset → 查一页 → 写 cache → `_render_*_page`。
- 可抽象成：`_load_one_page(main_window, tab_prefix, page, source="db"|"shop")`，内部根据 source 调 db 或 shop 的查询，再统一写 cache 和渲染。

---

## 三、可精简的兜底/冗余代码

### 3.1 静默吞掉的异常（except 后只 pass）

- 文件中约 179 处 `except Exception` 或 `except ... pass`，很多是「防止崩但不想打日志」的兜底。
- **建议**：
  - 与业务强相关的（如 DB、网络）：至少 `logger.debug` 或 `logger.warning` 一次，便于排查。
  - 纯 UI 兜底（如取不到 widget）：可保留静默，但集中写为 `_safe_get_attr(main_window, key, default)`，避免到处写 `getattr(..., None) or default`。

### 3.2 getattr(main_window, "xxx", None) or 默认值

- 大量 `getattr(main_window, "collected_mgmt_xxx", None) or set()` / `or []` / `or {}`。
- **建议**：
  - 在 `build_*` 时**统一初始化**所有用到的 main_window 属性（如 `collected_mgmt_last_publish_fail_ids = set()`），后续用 getattr 时就不必再写 `or set()`。
  - 或提供 `_state(main_window, tab_prefix)` 返回一个小对象，集中管理该 tab 的 state（如 fail_ids、cache、page），避免 189 处散落的 tab_prefix/getattr。

### 3.3 重复的「失败列表」解析

- `collected_mgmt_last_publish_fail_ids` 的解析（id= / source_item_id）在 `_refresh_table`、`_update_publish_filter_counts`、`_render_db_page` 等多处重复。
- **建议**：抽成 `_parse_fail_ids(fail_ids) -> (exclude_collect_ids, exclude_source_item_ids)`，一处实现，多处调用。

### 3.4 样式字符串重复

- 多处 `"QPushButton { background: #E91E63; color: white; padding: 6px 12px; }"` 等相同样式。
- **建议**：在 common 或单独 `styles.py` 里定义常量，如 `BTN_STYLE_ACTIVE`、`BTN_STYLE_PENDING`，统一引用。

---

## 四、实施顺序建议

1. **先做「不挪文件」的精简**（风险小、收益快）  
   - 抽：`_parse_fail_ids`、页数 combo 解析、分页按钮+样式常量。  
   - 在 build 时统一初始化 main_window 上该 tab 的所有状态，减少 `or set()`/`or []`。

2. **再拆「列表刷新」**  
   - 把 `_refresh_table` 和缓存/差额/首屏加载拆到 `refresh.py`，长函数拆成 `_load_all_or_pending_first_page`、`_load_published_page` 等小函数。

3. **再拆「发布流程」**  
   - `_publish_next` 拆成「参数准备 → 单次发布 → 结果处理 → 链式下一单」，独立到 `publish_flow.py`。

4. **最后拆 UI 构建与两 Tab 共用**  
   - 抽 `_add_page_size_combo`、`_add_pagination_buttons`，再建 `ui_tab_collected_mgmt/` 包，把 common / refresh / filters / publish_flow / build_mgmt / analytics 迁进去。

按上述顺序做，可以逐步减少垃圾、重复和冗余兜底，同时保持可回滚、可测试。若你愿意，我可以从「第 1 步：抽 _parse_fail_ids + 页数解析 + 样式常量」开始改具体代码。
