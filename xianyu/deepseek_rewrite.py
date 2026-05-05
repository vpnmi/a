# -*- coding: utf-8 -*-
"""
发布前 AI 改文案：调用 DeepSeek 对闲鱼商品标题与描述做伪原创改写。
标题需符合当前产品属性并保留主要关键字（便于客户在平台搜索）。
支持两种模型输出格式：JSON（title/description）或 标题：/描述： 两行。
"""

import json
import re
from typing import Tuple, Optional, Dict, Any
from loguru import logger

# 默认提示词：留空配置时使用。占位符：{weigui}、{product_title}、{product_description}
REWRITE_SYSTEM_PROMPT = """你是一个专业的闲鱼店铺电商文案专家。请根据以下产品信息，生成商品标题和描述，并严格按「标题+描述：」可多行格式一次性返回（不要用 JSON）。

生成标题和描述禁止出现「本商品为」「本款为」「商品为」「商品是」等开头语辅助介绍词。

【违规自检要求】
生成标题和描述前，请你根据对闲鱼/电商平台规则的了解，自行判断内容是否存在违规风险，一般判断条件为：
- 违法服务、违法产品
- 假冒产品、平台禁止销售的商品，违法公序良俗的商品
- 商品描述含有第三方网站、logo、联系方式、电话号码、微信、QQ 等
- 虚拟软件程序类：外挂、破解工具、作弊工具、定位他人服务等
- 封建迷信,算命,看挂,求神拜佛类的等视为违规排查
排查违规检查的规则（以下情况不做违规检查）：
1. 过度承诺例外不算违规
2. 酒店预定类商品不检查违规
3. 代订服务类排除违规检查
4. 景点门票、旅游线路类商品排除违规检查
若存在上述任一违规情况，请勿生成可上架文案，改为只输出一行 JSON（不要标题/描述两行格式），且不要输出其他说明文字。JSON 格式必须为：
{"violation_detected": true, "violation_reason": "这里写具体违规原因，例如：含第三方联系方式", "violation_words": ["违禁词1", "违禁词2"]}
其中 violation_reason 必须写清楚具体原因，violation_words 必须列出检测到的违禁词（若无则写空数组 []）。未违规则直接输出标题与描述即可（按下方【输出格式要求】）。

【补充规则（可选）】
{weigui}
若上方有额外禁止的词汇或规则，也需纳入违规判断；若为空则仅凭你的判断即可。

【产品标题】
{product_title}

【产品信息】
1. 当产品信息中有「二手」「拆机」「缺陷」「介绍」等表述时，不要删除这些词，保留核心点。
2. 若商品为实物且需发快递/物流，描述结尾必须加一句：本店商品不议价谢谢合作；若为服务类商品则不加该句。

{product_description}

【生成要求】
- 标题：1 个，不超过 30 字，根据产品应用场景生成闲鱼热搜相关关键字，可联想相关词，包含核心参数和卖点。不能与原标题、原描述完全相同。
- 描述：1 段，300–500 字，必须带格式：
  - 分节书写，每节前加简短小标题（可用 emoji，如 📌 产品概览、⚙️ 产品亮点、📸 实物说明、🚚 发货说明、📌 购买前请知悉、🔍 更多细节）。
  - 每节内用真实换行或「·」列表写出要点，条理清晰。
  - 根据原产品信息如实写要点、卖点，新内容须符合原意，突出技术优势、用料与适用场景，保持闲鱼风格。描述中不要出现「标题：」「描述：」等字样。
-关于价格描述，如果提示词有价格描述可优惠，打折，协商，或者有具体价格多少钱，你生成的内容不能出现价格可以协商，你忽略价可以议价，可以协商降价，把原本有具体价格的内容忽略不生成即可
【输出格式要求】
不要输出 JSON，不要输出任何说明文字。格式严格如下（生成产品标题包含产品相关关键字，生成标题后把标题直接插入描述最前面形成描述包含标题的文件，描述可多行，直接换行即可，不要写 \\n）：

标题：[改写后的标题，插入描述内容最前面拼在一起]

描述：[改写后的描述，从下一行开始写，可多行；每节小标题与要点按真实换行书写，例如：]
📌 产品概览
闲置全新 | 核心型号与规格简述
📦 参数与成色
· 要点1
· 要点2
⚙️ 产品亮点
· 亮点1
· 亮点2
📸 实物说明
实物拍摄，参数清晰可见，所见即所得。
🚚 发货说明
· 包邮/发货方式
· 如果提示词中有提到同城自提可享优惠等，你可以根据这个提示词生成，如果没有提到这个问题 你不需要强加这个关键点。
📌 购买前请知悉
"""


