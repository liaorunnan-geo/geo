# -*- coding: utf-8 -*-
"""GEO 发布主 Agent（PublishOrchestrator）+ 发布子 Agent 服务端编排逻辑（模块六）。

发布主 Agent 只做编排：
  ① 发布前检查子Agent → 选择/执行「发布前检查」技能
  ② 发布包组装子Agent → 选择/执行「发布包组装」技能
  ③ 浏览器发布子Agent → 在技能库检索并选定平台浏览器发布技能，生成浏览器操作计划（plan）
     （真正的浏览器操作由本地 Chrome 上的「浏览器发布子Agent」通过 WorkBuddy 浏览器技能执行）
  ④ 人工确认公开发布（浏览器技能安全红线）
  ⑤ 发布结果回填子Agent → 记录状态/链接/证据（record_result）

服务端不直接触碰浏览器；发布任务通过 content_publications 表 + /api/publish/* 交给浏览器发布子Agent。
"""
import json
import re
import time
from datetime import datetime, timezone

from ..templates import PLATFORM_MAP
from . import cover_maker, snapshots, skills

KIND_LABELS = {
    "queued": "待发布", "processing": "发布中", "published": "已发布",
    "draft_saved": "已存草稿", "failed": "发布失败", "canceled": "已取消",
}

# 渠道红线（项目所有者指示 2026-12-23）：不发布到小红书。系统在此统一硬禁，避免后续误发。
DISABLED_PLATFORMS = {
    "xiaohongshu": "项目所有者规则：不发布到小红书（2026-12-23 起）",
}


def platform_disabled_reason(platform_key: str) -> str:
    return DISABLED_PLATFORMS.get(platform_key, "")

# ---------------------------------------------------------------- 7 平台浏览器发布剧本

