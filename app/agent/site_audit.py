# -*- coding: utf-8 -*-
"""站点 GEO 就绪度审计（v0.7.3）：检查官网 / 官方参数页对生成式引擎的可抓取性与可引用性。

只读 HTTP GET，不执行 JS、不提交表单、不写库。检查：
- HTTPS / 200 状态 / noindex
- robots.txt 是否放行主流 AI 爬虫（GPTBot / OAI-SearchBot / PerplexityBot / Bytespider 等）
- llms.txt 与 sitemap.xml
- JSON-LD 结构化数据（Product / FAQPage / Article / Organization / HowTo / Review 等）
- title / meta description / H1 / canonical
- 正文可提取文本量、答案结构（H2/H3、列表、表格、FAQ）
"""
import ipaddress
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin

import httpx
from bs4 import BeautifulSoup

AI_BOTS = [
    "GPTBot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Google-Extended",
    "Bytespider", "CCBot", "ClaudeBot", "Baiduspider", "Applebot-Extended",
]
KEY_SCHEMA_TYPES = (
    "Product", "FAQPage", "Article", "NewsArticle", "Organization", "HowTo",
    "Review", "SoftwareApplication", "BreadcrumbList", "WebPage",
)
UA = "Mozilla/5.0 (compatible; GeoAuditBot/1.0; +https://github.com/liaorunnan-geo/geo)"


def _normalize_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        raise ValueError("请填写要审计的 URL")
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    p = urlparse(u)
    if not p.netloc or not p.hostname:
        raise ValueError("URL 格式不正确（缺少域名）")
    host = p.hostname.lower()
    if host in ("localhost", "0.0.0.0", "::1") or host.endswith(".local"):
        raise ValueError("仅支持公网可访问的 URL（不允许 localhost / 内网地址）")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved):
        raise ValueError("仅支持公网可访问的 URL（不允许 localhost / 内网地址）")
    return u


def _fetch(url: str, timeout: float = 8.0):
    """返回 (status_code, text, final_url, headers)。独立成函数便于测试注入。"""
    headers = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as c:
        r = c.get(url)
        return r.status_code, r.text, str(r.url), {k.lower(): v for k, v in r.headers.items()}


def parse_robots(text: str) -> list:
    """极简 robots 解析：返回 [{agents: [...], rules: [(allow|disallow, path)]}]。"""
    groups, cur = [], {"agents": [], "rules": []}
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "user-agent":
            if cur["rules"]:
                groups.append(cur)
                cur = {"agents": [], "rules": []}
            cur["agents"].append(v)
        elif k in ("allow", "disallow"):
            cur["rules"].append((k, v))
    if cur["agents"] or cur["rules"]:
        groups.append(cur)
    return groups


def bot_blocked(groups: list, bot: str) -> bool:
    """该 AI 爬虫是否被 robots 全站禁止（专属组优先于 * 组）。"""
    specific = [g for g in groups if any(a.strip().lower() == bot.lower() for a in g["agents"])]
    wild = [g for g in groups if any(a.strip() == "*" for a in g["agents"])]
    for g in (specific or wild):
        for k, v in g["rules"]:
            if k == "disallow" and v.strip() in ("/", "/*"):
                return True
            if k == "allow" and v.strip() in ("/", "/*"):
                return False
    return False


def _jsonld_types(soup) -> tuple:
    types, parse_errors = set(), 0

    def walk(obj):
        if isinstance(obj, dict):
            t = obj.get("@type")
            if isinstance(t, str):
                types.add(t)
            elif isinstance(t, list):
                types.update(str(x) for x in t if x)
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text() or ""
        try:
            walk(json.loads(raw))
        except Exception:
            parse_errors += 1
    return types, parse_errors


def _check(cid, name, weight, status, detail, recommendation=""):
    return {"id": cid, "name": name, "weight": weight, "status": status,
            "detail": detail, "recommendation": recommendation}


