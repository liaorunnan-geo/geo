# -*- coding: utf-8 -*-
"""GEO 发布中心：封面图制作子Agent（cover_designer）渲染模块（模块六增强 v0.6.0）。

输入：商品（Product：name/brand/model/price/params）+ 文章标题 + 目标平台
输出：PNG 字节（按平台 cover_spec 的 4:3 / 3:4 / 16:9 尺寸）
版式：顶部品牌型号带 → 售价大字 → 6 张参数卡片（严格取自商品知识库）→ 数据来源脚注
红线：封面所有数字/单位只能来自知识库参数与售价，无数据时显示「—」，绝不编造。
依赖：Pillow；中文字体优先 Windows 微软雅黑，容器内用 fonts-wqy-microhei（Dockerfile 已安装）。
"""
import io
import os
import re

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- 平台封面规格

PUBLISH_COVER_SPECS = {
    "xiaohongshu": {
        "required": False, "ratio": "3:4", "size": [1080, 1440], "formats": "jpg/png",
        "note": "可上传自制封面图（部分入口要求封面）",
        "upload_hint": "图文编辑页添加首图 / 封面；无素材按界面提示处理",
    },
    "zhihu": {
        "required": False, "ratio": "16:9", "size": [1200, 675], "formats": "jpg/png",
        "note": "题图可选",
        "upload_hint": "写文章页「添加题图」上传封面",
    },
    "toutiao": {
        "required": False, "ratio": "4:3", "size": [1200, 900], "formats": "jpg/png",
        "note": "单图封面可选（无封面允许发布）",
        "upload_hint": "发布页封面处选「单图」后上传",
    },
    "douyin": {
        "required": False, "ratio": "3:4", "size": [1080, 1440], "formats": "jpg/png",
        "note": "封面可选 / 按首帧",
        "upload_hint": "发布页「选择封面」上传",
    },
    "smzdm": {
        "required": True, "ratio": "4:3", "size": [1200, 900], "formats": "jpg/png/gif，单张 ≤8MB",
        "note": "「发布设置 → 封面设置」必填（支持 3:4 / 4:3 / 1:1）；另平台校验要求正文至少 1 张图片（可在正文插入同一张或另传）",
        "upload_hint": "发布设置 → 封面设置 → 「+ 添加封面图」→ 上传图片抽屉「本地上传」→ 选图 → 「设为封面图」→ 确认",
    },
    "bilibili": {
        "required": False, "ratio": "16:9", "size": [1280, 720], "formats": "jpg/png",
        "note": "封面可选",
        "upload_hint": "专栏编辑页封面上传",
    },
    "wechat": {
        "required": True, "ratio": "16:9", "size": [900, 500], "formats": "jpg/png",
        "note": "图文消息必须设置封面",
        "upload_hint": "图文消息「封面」处上传（建议保存草稿，群发需管理员确认）",
    },
}

DEFAULT_SPEC = {"required": False, "ratio": "4:3", "size": [1200, 900], "formats": "jpg/png",
                "note": "通用封面规格", "upload_hint": "按平台界面上传封面"}