PUBLISH_PLAYBOOKS = {
    "xiaohongshu": {
        "skill_id": "publish_browser_xiaohongshu",
        "platform_name": "小红书",
        "channel": "图文笔记（上传图文）",
        "channel_note": "在发布页选择「上传图文 / 写笔记」入口进入图文编辑页",
        "entry_url": "https://creator.xiaohongshu.com/publish/publish?source=official",
        "entry_note": "打开小红书创作服务平台发布页",
        "title_limit": 20,
        "body_limit": 1000,
        "tags_hint": "正文末尾或话题区添加 5~8 个话题标签（#标签）",
        "cover_hint": "可上传自制封面图（参考 cover_text）；无素材按界面提示处理（部分入口要求封面）",
        "verify_hint": "等待发布成功提示，并到笔记管理页确认；记录笔记链接（xiaohongshu.com/explore/...）",
        "supports_draft": True,
    },
    "zhihu": {
        "skill_id": "publish_browser_zhihu",
        "platform_name": "知乎",
        "channel": "文章（专栏）",
        "channel_note": "若进入创作中心，点「写文章」进入专栏编辑器",
        "entry_url": "https://zhuanlan.zhihu.com/write",
        "entry_note": "打开知乎写文章页",
        "title_limit": 100,
        "body_limit": None,
        "tags_hint": "发布设置中添加 3~5 个话题/标签",
        "cover_hint": "按界面提示上传题图（可选）",
        "verify_hint": "发布后记录文章链接（zhuanlan.zhihu.com/p/<id>）",
        "supports_draft": True,
    },
    "toutiao": {
        "skill_id": "publish_browser_toutiao",
        "platform_name": "今日头条",
        "channel": "图文",
        "channel_note": "头条号后台 → 发布 → 图文（若停在登录页请用户先登录）",
        "entry_url": "https://mp.toutiao.com/profile_v4/graphic/publish",
        "entry_note": "打开头条号图文发布页",
        "title_limit": 30,
        "body_limit": None,
        "tags_hint": "在「标签/话题」处添加 2~3 个标签（界面提供时）",
        "cover_hint": "封面可选单图/三图；无素材按界面选择无封面或按 cover_text 制作",
        "verify_hint": "发布后到内容管理确认状态，记录文章链接",
        "supports_draft": True,
    },
    "douyin": {
        "skill_id": "publish_browser_douyin",
        "platform_name": "抖音",
        "channel": "图文 / 视频",
        "channel_note": "抖音创作者中心 → 发布作品：图文稿选「发布图文」，视频脚本按「发布视频」适配",
        "entry_url": "https://creator.douyin.com/creator-micro/content/upload",
        "entry_note": "打开抖音创作者中心发布页",
        "title_limit": 30,
        "body_limit": 1000,
        "tags_hint": "描述中追加 #话题 3~5 个",
        "cover_hint": "上传/选择封面（按 cover_text 或首帧）",
        "verify_hint": "发布后在作品管理确认，记录作品链接",
        "supports_draft": True,
    },
    "smzdm": {
        "skill_id": "publish_browser_smzdm",
        "platform_name": "什么值得买",
        "channel": "好文 / 写文章",
        "channel_note": "什么值得买社区首页点「写文章」进入编辑器（未登录先请用户登录）",
        "entry_url": "https://post.smzdm.com/",
        "entry_note": "打开什么值得买社区首页",
        "title_limit": 30,
        "body_limit": None,
        "tags_hint": "发布设置里点击「添加话题」添加话题 / 品牌·型号标签",
        "cover_hint": "发布设置「封面设置」为必填（4:3 / 3:4 / 1:1，本地上传图片或手机上传）；无本地图片上传能力时保存草稿并在 note 注明待补封面",
        "verify_hint": "提交后通常进入平台审核：出现成功/审核中提示即可回报，note 注明「平台审核中」；若因必填封面/图片无法上传阻塞，保存草稿并回报 draft_saved（附草稿地址）",
        "supports_draft": True,
    },
    "bilibili": {
        "skill_id": "publish_browser_bilibili",
        "platform_name": "B站",
        "channel": "专栏文章",
        "channel_note": "创作中心 → 专栏/文章投稿 → 写文章（如为视频投稿界面，切换至专栏）",
        "entry_url": "https://member.bilibili.com/platform/home",
        "entry_note": "打开 B站创作中心",
        "title_limit": 40,
        "body_limit": None,
        "tags_hint": "添加 2~5 个标签",
        "cover_hint": "上传封面图（可选）",
        "verify_hint": "发布后在专栏管理查看，记录文章链接（bilibili.com/read/...）",
        "supports_draft": True,
    },
    "wechat": {
        "skill_id": "publish_browser_wechat",
        "platform_name": "微信公众号",
        "channel": "图文消息",
        "channel_note": "公众号后台 → 新建图文消息（扫码登录过期请用户扫码）",
        "entry_url": "https://mp.weixin.qq.com/",
        "entry_note": "打开微信公众号平台",
        "title_limit": 64,
        "body_limit": None,
        "tags_hint": "按界面设置合集/话题（可选）",
        "cover_hint": "必须设置封面（参考 cover_text 制作或选取）",
        "verify_hint": "建议先保存草稿；发表/群发需管理员确认，确认后记录结果；未确认按 draft_saved 回报",
        "supports_draft": True,
    },
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt) -> str:
    return dt.isoformat() if dt else ""


def playbook(platform_key: str) -> dict:
    reason = platform_disabled_reason(platform_key)
    if reason:
        raise ValueError(reason)
    pb = PUBLISH_PLAYBOOKS.get(platform_key)
    if not pb:
        raise ValueError(f"不支持的发布平台：{platform_key}")
    # 平台封面规格（必填/可选、比例、尺寸、上传提示）来自封面制作模块，统一随剧本下发
    return {**pb, "cover_spec": cover_maker.spec_for(platform_key)}


def _fit_title(title: str, limit):
    t = (title or "").strip()
    if not limit or len(t) <= limit:
        return t
    return t[: max(1, limit - 1)].rstrip() + "…"


# ---------------------------------------------------------------- ① 发布前检查技能

