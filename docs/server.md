# 服务器与部署文档（GEO 项目）

> 目标：换一台机器照本文档能接着干。敏感信息（密码/私钥）只存本机 `.secrets/`，不进本文件。

## 服务器

- 地址：119.29.166.205（腾讯云，Ubuntu 26.04 LTS，x86_64，4C / 3.6G / 39G）
- 登录用户：ubuntu（免密 sudo）
- 凭据：`.secrets/server.json`（密码）、`.secrets/deploy_key`（CI/CD 专用 SSH 私钥，公钥已装到服务器 `~/.ssh/authorized_keys`）
- 已装环境：Docker 29.1.3、Docker Compose 2.40.3、git 2.53.0；ufw 未启用
- **腾讯云安全组需放行 TCP 16688**（控制台操作，服务器内部防火墙不拦）

## 服务

- 代码：`app/`（FastAPI），容器内 8000 端口，经 docker compose 映射到宿主机 **16688**
- 部署目录（服务器）：`/home/ubuntu/geo/`
- 启动：`cd /home/ubuntu/geo && docker compose up -d --build`
- 验证：`curl http://119.29.166.205:16688/health` → `{"status":"ok"}`

## CI/CD

- GitHub Actions：`.github/workflows/deploy.yml`，push 到 `main` 触发
- 流程：rsync 同步仓库 → 服务器执行 `docker compose up -d --build`
- 依赖仓库 Secrets（Settings → Secrets and variables → Actions）：
  - `GEO_SERVER_HOST` = 119.29.166.205
  - `GEO_SERVER_USER` = ubuntu
  - `GEO_SERVER_SSH_KEY` = `.secrets/deploy_key` 私钥全文

## 本地操作服务器

```bash
python tools/geo_ssh.py "远程命令"           # 优先密钥登录，失败回退密码
python tools/geo_ssh.py --upload 本地 远程   # 上传文件
```

---
*最后更新：2026-12-22*
