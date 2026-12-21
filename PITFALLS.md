# 坑与经验总结（GEO 项目）

> **记录格式**：现象 → 原因 → 解决 → 预防。每条标注日期和来源（亲历 / 预警）。

## 平台认知

### G-001 AI 引擎答案不稳定，一次截图不算数 `[预警]`
- **现象**：同一问题问同一 AI，不同时间答案不同；监测到"品牌被提及"可能只是随机波动
- **原因**：生成式答案有随机性，且受提问方式、上下文、模型版本影响
- **预防**：每次监测同一问题问 3~5 次取共识；固定提问模板；记录模型版本和日期

### G-002 把 SEO 经验直接套到 GEO `[预警]`
- **现象**：堆关键词、刷外链，AI 答案毫无变化
- **原因**：AI 引擎更看重语义清晰、结构化、可引用的内容块（Q&A、定义、列表），而非传统 SEO 信号
- **预防**：内容按"AI 易引用"的标准写：直接回答、结构分明、有事实和数据支撑

## 数据

（待记录）

## 工程协作

### G-003 新生成的 SSH 密钥未授权就优先使用，导致登录失败 `[亲历 2026-12-22]`
- **现象**：生成 deploy_key 后立刻用 paramiko 连服务器，报 Authentication failed
- **原因**：脚本发现私钥文件存在就优先密钥登录，但公钥还没装进服务器 authorized_keys
- **解决**：脚本改为「密钥认证失败自动回退密码」，先密码登录装公钥，之后全程密钥
- **预防**：任何「密钥优先」的客户端都要带回退；装公钥这步永远用密码或已有密钥完成

### G-004 Git Bash 的 /tmp 等虚拟路径原生 Windows 程序不认 `[亲历 2026-12-22]`
- **现象**：tar 产物放 /tmp，paramiko（原生 Windows Python）报「系统找不到指定的路径」
- **原因**：Git Bash 的 /tmp 是 MSYS 虚拟挂载，真实位置在 `%TEMP%`，原生程序不解析
- **解决**：用 `cygpath -w <路径>` 转成 Windows 真实路径再传给 Python
- **预防**：Git Bash 与原生 Python 混用时，文件路径一律先过 cygpath -w

### G-005 服务器没装 buildx，`imagetools inspect` 全 FAIL 的假象 `[亲历 2026-12-22]`
- **现象**：批量验证镜像 tag 全部报不存在，连 postgres:16-alpine 都 FAIL
- **原因**：服务器 Docker 无 buildx 插件，命令根本不存在，不是镜像不存在
- **解决**：改用最朴素的 `docker pull` 直接验证（顺带完成预拉取）
- **预防**：验证手段本身先自检；批量探测失败要怀疑工具而不是目标

### G-006 minio 锁定版本 tag 拉取超时 `[亲历 2026-12-22]`
- **现象**：`minio/minio:RELEASE.2024-05-28...` 拉取卡在 referrers 请求 registry-1.docker.io 超时；quay.io 401、daocloud 403
- **原因**：腾讯云镜像加速只代理 docker hub 主路径，带 attestations 的老 tag 会回源直连 docker.io 被墙
- **解决**：改用 `minio/minio:latest` 拉取成功（MinIO 仅容器内网用，API 稳定，可接受）
- **预防**：国内服务器拉镜像优先走已配置加速的 docker hub 主路径；锁定 tag 失败时换 latest 并记录原因；compose 里注释说明

### G-007 milvusdb/etcd 是 Bitnami 封装，传官方命令行参数必 fatal `[亲历 2026-12-22]`
- **现象**：etcd 容器 unhealthy，日志 fatal：conflicting environment variable is shadowed by corresponding command-line flag
- **原因**：milvusdb/etcd:3.5.14-r2 实为 Bitnami 打包，入口脚本已用环境变量注入配置，再传 `etcd -listen-client-urls ...` 命令行参数会冲突
- **解决**：删掉 command，全改 Bitnami 环境变量（ALLOW_NONE_AUTHENTICATION=yes、ETCD_ADVERTISE_CLIENT_URLS 等），数据目录随之为 /bitnami/etcd/data
- **预防**：用第三方再封装镜像前先看它的 ENTRYPOINT/文档，别套上游原版的配置方式

---
*持续更新。每次踩坑当场记录。*