def run_preflight(article, platform_key: str, account: str = "") -> dict:
    pb = playbook(platform_key)
    meta = json.loads(article.meta_json or "{}")
    title = (article.title or "").strip()
    body = (article.body or "").strip()
    tags = json.loads(article.tags_json or "[]")
    checks = []

    def add(cid, item, status, detail):
        checks.append({"id": cid, "item": item, "status": status, "detail": detail})

    # 1 人工审核状态（必须绑定当前文章版本）
    latest_approve = None
    for r in sorted(list(article.reviews or []), key=lambda x: x.id or 0, reverse=True):
        if r.action == "approve":
            latest_approve = r
            break
    cur_ver = getattr(article, "version", 1) or 1
    approved_ver = getattr(article, "approved_version", None)
    if (article.status == "approved" and latest_approve
            and (approved_ver is None or int(approved_ver) == int(cur_ver))):
        add("review", "人工审核", "pass",
            f"已人工审核通过（审核员：{latest_approve.reviewer or '审核员'}，文章 v{cur_ver}）")
    else:
        add("review", "人工审核", "fail",
            f"文章状态为 {article.status}、当前 v{cur_ver}、审核通过版本 v{approved_ver}，"
            f"请先对当前版本完成人工审核")

    # 1b 结构化事实核验（不可核验事实 → 阻断发布）
    try:
        fc = json.loads(getattr(article, "fact_check_json", "") or "{}")
    except Exception:
        fc = {}
    if not fc:
        fc = meta.get("fact_check") or {}
    if fc.get("passed"):
        add("fact_verification", "结构化事实核验", "pass",
            f"事实核验通过（已绑定证据声明 {len(fc.get('verified_claims') or [])} 条，"
            f"无法核验事实 0 条）")
    else:
        errs = fc.get("errors") or []
        detail = "；".join(str(x) for x in errs[:2]) or "未通过结构化事实核验（商品型号/参数/单位/条件/证据）"
        add("fact_verification", "结构化事实核验", "fail",
            f"存在 {len(errs)} 条无法核验事实，禁止正式发布：{detail[:160]}")

    # 2 标题长度
    limit = pb.get("title_limit")
    if limit and len(title) > limit:
        add("title_len", "标题长度", "warn",
            f"原题 {len(title)} 字 > {pb['platform_name']}建议上限 {limit} 字，发布包将自动截短为「{_fit_title(title, limit)}」")
    else:
        add("title_len", "标题长度", "pass",
            f"标题 {len(title)} 字" + (f"（{pb['platform_name']}上限 {limit} 字）" if limit else ""))

    # 3 正文长度
    blimit = pb.get("body_limit")
    if blimit and len(body) > blimit:
        add("body_len", "正文长度", "warn", f"正文 {len(body)} 字 > {pb['platform_name']}上限 {blimit} 字，请精简后再发布")
    else:
        add("body_len", "正文长度", "pass",
            f"正文 {len(body)} 字" + (f"（{pb['platform_name']}上限 {blimit} 字）" if blimit else "（平台无硬性上限）"))

    # 4 编造风险提醒
    warns = meta.get("warnings") or []
    if warns:
        add("fact_warnings", "编造风险提醒", "warn",
            f"文章仍有 {len(warns)} 条编造风险提醒（{warns[0][:40]}…），请确认人工审核时已处理或已接受")
    else:
        add("fact_warnings", "编造风险提醒", "pass", "无未处理的编造风险提醒")

    # 5 合规检查
    comp = meta.get("compliance") or {}
    comp_warns = [i for i in (comp.get("issues") or []) if i.get("level") == "warn"]
    if comp_warns:
        add("compliance", "合规检查", "warn",
            "存在合规提醒：" + "；".join(f"{i.get('item')}（{i.get('detail', '')[:36]}）" for i in comp_warns[:2]))
    else:
        add("compliance", "合规检查", "pass", "未发现广告法极限词 / 平台引流敏感词")

    # 6 平台风格匹配
    if (article.platform or "") == platform_key:
        add("platform_style", "平台匹配", "pass", f"文章原平台即「{pb['platform_name']}」，风格一致")
    else:
        add("platform_style", "平台匹配", "warn",
            f"文章原为「{article.platform_label or article.platform}」风格，将发布到「{pb['platform_name']}」，建议确认标题/排版适配")

    # 7 标签
    if tags:
        add("tags", "标签/话题", "pass", f"已有 {len(tags)} 个标签：{'、'.join(str(t) for t in tags[:5])}")
    else:
        add("tags", "标签/话题", "warn", "文章无标签/话题，平台推荐流量可能受影响（可选补充）")

    # 8 账号备注 / 草稿能力
    add("draft", "草稿能力", "pass",
        ("支持先保存草稿" if pb.get("supports_draft") else "不支持草稿，仅可直接发布")
        + (f"；目标账号备注：{account}" if account else "；未指定账号备注"))

    warns_n = sum(1 for c in checks if c["status"] == "warn")
    blocking_n = sum(1 for c in checks if c["status"] == "fail")
    passed_n = len(checks) - warns_n - blocking_n
    return {
        "checks": checks, "warnings": warns_n, "blocking": blocking_n, "passed_count": passed_n, "total": len(checks),
        "passed": warns_n == 0 and blocking_n == 0,
        "summary": (f"{passed_n}/{len(checks)} 项通过"
                    + (f"，{blocking_n} 项阻断（禁止发布）" if blocking_n else "")
                    + (f"，{warns_n} 项需注意（人工确认后可继续）" if warns_n else "")
                    + ("" if (blocking_n or warns_n) else "，可直接发布")),
    }


