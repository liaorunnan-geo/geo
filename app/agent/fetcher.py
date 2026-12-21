# -*- coding: utf-8 -*-
"""网页抓取：httpx 拉取 + BeautifulSoup 正文提取；识别反爬/登录页并给出替代建议。"""
import httpx
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 反爬/登录页常见字样（仅在前 2000 字出现且文本很短时判定为被拦）
BLOCK_HINTS = ["请登录", "扫码登录", "安全验证", "滑动验证", "拖动滑块", "访问受限", "账号登录", "captcha"]


class FetchError(Exception):
    pass


def html_to_text(html: str):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
    return title, "\n".join(lines)


def fetch_url(url: str, timeout: int = 20) -> dict:
    if not url.startswith(("http://", "https://")):
        raise FetchError("链接必须以 http:// 或 https:// 开头")
    try:
        r = httpx.get(
            url,
            headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"},
            follow_redirects=True,
            timeout=timeout,
        )
    except Exception as e:
        raise FetchError(f"网络请求失败：{e}")
    if r.status_code >= 400:
        raise FetchError(f"页面返回 HTTP {r.status_code}（可能触发反爬或需要登录），建议改用「粘贴文本」导入")
    title, text = html_to_text(r.text)
    blocked = any(h in text[:2000] for h in BLOCK_HINTS) and len(text) < 4000
    if len(text) < 200 or blocked:
        raise FetchError(
            "页面内容过短或需要登录（电商详情页通常有反爬）——"
            "请在浏览器打开商品页后复制全文，用「粘贴文本」导入；或上传说明书 PDF / Excel"
        )
    return {"title": title, "text": text, "final_url": str(r.url)}