def audit_url(url: str, timeout: float = 8.0) -> dict:
    """审计一个 URL，返回 {url, final_url, score, grade, counts, checks, summary, ...}。"""
    url = _normalize_url(url)
    fetched_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    try:
        status_code, html, final_url, headers = _fetch(url, timeout)
    except Exception as e:
        return {"url": url, "final_url": "", "fetched_at": fetched_at, "score": 0, "grade": "F",
                "counts": {"pass": 0, "warn": 0, "fail": 1, "info": 0}, "checks": [],
                "summary": f"抓取失败：{e}", "error": f"抓取失败：{e}"}
    parsed = urlparse(final_url or url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else url
    soup = BeautifulSoup(html or "", "html.parser")
    soup_for_text = BeautifulSoup(html or "", "html.parser")
    for tag in soup_for_text(["script", "style", "noscript", "template"]):
        tag.decompose()
    visible_text = re.sub(r"\s+", "", soup_for_text.get_text(" ", strip=True))
    checks = []

    def fetch_aux(path):
        try:
            return _fetch(urljoin(origin + "/", path), timeout)
        except Exception:
            return 0, "", "", {}

    # 1) HTTPS
    scheme = (parsed.scheme or "").lower()
    checks.append(_check("https", "HTTPS 访问", 5, "pass" if scheme == "https" else "fail",
                         f"最终地址协议：{scheme or '未知'}", "启用 HTTPS 并在全站 301 到 https"))
    # 2) HTTP 状态
    ok200 = 200 <= int(status_code) < 300
    checks.append(_check("status", "页面可访问（HTTP 2xx）", 10, "pass" if ok200 else "fail",
                         f"HTTP {status_code}", "确保官方页面无需登录、无 404/5xx，并允许匿名抓取"))

    # 3) robots.txt 对 AI 爬虫放行
    rb_status, rb_text, _, _ = fetch_aux("robots.txt")
    if rb_status == 200 and (rb_text or "").strip():
        groups = parse_robots(rb_text)
        blocked = [b for b in AI_BOTS if bot_blocked(groups, b)]
        if blocked:
            checks.append(_check("robots_ai", "robots.txt 放行 AI 爬虫", 15, "fail",
                                 "被全站禁止的 AI 爬虫：" + "、".join(blocked),
                                 "在 robots.txt 中为这些爬虫放行（至少不要 Disallow: /）；这是 AI 能否抓取官网的前提"))
        else:
            checks.append(_check("robots_ai", "robots.txt 放行 AI 爬虫", 15, "pass",
                                 f"robots.txt 存在，{len(AI_BOTS)} 个主流 AI 爬虫均未被全站禁止"))
    else:
        checks.append(_check("robots_ai", "robots.txt 放行 AI 爬虫", 15, "warn",
                             "未发现 robots.txt（默认放行，但无法显式声明）",
                             "提供 robots.txt 并显式声明对 AI 爬虫的抓取策略"))

    # 4) llms.txt
    llms_status, llms_text, _, _ = fetch_aux("llms.txt")
    llms_ok = llms_status == 200 and bool((llms_text or "").strip()) and "<html" not in (llms_text or "").lower()
    checks.append(_check("llms_txt", "llms.txt", 10, "pass" if llms_ok else "warn",
                         "llms.txt 可访问" if llms_ok else "未发现 llms.txt",
                         "在站点根目录提供 /llms.txt，用 Markdown 概述品牌、产品参数与关键页面链接"))

    # 5) sitemap
    sm_links = []
    for link in soup.find_all("link", attrs={"rel": lambda v: v and "sitemap" in (v if isinstance(v, str) else " ".join(v)).lower()}):
        if link.get("href"):
            sm_links.append(link.get("href"))
    sm_url = urljoin(origin + "/", sm_links[0]) if sm_links else origin.rstrip("/") + "/sitemap.xml"
    sm_ok = False
    try:
        sm_st, sm_text, _, _ = _fetch(sm_url, timeout)
        sm_ok = sm_st == 200 and ("<urlset" in (sm_text or "") or "<sitemapindex" in (sm_text or ""))
    except Exception:
        sm_ok = False
    checks.append(_check("sitemap", "sitemap.xml", 10, "pass" if sm_ok else "warn",
                         "sitemap 可访问" if sm_ok else "未发现可访问的 sitemap",
                         "提供 sitemap.xml 并在 robots.txt 中声明，帮助搜索引擎与 AI 发现官方页面"))

    # 6) JSON-LD
    ld_types, ld_errors = _jsonld_types(soup)
    key_types = sorted(t for t in ld_types if t in KEY_SCHEMA_TYPES)
    if key_types:
        ld_status, ld_detail = "pass", "发现 JSON-LD 类型：" + "、".join(sorted(ld_types))
    elif ld_types:
        ld_status, ld_detail = "warn", "发现 JSON-LD 但缺少关键业务类型：" + "、".join(sorted(ld_types))
    else:
        ld_status = "fail" if ld_errors else "warn"
        ld_detail = ("JSON-LD 解析失败 " + str(ld_errors) + " 段") if ld_errors else "未发现 JSON-LD 结构化数据"
    checks.append(_check("jsonld", "JSON-LD 结构化数据", 15, ld_status, ld_detail,
                         "为官方商品页补 Product / FAQPage / Organization / BreadcrumbList 等 schema.org JSON-LD，参数用属性明确标注"))

    # 7) 标题 / 摘要 / H1 / canonical
    title_tag = soup.find("title")
    title_text = (title_tag.get_text(strip=True) if title_tag else "")
    meta_desc = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "description"})
    desc_text = (meta_desc.get("content") or "").strip() if meta_desc else ""
    h1s = soup.find_all("h1")
    canonical = soup.find("link", attrs={"rel": lambda v: v and ("canonical" in (v if isinstance(v, str) else " ".join(v)).lower())})
    missing = []
    if not title_text:
        missing.append("title")
    if not desc_text:
        missing.append("meta description")
    if not h1s:
        missing.append("H1")
    if not canonical:
        missing.append("canonical")
    if not missing:
        meta_status, meta_detail = "pass", f"title / description / H1 / canonical 齐全（H1 × {len(h1s)}）"
    elif len(missing) <= 2:
        meta_status, meta_detail = "warn", "缺少：" + "、".join(missing)
    else:
        meta_status, meta_detail = "fail", "缺少：" + "、".join(missing)
    checks.append(_check("meta", "标题 / 摘要 / H1 / canonical", 10, meta_status, meta_detail,
                         "补全 title（品牌+型号+核心问题）、meta description、唯一 H1 与 canonical"))

    # 8) noindex
    meta_robots = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "robots"})
    robots_content = ((meta_robots.get("content") or "").lower() if meta_robots else "")
    x_robots = (headers.get("x-robots-tag") or "").lower()
    noindex = "noindex" in robots_content or "noindex" in x_robots
    checks.append(_check("indexable", "允许索引（无 noindex）", 5, "fail" if noindex else "pass",
                         "检测到 noindex，页面不会进入检索" if noindex else "未检测到 noindex",
                         "移除 meta robots / X-Robots-Tag 中的 noindex 与 nofollow"))

    # 9) 可提取正文量
    n_text = len(visible_text)
    if n_text >= 500:
        c_status = "pass"
    elif n_text >= 200:
        c_status = "warn"
    else:
        c_status = "fail"
    checks.append(_check("content_volume", "正文可提取文本量", 10, c_status,
                         f"去标签正文约 {n_text} 字（不含 script/style）",
                         "把参数、FAQ、适用边界写成服务端渲染的可见 HTML 正文，不要只放在图片或 JS 里"))

    # 10) 答案结构
    h23 = soup.find_all(["h2", "h3"])
    li_n = len(soup.find_all("li"))
    table_n = len(soup.find_all("table"))
    faq_hit = bool(re.search(r"FAQ|常见问题|问答|Q&A", visible_text, re.I))
    signals = sum([len(h23) >= 2, li_n >= 3, table_n >= 1, faq_hit])
    s_status = "pass" if signals >= 2 else ("warn" if signals >= 1 else "fail")
    checks.append(_check("answer_structure", "答案结构（H2/H3·列表·表格·FAQ）", 10, s_status,
                         f"H2/H3 {len(h23)} 个 · 列表项 {li_n} 个 · 表格 {table_n} 个 · FAQ {'有' if faq_hit else '无'}",
                         "按「问题 → 直接答案 → 参数表 → 适用边界 → FAQ」组织页面，便于 AI 摘取独立段落"))

    # 信息项：作者 / 更新时间
    meta_author = soup.find("meta", attrs={"name": lambda v: v and v.lower() in ("author", "article:author")})
    has_author = bool((meta_author.get("content") or "").strip() if meta_author else "")
    has_date = bool(soup.find("time")) or bool(re.search(r"datePublished|dateModified", html or ""))
    checks.append(_check("author_date", "作者 / 更新时间信号", 0, "info",
                         f"作者/机构：{'有' if has_author else '未检测到'} · 时间信号：{'有' if has_date else '未检测到'}",
                         "补充作者/机构署名、发布与更新时间，增强 E-E-A-T 可信度"))

    counts = {"pass": 0, "warn": 0, "fail": 0, "info": 0}
    earned = total_w = 0
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
        if c["weight"] > 0 and c["status"] in ("pass", "warn", "fail"):
            total_w += c["weight"]
            earned += c["weight"] * (1.0 if c["status"] == "pass" else (0.5 if c["status"] == "warn" else 0.0))
    score = int(round(100 * earned / total_w)) if total_w else 0
    grade = "A" if score >= 85 else ("B" if score >= 70 else ("C" if score >= 50 else "D"))
    return {
        "url": url, "final_url": final_url or url, "fetched_at": fetched_at,
        "score": score, "grade": grade, "counts": counts, "checks": checks,
        "summary": f"得分 {score}/100（{grade}） · 通过 {counts['pass']} 项 · 提醒 {counts['warn']} 项 · 失败 {counts['fail']} 项",
        "error": "",
    }