# ---------------------------------------------------------------- ② 发布包组装技能

def build_package(article, platform_key: str) -> dict:
    pb = playbook(platform_key)
    meta = json.loads(article.meta_json or "{}")
    title = (article.title or "").strip()
    body = (article.body or "").strip()
    tags = [str(t).strip() for t in json.loads(article.tags_json or "[]") if str(t).strip()]
    cover = (meta.get("cover_text") or "").strip() or f"{title[:24]}｜{platform_key} 发布封面建议"
    spec = pb["cover_spec"]
    return {
        "platform": platform_key,
        "platform_label": pb["platform_name"],
        "skill_id": pb["skill_id"],
        "title": title,
        "title_platform": _fit_title(title, pb.get("title_limit")),
        "title_chars": len(title),
        "title_limit": pb.get("title_limit"),
        "summary": (article.summary or "").strip(),
        "body": body,
        "body_chars": len(body),
        "body_limit": pb.get("body_limit"),
        "tags": tags,
        "cover_text": cover[:120],
        "cover_spec": spec,
        # 浏览器子Agent 从该接口下载参数快照封面 PNG（同时用于封面设置 / 正文配图）
        "cover_api": f"/api/content/articles/{article.id}/cover?platform={platform_key}",
        "hashtag_prefix": "#" if platform_key in ("xiaohongshu", "douyin") else "",
    }


# ---------------------------------------------------------------- ③ 浏览器发布技能：操作计划

