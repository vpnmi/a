"""意图检测边界测试：确认 Open WebUI 内部元请求 / 长历史不会误触发画图。

跑法： python test_intent_edgecases.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).parent / "webtoapi"
sys.path.insert(0, str(ROOT))

from api.chat2api import _detect_image_intent, _is_openwebui_meta_prompt  # type: ignore


CASES = [
    # (text, should_hit)
    ("画一只橘猫在窗台晒太阳", True),
    ("生成一张老师上课的照片", True),
    ("draw a picture of a cat", True),
    ("generate an illustration of space", True),
    ("今天天气怎么样", False),
    ("帮我翻译一下这段话", False),
    # Open WebUI follow-up meta prompt（节选自真实日志）
    (
        "### Task:\nSuggest 3-5 relevant follow-up questions or prompts that the user "
        "might naturally ask next in this conversation as a **user**, based on the chat "
        "history, to help continue or deepen the discussion.\n"
        "### Chat History:\n<chat_history>\nUSER: 生成一 笔记本和 🖱️\n"
        "ASSISTANT: ```image_creator\n{\"prompt\":\"生成一张写实图片...\",\"size\":\"1024x1024\"}\n"
        "</chat_history>",
        False,
    ),
    # Open WebUI title generation
    (
        'Create a concise, 3-5 word title summarizing the chat history.\n'
        '### Output:\nJSON format: { "title": "your concise title here" }',
        False,
    ),
    # Open WebUI tag generation
    (
        'Generate 1-3 broad tags categorizing the main themes.\n'
        '### Output:\nJSON format: { "tags": ["tag1", "tag2"] }',
        False,
    ),
    # 长 prompt（> 400 字）应该不触发
    ("帮我" + "画一只橘猫 " * 200, False),
]


def main():
    ok = 0
    bad = 0
    for text, expect in CASES:
        hit = _detect_image_intent(text)
        meta = _is_openwebui_meta_prompt(text)
        short = (text[:50] + "...") if len(text) > 50 else text
        mark = "OK " if hit == expect else "FAIL"
        if hit == expect:
            ok += 1
        else:
            bad += 1
        print(f"[{mark}] expect={expect} hit={hit} meta={meta} | {short!r}")
    print(f"\n{ok} passed, {bad} failed")
    sys.exit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
