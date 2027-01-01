# -*- coding: utf-8 -*-
"""信源库纯逻辑（v0.8）：域名/信源分类、AI 引用候选、官方页修复包。"""
import json
import re
from datetime import datetime
from urllib.parse import urlparse

from . import factlib

SOURCE_TYPES = ["owned", "third_party", "ugc"]
SOURCE_KINDS = ["official_site", "official_store", "spec_page", "review", "media",
                "encyclopedia", "qa", "ecommerce", "ugc_platform", "other"]
SOURCE_STATUSES = ["planned", "contacted", "published", "indexed", "cited"]
TYPE_LABELS = {"owned": "自有/官方", "third_party": "第三方", "ugc": "UGC/平台"}
KIND_LABELS = {
    "official_site": "官网", "official_store": "官方旗舰店", "spec_page": "参数页/说明书",
    "review": "评测/测评", "media": "媒体/新闻", "encyclopedia": "百科", "qa": "问答/社区",
    "ecommerce": "电商", "ugc_platform": "UGC 平台", "other": "其他",
}
STATUS_LABELS = {"planned": "计划中", "contacted": "已联系", "published": "已发布",
                 "indexed": "已收录", "cited": "被 AI 引用"}

_KIND_RULES = [
    ("encyclopedia", ("baike.baidu.com", "baike.sogou.com", "wikipedia.org", "baike.com", "baike.so.com")),
    ("qa", ("zhihu.com", "zhidao.baidu.com", "wenda.so.com", "tieba.baidu.com", "baidu.com/question", "quora.com")),
    ("ecommerce", ("jd.com", "taobao.com", "tmall.com", "pinduoduo.com", "suning.com", "vip.com", "amazon.")),
    ("ugc_platform", ("xiaohongshu.com", "xhslink.com", "douyin.com", "bilibili.com", "toutiao.com",
                      "smzdm.com", "weibo.com", "mp.weixin.qq.com", "weixin.qq.com", "kuaishou.com", "douban.com")),
    ("media", ("gov.cn", "xinhuanet", "people.com.cn", "chinanews", "thepaper", "36kr", "sina.com",
               "sohu.com", "163.com", "qq.com", "ifeng.com", "caijing", "yicai", "jiemian", "huxiu",
               "tmtpost", "cctv", "cnr.cn", "chinadaily", "ce.cn", "stdaily")),
]
_PLATFORM_HINTS = [
    ("zhihu", ("zhihu.com", "知乎")), ("smzdm", ("smzdm.com", "什么值得买")),
    ("toutiao", ("toutiao.com", "今日头条")), ("xiaohongshu", ("xiaohongshu.com", "xhslink.com", "小红书")),
    ("douyin", ("douyin.com", "抖音")), ("bilibili", ("bilibili.com", "b23.tv", "B站")),
    ("wechat", ("mp.weixin.qq.com", "weixin.qq.com", "公众号", "微信公众号")),
    ("douban", ("douban.com", "豆瓣")), ("weibo", ("weibo.com", "微博")),
    ("baijiahao", ("baijiahao.baidu.com", "百家号")), ("xueqiu", ("xueqiu.com", "雪球")),
    ("linkedin", ("linkedin.com", "领英")), ("zsxq", ("zsxq.com", "知识星球")),
]


