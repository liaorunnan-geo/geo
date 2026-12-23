# 20261223 仓库转入组织 liaorunnan-geo 并设置协作者只读（仅拉取代码）

## 基本信息

- 日期：2026-12-23
- 目标：按项目所有者反复要求「两个人都只能拉取代码」——让 `1632349530-star`、`wenruixin` 对 GEO 业务仓库只有 **Read（pull）** 权限，不能推送；不授予统一机密仓库 `liaorunnan/medical-secrets` 或任何其他仓库权限。
- 执行人/智能体：WorkBuddy
- 关联：承接 `records/20261223-协作者权限只读限制（撤销write邀请）.md` 与 `PITFALLS.md` G-026（个人账户私有仓库无法给只读协作者）

## 动作与过程

1. **原因确认**：个人账户 `liaorunnan` 的私有仓库 `geo` 的协作者只能是 Write（GitHub 官方限制，见 G-026）；组织仓库支持 **Read（pull）** 角色。GitHub 免费账户可创建免费组织，免费组织邀请只读外部协作者不收费（GitHub Community #161271）。
2. **创建免费组织**：Chrome 已登录 GitHub，访问 `https://github.com/account/organizations/new` → 选 Free「Create a free organization」→ 组织名 **`liaorunnan-geo`**、联系邮箱 1742475562@qq.com、归属 My personal account、勾选服务条款 → 创建成功（无支付方式要求）。
3. **转入仓库**：`https://github.com/liaorunnan/geo/settings#danger-zone` → Transfer → `https://github.com/liaorunnan/geo/transfer`，选择「Specify an organization or username」填 `liaorunnan-geo`，确认框输入 `liaorunnan/geo`，点击转移 → 跳转后访问 `https://github.com/liaorunnan-geo/geo` 确认成功（私有仓库、原 `main` 分支/历史完整，旧地址 GitHub 自动重定向）。
4. **以 Read 角色邀请两人**：组织仓库 `https://github.com/liaorunnan-geo/geo/settings/access` → Add people：
   - 搜 `1632349530-star` → Invite outside collaborator → 角色单选 **pull（Read）** → Add selection → 生成待接受邀请 ID **353373571**，列表显示 `Role: read`；
   - 搜 `wenruixin` → Invite outside collaborator → 角色单选 **pull（Read）** → Add selection → 生成待接受邀请 ID **353374132**，列表显示 `Role: read`。
   - 复核待接受邀请筛选页：两条邀请均为 `Role: read`（Direct access）；组织成员仅 owner `liaorunnan` 1 人。
5. **转移后适配与核验**：
   - 本地 `git remote set-url origin git@github.com:liaorunnan-geo/geo.git`，`git ls-remote origin` 成功（HEAD = a81d88b）；
   - 组织仓库 Settings → Secrets and variables → Actions：`GEO_SERVER_HOST`、`GEO_SERVER_USER`、`GEO_SERVER_SSH_KEY` **3 个 Secrets 保留**；
   - 更新仓库内活跃引用：`AGENTS.md` 远程地址、`app/main.py` `/api/info` 的 repo 字段、`tools/setup_github_secrets.py` 的 `REPO` 与文档说明；`PITFALLS.md` G-026 补充最终解决与预防；历史记录保持原样（记录当时事实）。
6. 未对 `liaorunnan/medical-secrets` 或任何其他仓库做权限/成员操作。

## 结果与证据

- 新仓库地址：**https://github.com/liaorunnan-geo/geo**（private；旧 `github.com/liaorunnan/geo` 自动重定向）
- 新组织：**liaorunnan-geo**（GitHub Free 组织，成员 1：liaorunnan）
- 待接受只读邀请（接受后即生效，仅可查看/克隆/拉取，不能 push）：
  - `1632349530-star`：邀请 ID `353373571`，**Role: read（pull）**
  - `wenruixin`：邀请 ID `353374132`，**Role: read（pull）**
- 接受链接（两名被邀请人共用，需各自账号登录）：**https://github.com/liaorunnan-geo/geo/invitations**
- Actions Secrets 3 个保留；迁移后提交 `bd0495a` 推送组织仓库成功 → Actions run #35「部署到腾讯云服务器」**completed successfully（37s）**；生产 `GET http://119.29.166.205:16688/api/info` 返回 `repo=https://github.com/liaorunnan-geo/geo`、`/health` 正常（v0.6.0）；旧地址 SSH `git ls-remote git@github.com:liaorunnan/geo.git` 仍可解析到同一 `main`（重定向有效）。
- 统一机密仓库 `medical-secrets` 未新增任何权限/成员。

## 问题记录

- 浏览器弹窗/表单元素点击注意：GitHub 组织创建页的 radio 需按坐标点到圆形单选按钮（DOM click 未生效时改用真实坐标）；迁移页「Choose an owner」下拉在无响应时改用「Specify an organization or username」自由填写组织名即可。
- **G-026 更新**：个人私有仓库不能给只读协作者 → 转免费组织后邀请时选 `pull`（Read）角色即可，无需付费；转入后 Actions Secrets、代码/历史、旧链接重定向均保留，但本地 remote 与文档中仓库路径需同步更新。

## 复盘与下一步决策

- 本次结论：通过「建免费组织 + 转仓库 + Read 角色邀请」实现了「两个人都只能拉取代码」；两人接受后权限为只读（可 clone/pull，不可 push）。
- 下一步：把新的邀请链接发给两位；对方接受后如需验证可在仓库 Settings → Collaborators 看到两人 `Read`。如后续需要写权限，再在组织仓库把对应成员角色改为 Write 即可。
