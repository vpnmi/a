# -*- coding: utf-8 -*-
"""排查并移除项目中重复的关键字：同一关键字在全项目只保留一处（首次出现）。"""
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
HTML_FILE = BASE / "category-nav.html"


def parse_html(html):
    """解析 category-nav.html，返回 list of list of (sec_title, list of items)。"""
    parts = html.split('<div class="panel" id="cate')
    result = []
    for i in range(1, min(len(parts), 11)):
        block = parts[i]
        idx_q = block.find('">')
        if idx_q != -1:
            block = block[idx_q + 2:]
        idx_next = block.find('<div class="panel" id="cate')
        if idx_next != -1:
            block = block[:idx_next]
        secs = re.findall(
            r'<div class="sec-title">([^<]*)</div><div class="sec-items">(.*?)</div></div>',
            block,
            re.DOTALL
        )
        groups = []
        for title, items_html in secs:
            items = re.findall(r"<span>([^<]*)</span>", items_html)
            groups.append((title.strip(), items))
        result.append(groups)
    return result


def dedupe_global(panels):
    """
    全局去重：每个关键字只保留第一次出现的位置，后续出现则从该组删除。
    返回 (panels_with_deduped_items, list of (kw, [locations]) 重复信息)
    """
    seen = {}  # keyword -> (cate_idx, sec_title)
    duplicates_log = []  # (keyword, [(cate_idx, sec_title), ...])
    new_panels = []

    for cate_idx, groups in enumerate(panels):
        new_groups = []
        for sec_title, items in groups:
            new_items = []
            for kw in items:
                kw = kw.strip()
                if not kw:
                    continue
                if kw not in seen:
                    seen[kw] = (cate_idx, sec_title)
                    new_items.append(kw)
                else:
                    first_cate, first_sec = seen[kw]
                    duplicates_log.append((kw, [(first_cate, first_sec), (cate_idx, sec_title)]))
            new_groups.append((sec_title, new_items))
        new_panels.append(new_groups)

    # 合并重复信息：同一关键字多次出现
    from collections import defaultdict
    dup_map = defaultdict(list)
    for kw, locs in duplicates_log:
        dup_map[kw].append(locs[1])
    dup_list = [(kw, [seen[kw]] + locs) for kw, locs in dup_map.items()]
    return new_panels, dup_list


def render_panel(groups):
    """将 (sec_title, list of items) 列表渲染成 HTML 片段。"""
    lines = []
    for title, items in groups:
        items_sorted = sorted(set(items), key=lambda x: (len(x), x))
        spans = "".join(f"<span>{s}</span>" for s in items_sorted)
        lines.append(f'        <div class="sec-group"><div class="sec-title">{title}</div><div class="sec-items">{spans}</div></div>')
    return "\n".join(lines)


def main():
    html = HTML_FILE.read_text(encoding="utf-8")
    panels = parse_html(html)
    total_before = sum(len(item) for groups in panels for _, items in groups for item in items)

    new_panels, dup_list = dedupe_global(panels)
    total_after = sum(len(items) for groups in new_panels for _, items in groups)
    removed = total_before - total_after

    # 重新生成 HTML
    parts = html.split('<div class="panel" id="cate')
    new_html_parts = [parts[0]]
    for i in range(1, min(len(parts), 11)):
        block = parts[i]
        idx_q = block.find('">')
        prefix_len = idx_q + 2 if idx_q != -1 else 3
        if len(block) < prefix_len:
            new_html_parts.append('<div class="panel" id="cate' + block)
            continue
        idx_placeholder = block.find('<div class="bottom-placeholder')
        tail = block[idx_placeholder:] if idx_placeholder != -1 else ""
        if idx_placeholder == -1:
            tail = ""
            body_end = len(block)
        else:
            body_end = idx_placeholder
        if i - 1 < len(new_panels):
            new_body = render_panel(new_panels[i - 1])
        else:
            new_body = block[prefix_len:body_end].strip()
        new_block = block[:prefix_len] + "\n" + new_body + "\n" + tail
        new_html_parts.append('<div class="panel" id="cate' + new_block)
    new_html = "".join(new_html_parts)
    if len(parts) > len(new_html_parts):
        new_html += "".join(parts[len(new_html_parts):])
    HTML_FILE.write_text(new_html, encoding="utf-8")

    primary_names = ["电脑/配件/办公/文具", "工业品/商业/农业/定制", "家电/手机/通信/数码", "家具/家装/家居/厨具",
                     "女装/男装/内衣/配饰", "女鞋/男鞋/运动/户外", "汽车/珠宝/文玩/箱包", "食品/生鲜/酒类/健康",
                     "母婴/童装/玩具/宠物", "技能/卡券/潮玩"]
    print(f"关键字总数：去重前 {total_before}，去重后 {total_after}，移除重复 {removed} 处。")
    if dup_list:
        print(f"以下关键字曾重复出现（已只保留首次出现）：")
        for kw, locs in sorted(dup_list, key=lambda x: -len(x[1]))[:50]:
            where = " | ".join(f"类目{i}[{s}]" for i, s in locs[:5])
            if len(locs) > 5:
                where += f" 等{len(locs)}处"
            print(f"  「{kw}」: {where}")
        if len(dup_list) > 50:
            print(f"  ... 共 {len(dup_list)} 个关键字有重复")
    return removed


if __name__ == "__main__":
    main()