def generate_plan(platform_key: str, package: dict) -> list:
    pb = playbook(platform_key)
    return [
        {"order": 1, "action": "open_browser_tab", "action_label": "打开平台创作页",
         "target": pb["entry_url"], "detail": pb["entry_note"] + "（使用本机 Chrome，复用已登录会话）"},
        {"order": 2, "action": "ensure_login", "action_label": "确认登录态",
         "detail": "若出现登录页/二维码/验证码：暂停并请用户在本机 Chrome 完成登录后继续；不得代填验证码或绕过登录"},
        {"order": 3, "action": "choose_channel", "action_label": "选择发布类型",
         "target": pb["channel"], "detail": pb["channel_note"]},
        {"order": 4, "action": "fill_title", "action_label": "填写标题",
         "value": package["title_platform"],
         "detail": f"填写平台版标题（{len(package['title_platform'])} 字；原题 {package['title_chars']} 字"
                   + (f"，平台上限 {package['title_limit']} 字" if package.get("title_limit") else "") + "）"},
        {"order": 5, "action": "fill_body", "action_label": "填写正文",
         "value_ref": "package.body", "detail": "填入发布包正文原文（保留换行分段），不得改写事实参数"},
        {"order": 6, "action": "fill_tags", "action_label": "填写标签/话题",
         "value": package["tags"], "detail": pb["tags_hint"]},
        {"order": 7, "action": "upload_cover", "action_label": "上传封面图（本地文件）",
         "value": package.get("cover_api", ""),
         "detail": (f"封面规格：{'必填' if pb['cover_spec'].get('required') else '可选'} · {pb['cover_spec'].get('ratio')} "
                    f"{pb['cover_spec']['size'][0]}×{pb['cover_spec']['size'][1]} · {pb['cover_spec'].get('formats', '')}。"
                    f"{pb['cover_hint']}。获取封面：GET $BASE{package.get('cover_api', '')}（下载为本地 ASCII 路径）；"
                    "按技能「浏览器本地文件上传」用原生点击 + tools/browser_upload_helper.py 送入系统文件选择框；"
                    "平台要求正文配图时复用已上传图片「插入正文」；仍无法上传再按降级规则存草稿")},
        {"order": 8, "action": "preview_check", "action_label": "发布前预览核对",
         "detail": "核对标题/正文/标签与发布包一致；确认无平台报错、无遗漏必填项"},
        {"order": 9, "action": "submit_publish", "action_label": "提交发布（必须人工确认）",
         "confirm_required": True,
         "detail": "对外公开发布前必须向用户展示平台/账号/标题/摘要及预检剩余项并获明确确认；未确认则保存草稿（draft_saved）或停止"},
        {"order": 10, "action": "verify_result", "action_label": "验证发布结果",
         "detail": pb["verify_hint"]},
        {"order": 11, "action": "report_result", "action_label": "回填发布结果",
         "detail": "POST /api/publish/tasks/{id}/result {status, url, post_id, note, evidence, worker}"},
    ]


def _mk_step(order: int, agent_id: str, skill: dict, summary: str, dt_ms: int) -> dict:
    ag = skills.ALL_AGENT_MAP[agent_id]
    return {
        "order": order,
        "agent": {"id": ag["id"], "name": ag["name"], "role": ag["role"]},
        "skill": {
            "id": skill["id"], "name": skill["name"], "version": skill.get("version", "1.0"),
            "score": skill.get("score", 1.0), "matched": skill.get("matched", []),
            "reason": skill.get("reason", ""),
        },
        "summary": summary, "duration_ms": dt_ms, "status": "success",
    }


# ---------------------------------------------------------------- 发布主 Agent 编排：准备任务

