# AI 客服（知识库与产品库）任务清单与进度

依据 `AI客服_知识库与产品库_完整设计方案.md` 与阶段实施顺序整理。

---

## 总体任务清单

### 阶段一：知识库（表 + UI + CRUD）

| # | 任务 | 状态 |
|---|------|------|
| 1 | 建表：ai_kb_global_prompt、ai_kb_category_prompt、ai_kb_entries、ai_kb_item_prompt、ai_category_item（db_schema_mysql.py 迁移） | ✅ 已完成 |
| 2 | 知识库 DB 访问层（db_ai_kb.py）+ db_manager 暴露 ai_kb_* | ✅ 已完成 |
| 3 | AI 客服页：创建产品分类树（custom_category_tree）、关联知识库（分类提示词 + 知识条目）、知识库设计（整体/商品提示词）UI 与 CRUD | ✅ 已完成 |

### 阶段二：产品库 — 添加商品

| # | 任务 | 状态 |
|---|------|------|
| 11 | 「添加商品」弹窗：从当前店铺已发布商品（get_collected_items + publish_status=published）拉列表，支持按 ID/关键字筛选 | ✅ 已完成 |
| 12 | 勾选商品后写入 ai_category_item（user_id、cookie_id、category_id、item_id），重复跳过 | ✅ 已完成 |

### 阶段二：对话接入（三级提示词 + category_id 解析）

| # | 任务 | 状态 |
|---|------|------|
| 7 | 会话时用 item_id 解析 category_id（调用 ai_kb_get_category_id_by_item） | ⬜ 未做 |
| 8 | 按 category_id 取分类提示词 + 知识条目，按 item_id 取商品提示词，拼装进 prompt | ⬜ 未做 |
| 9 | 在现有 AI 回复链路（browser_message_handler / ai_reply_engine）中接入上述拼装并调 LLM | ⬜ 未做 |

### 阶段三及以后（设计文档中的后续）

| # | 任务 | 状态 |
|---|------|------|
| - | 多租户/多店铺严格隔离、知识库版本记录 | ⬜ 未做 |
| - | RAG：知识条目分块、向量化、检索、重排序（可选） | ⬜ 未做 |
| - | 多轮填槽、置信度与兜底话术、A/B 测试等（可选） | ⬜ 未做 |

---

## 当前进度小结

- **已完成**：阶段一全部（建表、DB 层、分类树 + 关联知识库 + 知识库设计 UI）；阶段二「添加商品」全部（任务 11、12）。
- **未做**：阶段二「对话接入」任务 7、8、9（item_id→category_id、三级提示词拼装、接入现有回复链路）。

---

## 启动错误修复说明

若出现：

```text
UnboundLocalError: cannot access local variable 'load_global_prompt' where it is not associated with a value
```

原因：在 `build_ai_customer_tab` 中，`main_window._load_ai_kb_global_on_show = load_global_prompt` 出现在 `def load_global_prompt():` **之前**，Python 将 `load_global_prompt` 视为局部变量，在赋值时尚未定义。

**修复**：保证该赋值语句**仅出现一次**，且**位于** `def load_global_prompt():` **之后**（即写在「知识库设计」整体提示词加载/保存按钮逻辑之后）。当前代码中应在约 502 行附近，且无其它更早的 `_load_ai_kb_global_on_show = load_global_prompt`。