def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def derive_domain(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        return (urlparse(u).netloc or "").lower()
    except Exception:
        return ""


def classify_domain(domain: str = "", url: str = "", site: str = "", title: str = ""):
    """返回 (source_type, source_kind, platform)。"""
    text = f"{domain} {url} {site} {title}".lower()
    kind = "other"
    for k, hints in _KIND_RULES:
        if any(h.lower() in text for h in hints):
            kind = k
            break
    source_type = "ugc" if kind in ("ugc_platform", "qa") else "third_party"
    platform = ""
    for key, hints in _PLATFORM_HINTS:
        if any(h.lower() in text for h in hints):
            platform = key
            break
    return source_type, kind, platform


def collect_citation_candidates(runs: list) -> list:
    """从 AI 分析记录的 citations 汇总候选信源（按域名聚合，按被引次数降序）。"""
    found = {}
    for r in runs or []:
        cits = _j(getattr(r, "citations_json", "[]"), [])
        for c in cits or []:
            if not isinstance(c, dict):
                continue
            url = str(c.get("url") or "").strip()
            site = str(c.get("site") or "").strip()
            title = str(c.get("title") or "").strip()
            dom = derive_domain(url) or site.lower().strip()
            if not dom:
                continue
            key = dom.lower()
            item = found.setdefault(key, {"domain": key, "url": url, "site": site or key,
                                       "titles": [], "count": 0, "run_ids": []})
            item["count"] += 1
            if url and not item["url"]:
                item["url"] = url
            if title and title not in item["titles"] and len(item["titles"]) < 3:
                item["titles"].append(title)
            rid = getattr(r, "id", None)
            if rid is not None and rid not in item["run_ids"]:
                item["run_ids"].append(rid)
    return sorted(found.values(), key=lambda x: -x["count"])


def _fact_line(f: dict) -> str:
    val = f"{f.get('value', '')}{(' ' + f['unit']) if f.get('unit') else ''}".strip()
    cond = f"（测试条件：{f['test_conditions']}）" if f.get("test_conditions") else ""
    src = f"（来源：{f['source']}）" if f.get("source") else ""
    return f"{f.get('key', '')}：{val}{cond}{src}"


def build_official_fixpack(product, questions=None, official_url: str = "") -> dict:
    """基于已核验事实生成官方页修复包：robots/llms.txt/JSON-LD/页面大纲/FAQ/检查清单。
    只使用 verified 且非冲突参数；不编造；不自动发布/部署。"""
    facts = factlib.build_verified_facts(product)
    nonbasic = [f for f in facts if f.get("category") != "基础信息"]
    official_url = (official_url or "").strip()
    if not official_url:
        for e in getattr(product, "evidence", None) or []:
            if (getattr(e, "url", "") or "").startswith(("http://", "https://")):
                official_url = e.url.strip()
                break
    if not official_url:
        for p_ in getattr(product, "params", None) or []:
            u = (getattr(p_, "source_url", "") or "").strip()
            if u.startswith(("http://", "https://")):
                official_url = u
                break
    origin = ""
    if official_url:
        try:
            pu = urlparse(official_url)
            origin = f"{pu.scheme}://{pu.netloc}" if pu.scheme and pu.netloc else ""
        except Exception:
            origin = ""
    placeholder = not bool(origin)
    origin = origin or "https://your-domain.example"
    page_url = official_url or (origin + "/product")
    name = product.name or "未命名商品"
    brand = product.brand or name
    model = product.model or ""
    category = product.category or ""
    price_txt = str(product.price or "").strip()
    m_price = re.fullmatch(r"\d+(?:\.\d+)?", price_txt)
    price = m_price.group(0) if m_price else ""
    today = datetime.now().strftime("%Y-%m-%d")

    # ---- FAQ（只基于已核验事实）----
    faq = []
    if price:
        faq.append({"q": f"{name}多少钱？", "a": f"{name}售价 {price} 元。"})
    seen_keys = set()
    for f in nonbasic:
        k = str(f.get("key") or "")
        if not k or k in seen_keys:
            continue
        seen_keys.add(k)
        val = f"{f.get('value', '')}{(' ' + f['unit']) if f.get('unit') else ''}".strip()
        ans = f"{name}的{k}为 {val}"
        if f.get("test_conditions"):
            ans += f"（测试条件：{f['test_conditions']}）"
        if f.get("source"):
            ans += f"；来源：{f['source']}"
        ans += "。"
        faq.append({"q": f"{name}的{k}是多少？", "a": ans})
        if len(faq) >= 6:
            break

    # ---- JSON-LD ----
    props = []
    for f in facts:
        if f.get("category") == "基础信息":
            continue
        prop = {"@type": "PropertyValue", "name": f.get("key") or "",
                "value": f"{f.get('value', '')}{(' ' + f['unit']) if f.get('unit') else ''}".strip()}
        if f.get("unit"):
            prop["unitText"] = f["unit"]
        if f.get("test_conditions"):
            prop["description"] = f"测试条件：{f['test_conditions']}"
        props.append(prop)
    product_ld = {
        "@type": "Product", "name": name, "brand": {"@type": "Brand", "name": brand},
        "url": page_url, "description": f"{brand} {model} {category} 官方参数与选购信息".replace("  ", " ").strip(),
    }
    if model:
        product_ld["model"] = model
        product_ld["sku"] = model
    if props:
        product_ld["additionalProperty"] = props
    if price:
        product_ld["offers"] = {"@type": "Offer", "price": price, "priceCurrency": "CNY", "url": page_url}
    org_ld = {"@type": "Organization", "name": brand, "url": origin}
    graph = [org_ld, product_ld]
    if faq:
        graph.append({"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": x["q"],
             "acceptedAnswer": {"@type": "Answer", "text": x["a"]}} for x in faq]})
    jsonld = {"@context": "https://schema.org", "@graph": graph}
    jsonld_text = json.dumps(jsonld, ensure_ascii=False, indent=2)

    # ---- robots.txt / llms.txt ----
    robots_txt = (
        "# 允许搜索引擎与 AI 爬虫抓取官方商品页（如需单独声明，可追加 User-agent: GPTBot / OAI-SearchBot / "
        "PerplexityBot / Bytespider / Baiduspider 等）\n"
        "User-agent: *\nAllow: /\n\n"
        f"Sitemap: {origin}/sitemap.xml\n"
    )
    fact_lines = "\n".join(f"- {_fact_line(f)}" for f in (nonbasic or facts)[:20]) or "- （暂无已核验参数，请先在商品知识库核验）"
    faq_lines = "\n".join(f"- Q：{x['q']}\n  A：{x['a']}" for x in faq) or "- （暂无已核验事实可生成 FAQ）"
    llms_txt = (
        f"# {name}\n\n> {brand} {model} {category} 官方参数与选购信息（请放在站点根目录 /llms.txt）\n\n"
        f"- 官方商品页：{page_url}\n- Sitemap：{origin}/sitemap.xml\n"
        "\n## 已核验参数\n" + fact_lines + "\n\n## 常见问题\n" + faq_lines + f"\n\n## 更新\n- 最后更新：{today}\n"
    )

    # ---- 页面大纲/文案（人工确认后发布）----
    title = f"{brand}{model} 怎么样？{category}官方参数与选购要点".strip()
    conclusion = f"结论：{name} 的已核验信息如下，参数与测试条件以官方资料为准。"
    rows = "\n".join(
        f"| {f.get('key', '')} | {f.get('value', '')}{(' ' + f['unit']) if f.get('unit') else ''} | "
        f"{f.get('test_conditions') or '—'} | {f.get('source') or '—'} |" for f in (nonbasic or facts)[:20])
    faq_md = "\n".join(f"### {x['q']}\n{x['a']}" for x in faq) or "（暂无）"
    page_md = (
        f"# {title}\n\n> {conclusion}\n\n"
        "## 核心参数\n\n| 参数 | 数值 | 测试条件 | 来源 |\n|---|---|---|---|\n" + (rows or "| — | — | — | — |") +
        "\n\n## 常见问题 FAQ\n\n" + faq_md +
        "\n\n## 适用边界\n- 知识库未提供的参数/资质，发布前向客服确认，不要编造。\n"
        f"\n## 来源与更新\n- 官方来源：{page_url}\n- 最后更新：{today}\n"
    )
    checklist = [
        "在官方域名部署本页，使用唯一 canonical URL（并加入 sitemap.xml）",
        "robots.txt 放行搜索引擎与 AI 爬虫（参考 robots_txt；至少不要 Disallow: /）",
        "部署 /llms.txt 与 sitemap.xml，并向百度/Bing 等提交 sitemap",
        "把 jsonld 放入页面 <script type=\"application/ld+json\">",
        "页面正文服务端可读（非纯 JS/图片），首段直接给结论，参数表带单位/条件/来源",
        "补作者/机构署名、发布日期与最后更新时间（E-E-A-T）",
        "发布后用「站点 GEO 就绪度审计」复跑，目标 ≥85 分",
    ]
    return {
        "product_id": product.id, "name": name, "url": page_url, "origin": origin,
        "placeholder_domain": placeholder, "facts_count": len(facts), "nonbasic_facts_count": len(nonbasic),
        "robots_txt": robots_txt, "llms_txt": llms_txt,
        "jsonld": jsonld, "jsonld_text": jsonld_text,
        "page_md": page_md, "faq": faq, "checklist": checklist,
        "note": "修复包只基于已核验事实；请人工确认后部署，不自动发布/改写官网。占位域名请替换为官方域名。" if placeholder else "修复包只基于已核验事实；请人工确认后部署。",
    }
