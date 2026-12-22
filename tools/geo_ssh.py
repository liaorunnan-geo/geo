# -*- coding: utf-8 -*-
"""GEO 项目服务器 SSH/SFTP 助手。

用法：
    python tools/geo_ssh.py "要在服务器执行的命令"
    python tools/geo_ssh.py --upload 本地路径 远程路径
    python tools/geo_ssh.py --download 远程路径 本地路径

凭据读取自统一机密仓库（业务仓库禁止存放凭据，见 AGENTS.md 规则5）：
    默认目录：<业务仓库上一级>/medical-secrets/geo/（可用环境变量 GEO_SECRETS_DIR 覆盖）
    1. deploy_key   （SSH 私钥，存在则优先用密钥登录）
    2. server.json  （host/port/user/password）
"""
import json
import os
import sys

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def secrets_dir() -> str:
    env = (os.getenv("GEO_SECRETS_DIR") or "").strip()
    if env:
        return env
    return os.path.join(os.path.dirname(ROOT), "medical-secrets", "geo")


def load_config():
    path = os.path.join(secrets_dir(), "server.json")
    if not os.path.isfile(path):
        raise SystemExit(
            f"未找到统一机密仓库凭据：{path}。请把 liaorunnan/medical-secrets 克隆到业务仓库上一级，"
            "或用环境变量 GEO_SECRETS_DIR 指向 geo/ 子目录"
        )
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def connect():
    cfg = load_config()
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    key_path = os.path.join(secrets_dir(), "deploy_key")
    kwargs = dict(
        hostname=cfg["host"],
        port=cfg.get("port", 22),
        username=cfg["user"],
        timeout=15,
        allow_agent=False,
        look_for_keys=False,
    )
    if os.path.exists(key_path):
        try:
            cli.connect(key_filename=key_path, **kwargs)
            return cli
        except paramiko.AuthenticationException:
            cli = paramiko.SSHClient()
            cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(password=cfg["password"], **kwargs)
    return cli


def run(cli, cmd):
    stdin, stdout, stderr = cli.exec_command(cmd, timeout=600)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    code = stdout.channel.recv_exit_status()
    return code, out, err


def main():
    cli = connect()
    args = sys.argv[1:]
    if args and args[0] == "--upload":
        local, remote = args[1], args[2]
        sftp = cli.open_sftp()
        sftp.put(local, remote)
        sftp.close()
        print(f"UPLOADED {local} -> {remote}")
    elif args and args[0] == "--download":
        remote, local = args[1], args[2]
        sftp = cli.open_sftp()
        sftp.get(remote, local)
        sftp.close()
        print(f"DOWNLOADED {remote} -> {local}")
    else:
        cmd = " ".join(args)
        code, out, err = run(cli, cmd)
        sys.stdout.write(out)
        if err.strip():
            sys.stderr.write(err)
        sys.exit(code)
    cli.close()


if __name__ == "__main__":
    main()
