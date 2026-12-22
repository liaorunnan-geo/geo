# -*- coding: utf-8 -*-
"""导入首轮 AI 推荐基线（2026-12-22，问题 Q1）到 GEO 系统。

用法：
    python tools/import_ai_baseline_q1.py [--base http://119.29.166.205:16688] [--product-id 2]

数据来源：
- 回答原文：records/evidence/20261222-ai-baseline-q1/{deepseek,doubao,kimi}_q1.md
- 引用清单：录于本脚本（浏览器实测采集，站点|标题|链接|备注）
- 解析：由 /api/ai-analysis/runs 后端调 LLM（qwen-plus）完成
"""
import argparse
import os
import sys
import time

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVIDENCE = os.path.join(ROOT, "records", "evidence", "20261222-ai-baseline-q1")

QUESTION = "预算 200 元，想买一个放在卧室的电风扇，要求晚上睡觉安静、比较省电，有哪些具体型号推荐？"

CITES = {
    "DeepSeek": """义乌网|钻石牌直流变频落地扇台立式大风摇头轻音一级节能电风扇家用卧室|https://yiwugo.com/product/detail/984914358.html|¥100.82-¥195.83，无刷直流电机(BLDC)，噪音40db以下，多档调节
什么值得买|直流变频落地扇小米1X升级版评测|https://post.smzdm.com/talk/p/anv74lv2|143.78元入手，15W低功耗，噪音很低
中关村在线|艾美特直流变频电风扇169元|https://jd.zol.com.cn/1249/12490019.html|低至35分贝，一级能效，京东活动198.82补贴后169元
淘宝|3款静音小风扇实测（分贝仪）|https://world.taobao.com/lang/zh-tw/shopping-guide/1981125511547453440.htm|风扇型号/最低档噪音/最高档噪音/1米距离体感降温 实测数据
中关村在线|美的七叶轻音柔风电风扇|https://jd.zol.com.cn/1211/12113896.html|京东活动售价149.5元实付139，七叶静音电机，广角摇头，大风量
什么值得买|三款静音风扇评测与选购指南|https://post.smzdm.com/p/awwe62qp/|格力FD-3515h7 一档风速噪音仅28分贝（实测），支持定时关闭，直流电机优于交流电机
中关村在线|格力16寸静音落地扇114元|https://jd.zol.com.cn/1183/11837184.html|活动价207.9叠加券后实付114.01
今日头条|买风扇频频踩坑？五款市面热销机型实测拆解|https://m.toutiao.com/article/7666846122190848535/|噪音、送风距离、耗电、耐用性、日常打理 五大维度实测
义乌网|骆驼电风扇家用落地扇轻音风扇|https://yiwugo.com/product/detail/984914275.html|¥67.69-137.75，无刷电机，噪音40-50db
什么值得买|百元风扇卷出25分贝静音？米家1X升级版值不值得为智能妥协|https://post.smzdm.com/p/al3nv5v8/|25分贝静音，15W，交流风扇低档空转耗电22W效率不足20%
义乌网|充电吊扇学生宿舍床上静音风扇|https://yiwugo.com/product/detail/984841852.html|¥99.88-143.63，续航12h以上，6000mah以上""",
    "豆包": """抖音|2026年夏季200元内价位桌面风扇选购指南（从夯到拉梯度打分）|https://www.iesdouyin.com/share/video/7666265699496561961|
抖音|扬子电风扇落地扇家用大风2026新款立式宿舍定时摇头静音节能省电|https://www.iesdouyin.com/share/video/7643963258717637938|
抖音|2026新款无叶空气循环扇 到手139元 智能语音带驱蚊器|https://www.iesdouyin.com/share/video/7672933171537100133|
抖音|超大风力的充电静音风扇 199档风速|https://www.iesdouyin.com/share/video/7636086849287587313|
抖音|奔驰2026新款空气循环扇 1至12小时定时 6档风速|https://www.iesdouyin.com/share/video/7663436681055544059|
抖音|2026新款质感堪比空调的智能空气循环扇 超静音360度循环送风|https://www.iesdouyin.com/share/video/7642494665543283642|
抖音|小米直流变频电风扇真的好用|https://www.iesdouyin.com/share/video/7651098595097965041|
抖音|永速落地扇 直流变频风扇 无刷电机|https://www.iesdouyin.com/share/video/7517202405667638547|
抖音|美的幸运草安睡风扇Lite SDH30RX 京东价234.60 到手159|https://www.iesdouyin.com/share/video/7640785880780801012|
苏宁易购|0-200元5档以上俯仰调节电风扇 报价/品牌/口碑/测评|https://list.suning.com/0-20368-0-0-0-0-0-0-0-0-0_200-993411-6674909.html|
抖音|美的幸运草安睡风扇遥控节能变频轻音 国家补贴|https://www.iesdouyin.com/share/video/7536767030553316627|
抖音|永速直流变频落地扇 105元 性价比超高|https://www.iesdouyin.com/share/video/7375187508038061346|
小米官网|Xiaomi Rechargeable Mini Fan 规格与功能|https://www.mi.com/global/product/xiaomi-rechargeable-mini-fan/|
美的官网|Midea 7 Inch Dual Oscillation Circulation Fan MFG180R0APB|https://www.midea.com/id-en/small-appliances/air-treatment/electric-fan/midea-7-inch-dual-osciliation-circulation-fan-mfg180r0apb.mfg180r0apb|
苏宁易购|奥克斯GS-ZM001和美的GAJ24HB风扇对比|https://www.suning.com/prdCom/0000000000-10924256297_0000000000-12451078083_0-0_0-0.html|""",
    "Kimi": """什么值得买|多款200元内静音电风扇对比（艾美特RD139/格力花精灵Se/钻石DFS-ZFR07/米家1X升级版）|https://post.smzdm.com/p/ak820344/|各型号档位/扇叶/送风距离/功率参数，艾美特10档10米送风带遥控器，格力花瓣扇叶5档8米，钻石12档26W""",
}

FILES = {"DeepSeek": "deepseek_q1.md", "豆包": "doubao_q1.md", "Kimi": "kimi_q1.md"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://119.29.166.205:16688")
    ap.add_argument("--product-id", type=int, default=2)
    args = ap.parse_args()
    c = httpx.Client(base_url=args.base, timeout=200)
    for eng, fname in FILES.items():
        ans = open(os.path.join(EVIDENCE, fname), encoding="utf-8-sig").read().strip()
        t0 = time.time()
        r = c.post("/api/ai-analysis/runs", json={
            "engine": eng, "question": QUESTION, "answer": ans,
            "citations": CITES[eng], "product_id": args.product_id,
        })
        print(f"{eng}: HTTP {r.status_code} ({time.time()-t0:.0f}s) id={r.json().get('id')}")
        if r.status_code != 201:
            print(r.text[:300])
            sys.exit(1)
    print(c.get("/api/ai-analysis/summary").json())


if __name__ == "__main__":
    main()
