# -*- coding: utf-8 -*-
"""把 CI/CD 部署所需的 Secrets 写入 GitHub 仓库 liaorunnan-geo/geo（原 liaorunnan/geo，2026-12-23 转入组织）。

- Token 来自本机 git credential（GitHub 凭据管理器），不打印、不落盘。
- 私钥读取统一机密仓库 geo/deploy_key（默认 <业务仓库上一级>/medical-secrets/geo/，可用 GEO_SECRETS_DIR 覆盖），只传输，不打印。
- 仅输出每个 secret 的 HTTP 状态码。
"""
import base64
import json
import os
import subprocess
import sys
import urllib.request

from nacl import encoding, public

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "liaorunnan-geo/geo"
API = f"https://api.github.com/repos/{REPO}"


def secrets_dir() -> str:
    """统一机密仓库中的本项目子目录（业务仓库禁止存放凭据）。"""
    env = (os.getenv("GEO_SECRETS_DIR") or "").strip()
    if env:
        return env
    return os.path.join(os.path.dirname(ROOT), "medical-secrets", "geo")


def get_github_token():
    p = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    for line in p.stdout.splitlines():
        if line.startswith("password="):
            return line[len("password="):]
    raise RuntimeError("git credential 中没有 github.com 凭据")


def api(req):
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main():
    token = get_github_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    req = urllib.request.Request(f"{API}/actions/secrets/public-key", headers=headers)
    status, body = api(req)
    if status != 200:
        print(f"获取公钥失败: HTTP {status} {body[:200]}")
        sys.exit(1)
    pk = json.loads(body)
    sealed = public.SealedBox(public.PublicKey(pk["key"].encode(), encoding.Base64Encoder))

    with open(os.path.join(secrets_dir(), "deploy_key"), "r", encoding="utf-8") as f:
        ssh_key = f.read()

    secrets = {
        "GEO_SERVER_HOST": "119.29.166.205",
        "GEO_SERVER_USER": "ubuntu",
        "GEO_SERVER_SSH_KEY": ssh_key,
    }
    for name, value in secrets.items():
        encrypted = sealed.encrypt(value.encode())
        payload = json.dumps({
            "encrypted_value": base64.b64encode(encrypted).decode(),
            "key_id": pk["key_id"],
        }).encode()
        req = urllib.request.Request(
            f"{API}/actions/secrets/{name}",
            data=payload,
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        status, body = api(req)
        print(f"{name}: HTTP {status} ({'OK' if status in (201, 204) else body[:200]})")


if __name__ == "__main__":
    main()
