# 20261223 添加 GitHub 协作者（wenruixin）

- 日期：2026-12-23
- 目标：按项目所有者要求，把 GitHub 用户 `wenruixin` 加入 `liaorunnan/geo` 作为协作者；**不授予统一机密仓库 `liaorunnan/medical-secrets` 或其他项目任何权限**。

## 动作与过程

1. 本机 `git credential fill` 凭据助手进入交互式验证导致 GitHub API 路径不可用（未绕过、未改凭据）。
2. 改用本机 Chrome（已登录 GitHub）访问仓库权限设置页：`https://github.com/liaorunnan/geo/settings/access`。
3. 点「Add people」→ 搜索 `wenruixin` → 选择 GitHub 用户 `wenruixin` → 点「Add wenruixin」。
4. 页面提示：**「wenruixin has been added as a collaborator on the repository.」**；Direct access 显示 `2 invitations`，待接受邀请列表新增 `wenruixin`（邀请 ID `353327410`），权限为仓库协作者邀请（默认 Write，与 1632349530-star 相同）。
5. 未访问/修改 `liaorunnan/medical-secrets` 或任何其他仓库的权限。

## 结果与证据

- `liaorunnan/geo`（private）：待接受邀请 2 个 —— `1632349530-star`（ID 353322344）+ **`wenruixin`（ID 353327410）**；协作者名单仍为 owner `liaorunnan`（待接受后计入）。
- 接受链接（两名被邀请人共用）：`https://github.com/liaorunnan/geo/invitations`（需用对应 GitHub 账号登录）。
- 未对统一机密仓库 `medical-secrets` 做任何操作。

## 问题记录

- 本机 Git 凭据管理器（GCM）当前需要交互式验证，`git credential fill` 超时；改用 Chrome 页面操作完成邀请（未输出/未落盘任何凭据）。

## 复盘与下一步决策

- `wenruixin` 接受邀请后即可访问并参与 `liaorunnan/geo`；GEO 业务仓库已去机密化，协作者看不到统一机密仓库。
- 如需调整权限或移除：仓库 Settings → Collaborators 操作（或 `DELETE /repos/liaorunnan/geo/collaborators/wenruixin`）。
