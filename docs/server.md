# 服务器与部署文档（GEO 项目）

> 目标：换一台机器照本文档能接着干。**凭据不在业务仓库**：统一存放在统一机密仓库 `liaorunnan/medical-secrets` 的 **`geo/`** 子目录（规则见 AGENTS.md 规则5；本业务仓库已清理历史，禁止回传）。

## 服务器

- 地址：119.29.166.205（腾讯云，Ubuntu 26.04 LTS，x86_64，4C / 3.6G / 39G）
- 登录用户：ubuntu（免密 sudo）
- 凭据：统一机密仓库 `liaorunnan/medical-secrets` → `geo/`：`server.json`（登录密码）、`deploy_key`（CI/CD 专用 SSH 私钥，公钥已装到服务器 `~/.ssh/authorized_keys`）
- 已装环境：Docker 29.1.3、Docker Compose 2.40.3、git 2.53.0；ufw 未启用
- **腾讯云安全组需放行 TCP 16688**（控制台操作，服务器内部防火墙不拦）

## 服务

- 代码：`app/`（FastAPI + 前端 SPA `app/static/` + 采集 Agent `app/agent/`），容器内 8000 端口，经 docker compose 映射到宿主机 **16688**
- 访问：http://119.29.166.205:16688 （模块一：商品信息采集与商品知识库，文档见 `docs/module1-product-kb.md`）
- 数据：PostgreSQL 库 `geo`（`DATABASE_URL` 由 `.env` 的 `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` 组装，表由应用启动时自动创建）；上传文件卷 `geo_uploads:/srv/uploads`
- 环境变量（服务器 `.env`；完整模板在统一机密仓库 `geo/geo.env`，业务仓库只留不含真实值的 `.env.example`）：`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`（当前配的是阿里云百炼 `qwen-plus`，兼容 OpenAI 协议）；`LLM_API_KEY` 为空时回退内置规则模板
- 部署目录（服务器）：`/home/ubuntu/geo/`
- 启动：`cd /home/ubuntu/geo && docker compose up -d --build`
- 验证：`curl http://119.29.166.205:16688/health` → `{"status":"ok"}`

## 数据服务（docker compose，2026-12-22 部署）

| 服务 | 镜像 | 地址 | 说明 |
|------|------|------|------|
| PostgreSQL | postgres:16-alpine | 127.0.0.1:5432 | 库 geo / 用户 geo，小内存参数收敛 |
| Neo4j | neo4j:5.26-community | 127.0.0.1:7474 (Browser) / 7687 (Bolt) | heap 384m + pagecache 256m |
| Milvus | milvusdb/milvus:v2.5.4 | 127.0.0.1:19530 (gRPC) / 9091 (healthz) | standalone 模式 |
| etcd | milvusdb/etcd:3.5.14-r2 | 容器内网 | Milvus 依赖 |
| MinIO | minio/minio:latest | 容器内网（不暴露） | Milvus 对象存储 |

- **数据库全部绑定 127.0.0.1，不公网暴露**；本地访问走 SSH 隧道：
  `ssh -L 5432:127.0.0.1:5432 -L 7474:127.0.0.1:7474 -L 7687:127.0.0.1:7687 -L 19530:127.0.0.1:19530 ubuntu@119.29.166.205`
- 密码：服务器 `/home/ubuntu/geo/.env`（权限 600，属主 ubuntu）由服务器持有，与统一机密仓库 `geo/geo.env`、`geo/db.json` 一致；业务仓库已无 `.secrets/`（历史已清理），CI rsync 仍 `--exclude=".env"`，保护服务器上的 `.env` 不被覆盖/删除
- 内存预算：pg 512m / neo4j 1g / etcd 256m / minio 384m / milvus 1536m（mem_limit 硬顶）；swap 已扩至 4G、swappiness=10
- 数据卷：pg_data / neo4j_data / etcd_data / minio_data / milvus_data（docker volume）
- 注意：MinIO 用 latest 而非锁定版本（锁定 tag 拉取超时，见 PITFALLS G-006）

## CI/CD

- GitHub Actions：`.github/workflows/deploy.yml`，push 到 `main` 触发
- 流程：rsync **仅同步业务代码**（统一机密仓库不参与 CI）→ 服务器执行 `docker compose up -d --build`
- 依赖仓库 Secrets（Settings → Secrets and variables → Actions）：
  - `GEO_SERVER_HOST` = 119.29.166.205
  - `GEO_SERVER_USER` = ubuntu
  - `GEO_SERVER_SSH_KEY` = 统一机密仓库 `geo/deploy_key` 私钥全文

## 本地访问机密（统一机密仓库）

- 位置：统一机密仓库 `liaorunnan/medical-secrets` → `geo/`（克隆在业务仓库**之外**，例如 `D://Code//项目//medical-secrets`）
- 工具 `tools/geo_ssh.py`、`tools/setup_github_secrets.py` 默认读取 `<业务仓库上一级>/medical-secrets/geo/`，可用环境变量 `GEO_SECRETS_DIR` 覆盖
- 本地确需环境变量时仅复制为本地 `.env`（已 `.gitignore`），禁止提交；**严禁把 `geo/` 下文件或真实值复制回业务仓库**（含分支、tag、issue、日志、文档）

## 本地操作服务器

```bash
python tools/geo_ssh.py "远程命令"           # 优先密钥登录，失败回退密码
python tools/geo_ssh.py --upload 本地 远程   # 上传文件
```

---
*最后更新：2026-12-23（凭据迁至统一机密仓库 medical-secrets/geo；业务仓库去机密化）*
