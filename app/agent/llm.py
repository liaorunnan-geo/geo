# -*- coding: utf-8 -*-
"""大模型抽取（OpenAI 兼容接口）。未配置 LLM_API_KEY 时自动回退规则提取器。

配置（服务器 .env / 环境变量）：
  LLM_API_KEY   必填，为空则禁用 LLM 路径
  LLM_BASE_URL  可选，默认 https://api.deepseek.com/v1
  LLM_MODEL     可选，默认 deepseek-chat（图片识别需换成多模态模型）
"""
import base64
import json
import os
import re

import httpx

PROMPT = """你是商品信息抽取助手，只依据用户提供的原文提取信息，严禁编造、推测或补全原文中没有的数据。

请输出严格 JSON（不要 markdown 代码块、不要任何解释），结构如下：
{
  "product": {"name": "商品名称", "brand": "品牌", "model": "型号", "price": "售价", "release_date": "上市时间"},
  "params": [
    {
      "category": "基础信息|技术参数|产品功能|核心卖点|适用场景|证明材料",
      "key": "参数名",
      "value": "参数值（纯事实短语）",
      "unit": "单位（没有就空字符串）",
      "raw_unit": "原文中的原始单位写法（如 分贝 / 瓦 / dB），没有就空字符串",
      "source": "数据来源（如 官网参数页 / 说明书原文）",
      "evidence_quote": "原文证据摘录（必须是原文原句片段，不允许改写或推测）",
      "test_conditions": "原文标注的测试条件；原文没有就填 null（同参数多测试条件请输出多条）"
    }
  ]
}

抽取规则：
1. 六类信息模板（以电风扇为例）：
   - 基础信息：品牌、型号、名称、售价、上市时间
   - 技术参数：功率(W)、尺寸(mm)、重量(kg)、风量(m³/min)、噪声(dB)、扇叶数量(片)、电机类型
   - 产品功能：摇头、定时、遥控、风速档位、智能控制
   - 核心卖点：静音、节能、大风量、易拆洗、便携
   - 适用场景：卧室、客厅、宿舍、办公室
   - 证明材料：产品说明书、检测报告、实测数据、真实用户评价、商品链接
2. 原文没有明确写出的参数，一律不要输出。
3. source / evidence_quote 必须是原文中的依据（摘录原文），不允许写“推断”“推测”。
4. test_conditions 只在原文明确写出测试条件时填写（例如“距风扇1米处测量”“低档”“高档”），否则填 null，禁止自行假设；同一参数有多个测试条件时（低档噪声26dB、高档噪声55dB）必须输出多条，不能只留一条。
4.1 区分商品售价 / 电费 / 优惠金额（电费、优惠、原价不得填进售价）；区分风速总档位与测试档位（“1档噪声26.6dB，共12档”总档位=12档）；否定语义必须如实输出（“不支持遥控”→ 遥控=不支持）。
5. product 各字段无法从原文确定时填空字符串。"""


def llm_configured() -> bool:
    return bool(os.getenv("LLM_API_KEY", "").strip())


def _post_chat(messages, max_tokens: int = 2500, temperature: float = 0.1) -> str:
    base = (os.getenv("LLM_BASE_URL") or "https://api.deepseek.com/v1").rstrip("/")
    key = os.getenv("LLM_API_KEY", "").strip()
    model = (os.getenv("LLM_MODEL") or "deepseek-chat").strip()
    r = httpx.post(
        f"{base}/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
        timeout=180,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _parse_json(content: str) -> dict:
    content = (content or "").strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        content = content[start:end + 1]
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("LLM 返回不是 JSON 对象")
    params = []
    for p in data.get("params") or []:
        if isinstance(p, dict) and p.get("key"):
            params.append({
                "category": str(p.get("category") or "技术参数"),
                "key": str(p.get("key")),
                "value": "" if p.get("value") is None else str(p.get("value")),
                "unit": str(p.get("unit") or ""),
                "raw_unit": str(p.get("raw_unit") or ""),
                "source": str(p.get("source") or ""),
                "source_url": str(p.get("source_url") or ""),
                "evidence_quote": str(p.get("evidence_quote") or ""),
                "test_conditions": "" if p.get("test_conditions") in (None, "null") else str(p.get("test_conditions")),
                "extract_method": "llm",
            })
    product = data.get("product") if isinstance(data.get("product"), dict) else {}
    return {"product": product, "params": params}


def llm_extract(text: str) -> dict:
    content = _post_chat([
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": "【商品原文开始】\n" + text[:20000] + "\n【商品原文结束】"},
    ])
    return _parse_json(content)


def llm_vision_extract(image_path: str) -> dict:
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    ext = os.path.splitext(image_path)[1].lower().lstrip(".") or "png"
    if ext == "jpg":
        ext = "jpeg"
    content = _post_chat([
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": [
            {"type": "text", "text": "请识别图片中的商品信息并按规则抽取。"},
            {"type": "image_url", "image_url": {"url": f"data:image/{ext};base64,{b64}"}},
        ]},
    ])
    return _parse_json(content)