_FONT_BOLD_CANDIDATES = [
    os.getenv("COVER_FONT_BOLD") or "",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyhbd.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_FONT_REG_CANDIDATES = [
    os.getenv("COVER_FONT") or "",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyh.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

_SKIP_KEYS = ("售价", "价格", "品牌", "型号", "名称", "上市时间")
_PRIORITY_KEYWORDS = (
    "功率", "噪声", "风量", "风速档位", "整机尺寸", "尺寸", "重量", "净重",
    "扇叶数量", "电机类型", "能效", "定时", "遥控", "摇头",
)


def spec_for(platform_key: str) -> dict:
    return PUBLISH_COVER_SPECS.get((platform_key or "").strip(), DEFAULT_SPEC)


def _font(size: float, bold: bool = True):
    for path in (_FONT_BOLD_CANDIDATES if bold else _FONT_REG_CANDIDATES):
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, int(round(size)))
            except Exception:
                continue
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _text_w(font, text: str) -> float:
    try:
        return float(font.getlength(text))
    except Exception:
        return float(len(text) * 12)


def _fit_font(text: str, max_w: float, start: int, minimum: int, bold: bool = True):
    size = start
    while size > minimum:
        f = _font(size, bold)
        if _text_w(f, text) <= max_w:
            return f, text
        size -= 2
    f = _font(minimum, bold)
    s = text
    while len(s) > 1 and _text_w(f, s + "…") > max_w:
        s = s[:-1]
    return f, (s + "…") if s != text else s


def _fmt_price(product):
    """封面售价展示（v0.7 修复）：
    - 「199-299 元」→「199-299」（绝不拼接成 199299）；
    - 「面议 / 议价 / 咨询 / 暂无报价」→ 原样展示（绝不显示为 0 元）；
    - 仅提取完整的数字 / 区间，不做跨数字拼接。
    """
    price = getattr(product, "price", None)
    if price is None or str(price).strip() == "":
        for p in (getattr(product, "params", None) or []):
            if str(getattr(p, "key", "") or "") in ("售价", "价格"):
                price = getattr(p, "value", None)
                break
    s = str(price or "").strip()
    if not s:
        return "—"
    # 非数值报价：面议 / 议价 / 咨询 / 暂无报价 等 → 原文展示
    if re.search(r"面议|议价|咨询|电议|待定|暂无|待公布|未知", s):
        return "面议" if "面议" in s else s[:8]
    # 范围：199-299 / 199~299 / 199—299 / 199至299
    mr = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|~|～|—|–|至|到)\s*(\d+(?:\.\d+)?)", s)
    if mr:
        def _n(x):
            f = float(x)
            return str(int(f)) if f.is_integer() else f"{f:.2f}".rstrip("0").rstrip(".")
        return f"{_n(mr.group(1))}-{_n(mr.group(2))}"
    # 单价：取第一段完整数字
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return s[:8]
    f = float(m.group(0))
    return str(int(f)) if f.is_integer() else f"{f:.2f}".rstrip("0").rstrip(".")


def _price_is_numeric(txt: str) -> bool:
    return bool(re.fullmatch(r"\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?", str(txt or "").strip()))


_DIRTY_NAME_MARKS = ("官方报价", "官方旗舰", "官方正品", "京东", "淘宝", "天猫", "_", ",", "，", "|", "【")


def _display_name(product) -> str:
    """封面标题带用的干净展示名：采集到的长页面标题（含站点词/下划线/逗号）回退为「品牌 型号」。"""
    name = str(getattr(product, "name", "") or "").strip()
    brand = str(getattr(product, "brand", "") or "").strip()
    model = str(getattr(product, "model", "") or "").strip()
    dirty = (not name) or len(name) > 26 or any(x in name for x in _DIRTY_NAME_MARKS)
    if dirty and (brand or model):
        alt = " ".join(x for x in (brand, model) if x).strip()
        if alt:
            return alt
    return name or "商品参数快照"


def _pick_cards(product):
    params = list(getattr(product, "params", None) or [])
    out, seen = [], set()

    def add(p):
        k = str(getattr(p, "key", "") or "").strip()
        if not k or k in seen:
            return
        unit = str(getattr(p, "unit", "") or "").strip()
        val = str(getattr(p, "value", "") or "").strip()
        if not val:
            return
        seen.add(k)
        out.append({"key": k[:12], "text": f"{val}{(' ' + unit) if unit else ''}"})

    for kw in _PRIORITY_KEYWORDS:
        if len(out) >= 6:
            break
        if any(kw in str(getattr(p, "key", "") or "") for p in params):
            for p in params:
                if kw in str(getattr(p, "key", "") or ""):
                    add(p)
                    break
    if len(out) < 6:
        for p in params:
            if len(out) >= 6:
                break
            cat = str(getattr(p, "category", "") or "")
            k = str(getattr(p, "key", "") or "")
            if cat == "基础信息" or any(s in k for s in _SKIP_KEYS):
                continue
            add(p)
    return out[:6]


def _rounded(draw, box, radius, fill, outline=None, width=1):
    try:
        draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
    except Exception:
        draw.rectangle(box, fill=fill, outline=outline, width=width)


