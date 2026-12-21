# -*- coding: utf-8 -*-
"""GEO 项目对外服务。

当前为项目门户/健康检查服务，后续 GEO 监测能力（关键词提及率 API、
AI 答案采样结果看板等）在此基础上扩展。
"""
import os
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

APP_VERSION = os.getenv("APP_VERSION", "0.1.0")
START_TIME = datetime.now(timezone.utc)

app = FastAPI(title="GEO 项目服务", version=APP_VERSION)

HOME_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GEO 项目服务</title>
<style>
  body {{ font-family: "PingFang SC", "Microsoft YaHei", sans-serif; background: #f6f8fa;
         color: #24292f; margin: 0; display: flex; justify-content: center; padding: 48px 16px; }}
  .card {{ background: #fff; border: 1px solid #d0d7de; border-radius: 12px;
          max-width: 640px; width: 100%; padding: 32px; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  .sub {{ color: #57606a; font-size: 14px; margin-bottom: 24px; }}
  .row {{ display: flex; justify-content: space-between; padding: 10px 0;
         border-bottom: 1px solid #eaecef; font-size: 14px; }}
  .row:last-child {{ border-bottom: none; }}
  .ok {{ color: #1a7f37; font-weight: 600; }}
  .label {{ color: #57606a; }}
  a {{ color: #0969da; text-decoration: none; }}
</style>
</head>
<body>
  <div class="card">
    <h1>GEO 项目服务</h1>
    <div class="sub">生成式引擎优化（Generative Engine Optimization）实践项目 · 对外服务入口</div>
    <div class="row"><span class="label">服务状态</span><span class="ok">运行中</span></div>
    <div class="row"><span class="label">版本</span><span>{version}</span></div>
    <div class="row"><span class="label">启动时间 (UTC)</span><span>{started}</span></div>
    <div class="row"><span class="label">健康检查</span><span><a href="/health">/health</a></span></div>
    <div class="row"><span class="label">项目档案库</span><span><a href="https://github.com/liaorunnan/geo">github.com/liaorunnan/geo</a></span></div>
  </div>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return HOME_HTML.format(
        version=APP_VERSION,
        started=START_TIME.strftime("%Y-%m-%d %H:%M:%S"),
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "geo-web", "version": APP_VERSION}


@app.get("/api/info")
def info() -> dict:
    return {
        "project": "GEO（生成式引擎优化）实践项目",
        "repo": "https://github.com/liaorunnan/geo",
        "version": APP_VERSION,
        "started_at_utc": START_TIME.isoformat(),
        "endpoints": ["/", "/health", "/api/info"],
    }