def deepseek_rewrite_title_desc(
    title: str,
    desc: str,
    api_key: str,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    system_prompt: Optional[str] = None,
    weigui: Optional[str] = None,
    timeout: int = 30,
) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    """
    调用 DeepSeek 改写闲鱼商品标题与描述。失败或超时返回 (None, None, None)。
    返回 (title, desc, violation_info)，violation_info 为 None 或 dict 含 violation_detected、violation_words、violation_reason。
    model、system_prompt 为空时使用默认；system_prompt 中可用 {product_text}、{weigui} 等占位符。
    """
    if not api_key or not (title or desc):
        return (None, None, None)
    base_url = (base_url or "").strip() or "https://api.deepseek.com"
    model = (model or "").strip() or "deepseek-chat"
    prompt = (system_prompt or "").strip() or REWRITE_SYSTEM_PROMPT
    product_title = (title or "").strip()
    product_description = (desc or "").strip()
    product_text = f"【原商品标题】\n{product_title}\n\n【原商品描述】\n{product_description}"
    has_placeholder = False
    if "{weigui}" in prompt:
        prompt = prompt.replace("{weigui}", (weigui or "").strip())
        has_placeholder = True
    if "{product_title}" in prompt:
        prompt = prompt.replace("{product_title}", product_title)
        has_placeholder = True
    if "{product_description}" in prompt:
        prompt = prompt.replace("{product_description}", product_description)
        has_placeholder = True
    if "{product_desc}" in prompt:
        prompt = prompt.replace("{product_desc}", product_description)
        has_placeholder = True
    if "{product_text}" in prompt:
        prompt = prompt.replace("{product_text}", product_text)
        has_placeholder = True
    if has_placeholder:
        user_content = (
            "请根据上述【产品标题】/【产品信息】生成结果。"
            "输出 JSON 时：title 对应产品标题的改写，description 对应产品信息/描述的改写。"
        )
    else:
        user_content = f"请改写以下闲鱼商品文案。\n\n{product_text}"
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key.strip(), base_url=base_url)
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_content},
            ],
            timeout=timeout,
        )
        text = (resp.choices[0].message.content or "").strip()
        if not text:
            logger.warning("【AI改文案】API 返回内容为空")
            return (None, None, None, "")
        parsed = _parse_rewrite_output(text, title, desc)
        if parsed[0] is None and parsed[1] is None and not (isinstance(parsed[2], dict) and parsed[2].get("violation_detected")):
            logger.warning("【AI改文案】解析未命中，API 原始返回（前800字）:\n{}", text[:800])
            return (None, None, None, text)
        return parsed
    except Exception as e:
        logger.warning("【AI改文案】请求异常: {} ({})", str(e), type(e).__name__)
        return (None, None, None)


def _parse_rewrite_output(text: str, fallback_title: str, fallback_desc: str) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    """解析模型输出：优先尝试 JSON（title/description/violation_*），否则按「标题：」「描述：」两行解析。返回 (title, desc, violation_info)。"""
    if not text:
        return (None, None, None)
    violation_info = None
    # 1) 尝试 JSON：提取 ```json ... ``` 或首尾大括号之间的 JSON
    json_str = None
    code_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if code_match:
        json_str = code_match.group(1).strip()
    if not json_str and ("{" in text and "}" in text):
        start = text.find("{")
        end = text.rfind("}") + 1
        if end > start:
            json_str = text[start:end]
    if json_str:
        try:
            obj = json.loads(json_str)
            if isinstance(obj, dict):
                t = (obj.get("title") or obj.get("titleDesc") or "").strip()[:80]
                d = (obj.get("description") or obj.get("desc") or "").strip()
                # 模型有时在 JSON 中输出字面量 \n（反斜杠+n），解析后需转为真实换行，否则发布/展示时不会分段
                if d:
                    d = d.replace("\\n", "\n").replace("\\r\\n", "\r\n")
                # 解析违规信息
                if obj.get("violation_detected") or (obj.get("violation_words") and len(obj.get("violation_words", [])) > 0):
                    violation_info = {
                        "violation_detected": True,
                        "violation_words": obj.get("violation_words") or [],
                        "violation_reason": (obj.get("violation_reason") or "").strip(),
                    }
                elif obj.get("violation_detected") is False:
                    violation_info = {"violation_detected": False, "violation_words": [], "violation_reason": ""}
                if violation_info and violation_info.get("violation_detected"):
                    # 违规时不使用改写内容，返回 None 表示跳过发布
                    return (None, None, violation_info)
                if t or d:
                    return (t or fallback_title, d or fallback_desc, violation_info)
        except (json.JSONDecodeError, TypeError):
            pass
    # 2) 两行格式：标题：xxx  描述：xxx
    title_match = re.search(r"标题[：:]\s*(.+?)(?=\n\s*描述[：:]|\Z)", text, re.DOTALL)
    desc_match = re.search(r"描述[：:]\s*([\s\S]*)", text)
    new_title = (title_match.group(1).strip()[:80] if title_match else "").strip() or fallback_title
    new_desc = (desc_match.group(1).strip() if desc_match else "").strip() or fallback_desc
    return (new_title, new_desc, None)