def prepare_publication(article, platform_key: str, account: str = "") -> dict:
    """同步执行发布编排的前三步，返回构造 ContentPublication 所需字段。"""
    pb = playbook(platform_key)
    started = time.time()
    steps = []

    # ① 发布前检查子Agent
    t0 = time.time()
    sk1 = skills.select_skill(
        "publish_preflight",
        f"发布前检查 预检 审核通过 合规 风险提醒 标题 长度 正文 标签 平台 {pb['platform_name']} {platform_key} {article.title}",
    )
    preflight = run_preflight(article, platform_key, account)
    steps.append(_mk_step(1, "publish_preflight", sk1,
                          f"发布前检查：{preflight['summary']}", int((time.time() - t0) * 1000)))
    if preflight.get("blocking"):
        bad = [c for c in preflight["checks"] if c["status"] == "fail"]
        raise ValueError("发布前检查阻断：" + "；".join(f"{c['item']}：{c['detail']}" for c in bad))

    # ② 发布包组装子Agent
    t0 = time.time()
    sk2 = skills.select_skill(
        "publish_packager",
        f"发布包组装 标题 摘要 正文 标签 封面 平台 {pb['platform_name']} {platform_key}",
    )
    package = build_package(article, platform_key)
    pkg_summary = (f"发布包已生成：标题 {package['title_chars']} 字"
                   + (f"（平台版 {len(package['title_platform'])} 字）" if package["title_platform"] != package["title"] else "")
                   + f" / 正文 {package['body_chars']} 字 / 标签 {len(package['tags'])} 个 / 封面建议「{package['cover_text'][:18]}」")
    steps.append(_mk_step(2, "publish_packager", sk2, pkg_summary, int((time.time() - t0) * 1000)))

    # ③ 封面制作子Agent：按平台封面规格生成「参数快照」封面图（数据只取知识库）
    t0 = time.time()
    spec = pb["cover_spec"]
    cover_api = package["cover_api"]
    skc = skills.select_skill(
        "cover_designer",
        f"封面图制作 生成封面 参数快照 {pb['platform_name']} {platform_key} 标题 {article.title} "
        f"封面图 {pb['cover_hint']}",
    )
    cover_meta = {
        "required": bool(spec.get("required")), "ratio": spec.get("ratio"),
        "width": spec["size"][0], "height": spec["size"][1],
        "formats": spec.get("formats", ""), "note": spec.get("note", ""),
        "api": cover_api, "generated": False,
    }
    try:
        png = cover_maker.render_cover(getattr(article, "product", None), article.title, platform_key,
                                       spec["size"][0], spec["size"][1])
        cover_meta.update({"generated": True, "bytes": len(png)})
        cover_summary = (f"封面图已生成（{'必填' if spec.get('required') else '可选'} · {spec.get('ratio')} "
                         f"{spec['size'][0]}×{spec['size'][1]} · {len(png) // 1024}KB），下载：{cover_api}")
    except Exception as e:  # 字体/依赖异常不阻塞编排：记录并允许浏览器发布时人工补图
        cover_meta["error"] = str(e)[:160]
        cover_summary = f"封面图生成失败（{str(e)[:80]}），浏览器发布时人工上传或按降级规则存草稿"
    steps.append(_mk_step(3, "cover_designer", skc, cover_summary, int((time.time() - t0) * 1000)))

    # ④ 浏览器发布子Agent：检索技能库选平台技能 + 生成浏览器操作计划
    t0 = time.time()
    bquery = (f"浏览器发布 目标平台 {pb['platform_name']} {platform_key} {pb['channel']} "
              f"{pb['entry_url']} {pb['channel_note']}")
    sk3 = skills.select_skill("browser_publisher", bquery)
    # 若路由结果不是该平台专属技能（异常情况），用平台名再检索一次；仍不符则按剧院剧本技能兜底
    if sk3["id"] != pb["skill_id"]:
        sk3 = skills.select_skill("browser_publisher", f"{pb['platform_name']} {pb['skill_id']}")
    plan = generate_plan(platform_key, package)
    steps.append(_mk_step(4, "browser_publisher", sk3,
                          f"浏览器发布技能「{sk3['name']}」已选定，生成 {len(plan)} 步操作计划（发布前需人工确认）",
                          int((time.time() - t0) * 1000)))

    total_ms = int((time.time() - started) * 1000)
    meta = {
        "options": {"platform": platform_key, "account": account},
        "package": package,
        "cover": cover_meta,
        "orchestration": {
            "orchestrator": skills.PUBLISH_ORCHESTRATOR,
            "steps": steps,
            "total_ms": total_ms,
            "browser_step_pending": True,
        },
        "browser_skill": {"id": sk3["id"], "name": sk3["name"], "version": sk3.get("version", "1.0")},
        "browser_execution": {"status": "queued", "worker": "", "started_at": "", "finished_at": ""},
        "human_confirm_required": True,
        "platform_meta": {
            "entry_url": pb["entry_url"], "channel": pb["channel"],
            "supports_draft": pb.get("supports_draft", True),
        },
    }
    return {
        "preflight": preflight,
        "plan": plan,
        "meta": meta,
        "skill_id": sk3["id"],
        "skill_name": sk3["name"],
    }


# ---------------------------------------------------------------- ⑤ 结果回填子Agent