def render_cover(product, article_title: str = "", platform_key: str = "smzdm",
                 width=None, height=None, source_label: str = "") -> bytes:
    """生成封面 PNG 字节。所有参数数字只取 product.params / product.price；无数据不编造。"""
    spec = spec_for(platform_key)
    W = int(width or spec["size"][0])
    H = int(height or spec["size"][1])
    W = max(300, min(2400, W))
    H = max(200, min(2400, H))
    sx, sy = W / 1200.0, H / 900.0
    k = min(sx, sy) if abs(sx - sy) > 0.35 else (sx + sy) / 2.0  # 字体缩放：极端比例时取小值防溢出

    img = Image.new("RGB", (W, H), "#f5f7fb")
    d = ImageDraw.Draw(img)

    # ---- 顶部品牌/型号带
    band_h = int(130 * sy)
    d.rectangle([0, 0, W, band_h], fill="#0f172a")
    name = _display_name(product)
    if "参数快照" not in name:
        name = f"{name}｜参数快照"
    title_f, title_txt = _fit_font(name, W - 120 * sx, int(44 * k), int(24 * k), bold=True)
    tb = d.textbbox((0, 0), title_txt, font=title_f) if title_f else (0, 0, 0, int(44 * k))
    ty = (band_h - (tb[3] - tb[1])) / 2 - tb[1]
    if title_f:
        d.text((int(60 * sx), int(ty)), title_txt, font=title_f, fill="#ffffff")

    # ---- 售价区
    price_txt = _fmt_price(product)
    price_numeric = _price_is_numeric(price_txt)
    y_base = band_h
    f_yen = _font(int(70 * k), bold=True)
    psize = int(150 * k) if len(price_txt) <= 4 else (int(120 * k) if len(price_txt) <= 6 else int(96 * k))
    f_price = _font(psize, bold=True)
    x_price = int(130 * sx) if price_numeric else int(70 * sx)
    if f_yen and price_numeric:
        d.text((int(70 * sx), int(y_base + 30 * sy)), "¥", font=f_yen, fill="#dc2626")
    if f_price:
        d.text((x_price, int(y_base + 12 * sy)), price_txt, font=f_price, fill="#dc2626")
    px = x_price + int(_text_w(f_price, price_txt)) + int(26 * sx) if f_price else int(200 * sx)
    f_sub = _font(int(28 * k), bold=False)
    if f_sub:
        d.text((px, int(y_base + 96 * sy)), "官方售价", font=f_sub, fill="#475569")
        note = "参数来自官方公开资料 · 仅供参考"
        d.text((px, int(y_base + 136 * sy)), note, font=_font(int(22 * k), bold=False), fill="#94a3b8")

    # ---- 参数卡片 3×2
    cards = _pick_cards(product)
    x0, y0 = int(60 * sx), int(y_base + 240 * sy)
    cw, ch, gap = int(340 * sx), int(170 * sy), int(30 * sx)
    if cards:
        gap_y = int(30 * sy)
        max_bottom = H - int(100 * sy)
        if y0 + 2 * ch + gap_y > max_bottom:  # 小尺寸兜底：等比压缩卡片高度
            ch = max(60, int((max_bottom - y0 - gap_y) / 2))
        f_key = _font(int(26 * k), bold=False)
        f_val_max = int(48 * k)
        for i, c in enumerate(cards):
            r, col = divmod(i, 3)
            x = x0 + col * (cw + gap)
            y = y0 + r * (ch + gap_y)
            _rounded(d, [x, y, x + cw, y + ch], radius=int(20 * min(sx, sy)),
                     fill="#ffffff", outline="#e2e8f0", width=2)
            if f_key:
                d.text((x + int(26 * sx), y + int(24 * sy)), c["key"], font=f_key, fill="#64748b")
            f_val, val_txt = _fit_font(c["text"], cw - int(52 * sx), f_val_max, int(24 * k), bold=True)
            if f_val:
                d.text((x + int(26 * sx), y + int(72 * sy)), val_txt, font=f_val, fill="#1e293b")

    # ---- 底部来源脚注
    fh = int(80 * sy)
    fy = H - fh
    d.rectangle([0, fy, W, H], fill="#e2e8f0")
    brand = str(getattr(product, "brand", "") or "").strip()
    src = source_label or (f"{brand}官方公开资料" if brand else "官方公开资料")
    foot = f"参数来源：{src}（仅供参考，选购以官方详情页为准）"
    f_foot, foot_txt = _fit_font(foot, W * 0.78, int(24 * k), int(14 * k), bold=False)
    if f_foot:
        d.text((int(60 * sx), fy + int((fh - 26 * k) / 2)), foot_txt, font=f_foot, fill="#475569")
    f_brand = _font(int(22 * k), bold=False)
    if f_brand:
        right = "GEO 内容配图"
        d.text((W - int(56 * sx) - int(_text_w(f_brand, right)), fy + int((fh - 24 * k) / 2)),
               right, font=f_brand, fill="#64748b")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
