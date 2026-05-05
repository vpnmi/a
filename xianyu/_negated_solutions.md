# 否定/不成功方案記錄

本文件用於記錄在專案中已測試但結論為**否定**或**不成功**的方案，避免後續重複提出相同錯誤方案。

---

## 使用說明
- 每次執行前先閱讀此文件。
- 僅記錄：已實際測試且結論為「不可行/不採用」的方案。
- 簡要寫明：方案描述、原因/結論、日期（可選）。

---

## 記錄列表

- **使用 Qt.WidgetAttribute.WA_ClipChildren 裁剪标签黄色溢出**：PyQt6 的 `Qt.WidgetAttribute` 枚举中无 `WA_ClipChildren`，运行时报 `AttributeError: type object 'WidgetAttribute' has no attribute 'WA_ClipChildren'`。已改为仅依靠 tab 外边距与内层 tab_inner 限制黄色背景范围。

---

*最後更新：2025-03-11*