def record_result(pub, status: str, url: str = "", post_id: str = "", note: str = "",
                  worker: str = "", evidence=None) -> dict:
    if status not in ("published", "draft_saved", "failed"):
        raise ValueError("status 仅支持 published / draft_saved / failed")
    meta = json.loads(pub.meta_json or "{}")
    t0 = time.time()
    sk4 = skills.select_skill(
        "publish_reporter",
        f"发布结果回填 结果 {status} 链接 {url} 作品 {post_id} 记录 {note[:40]}",
    )
    now = _now()
    ev = []
    for item in evidence or []:
        if isinstance(item, dict):
            ev.append({"type": str(item.get("type") or "note")[:40], "value": str(item.get("value") or "")[:600]})
        else:
            s = str(item).strip()
            if s:
                ev.append({"type": "note", "value": s[:600]})

    steps = meta.get("orchestration", {}).get("steps", [])
    summary = f"回填「{KIND_LABELS.get(status, status)}」" + (f"，链接：{url[:80]}" if url else "") + (f"（{note[:40]}）" if note else "")
    steps.append(_mk_step(len(steps) + 1, "publish_reporter", sk4, summary, int((time.time() - t0) * 1000)))
    meta["orchestration"]["steps"] = steps
    meta["orchestration"]["total_ms"] = (meta["orchestration"].get("total_ms") or 0) + int((time.time() - t0) * 1000)
    meta["orchestration"]["browser_step_pending"] = False
    meta["result_report"] = {
        "status": status, "status_label": KIND_LABELS.get(status, status),
        "url": url, "post_id": post_id, "note": note, "worker": worker or pub.worker or "",
        "evidence": ev, "reported_at": _iso(now),
    }
    be = meta.get("browser_execution") if isinstance(meta.get("browser_execution"), dict) else {}
    be.update({"status": status, "worker": worker or pub.worker or "", "finished_at": _iso(now),
               "url": url, "post_id": post_id, "note": note})
    meta["browser_execution"] = be

    pub.status = status
    pub.url = (url or "").strip()[:1024]
    pub.post_id = (post_id or "").strip()[:128]
    pub.result_note = (note or "").strip()[:1000]
    if worker:
        pub.worker = worker.strip()[:120]
    pub.evidence_json = json.dumps(ev, ensure_ascii=False)
    pub.finished_at = now
    pub.meta_json = json.dumps(meta, ensure_ascii=False)
    return meta


# ---------------------------------------------------------------- 版本 / 快照绑定校验（v0.7）

def publication_binding_issues(pub, article, product) -> list:
    """发布任务绑定的文章版本 / 内容哈希 / 商品快照是否仍与当前一致；返回不一致原因列表。"""
    issues = []
    if article is None:
        return ["文章不存在"]
    if article.status != "approved":
        issues.append(f"文章当前状态为 {article.status}（非 approved）")
    cur_ver = int(getattr(article, "version", 1) or 1)
    pub_ver = int(getattr(pub, "article_version", 1) or 1)
    if pub_ver != cur_ver:
        issues.append(f"文章版本已变更：任务绑定 v{pub_ver}，当前 v{cur_ver}")
    if getattr(article, "approved_version", None) is not None and int(article.approved_version) != cur_ver:
        issues.append(f"当前版本 v{cur_ver} 尚未通过人工审核（approved_version=v{article.approved_version}）")
    pub_hash = getattr(pub, "article_hash", "") or ""
    if pub_hash:
        cur_hash = snapshots.article_content_hash(article)
        if pub_hash != cur_hash:
            issues.append("文章内容与发布任务绑定的内容哈希不一致（改稿后旧任务失效）")
    try:
        fc = json.loads(getattr(article, "fact_check_json", "") or "{}")
    except Exception:
        fc = {}
    if not fc.get("passed"):
        issues.append("文章当前版本未通过结构化事实核验")
    snap_hash = getattr(pub, "product_snapshot_hash", "") or ""
    if snap_hash and product is not None:
        cur_snap = snapshots.product_snapshot_hash(product)
        if snap_hash != cur_snap:
            issues.append("商品已核验数据快照已变化（发布任务绑定的商品数据已过期）")
    return issues
