---
method_id: sandbox-linked-worktree-commit-eperm-use-workspace-shared-clone-1dc605e39b4d
name: sandbox-linked-worktree-commit-eperm-use-workspace-shared-clone
description: 受管沙箱仅允许写工作区与缓存目录，而 linked worktree 的 git index 位于宿主 .git/worktrees/ 写保护区内：工作区文件编辑（git apply / cat>）可成功，但 git add/commit 必报 index.lock Operation not permitted。需要产出候选提交时，不在 linked worktree 内尝试提交；直接在仓库根内 git clone --shared 建可写提交面，checkout 既有 lane 分支、绝对路径引用宿主树工件（patch/manifest）、apply+定向测试后提交，git show --stat 核对树内文件集，并在 lane 登记/汇报中如实写明提交树实际所在检出，不冒充 linked worktree。
aliases: worktree 提交报 index.lock Operation not permitted, 沙箱里 git commit 没权限怎么办, linked worktree 写不了 .git 索引, 候选收尾提交落在共享 clone, 换 checkout 后 patch 路径找不到
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9362:9105bd3c7c1e228a0401
evidence_refs: learning:learn:38a5e7ae718a
created_at: 2026-11-29T19:49:30.018503+08:00
updated_at: 2026-11-29T19:49:30.018503+08:00
---
## Trigger
受管沙箱会话中需要产出候选提交（git add/commit 等 index/refs 写），且执行面是宿主主仓的 linked worktree；每条回执头部都带沙箱写边界声明。

## Discriminator
回执中反复出现的『仅允许写工作区与缓存目录』声明＋git 机制事实：linked worktree 的 index 锁文件在宿主 .git/worktrees/ 下（写保护区外不可写），而仓库根内自建 clone 的 .git 落在可写区内。该声明从本 run 第一条命令回执起就可见，足以在动手前判定 worktree 内提交必败。

## Short path
- 开局读任一回执头的沙箱写边界声明，判定本任务是否含 index/refs 写（提交/建分支）需求
- 若需要提交：跳过在 linked worktree 内 commit 的尝试，直接在仓库根内 git clone --shared 建可写提交面
- clone 内先 rev-parse HEAD 与 --abbrev-ref 核对实际分支/基线；lane 分支已存在则直接用既有分支，不 checkout -b
- 引用宿主树工件（patch/manifest）一律绝对路径，换 checkout 后相对路径会失配；git apply 进 clone 并复制 manifest
- clone 内跑定向测试后提交；git show --stat 核对树内文件集 = patch 的 +++ b/ 清单 + manifest
- lane 登记与收口汇报中如实写明提交树实际检出位置（clone 路径），不写成 linked worktree

## Stop conditions
- 环境声明允许写宿主 .git 或非沙箱执行：直接在 linked worktree 提交，不引入 clone 绕路
- clone 内 HEAD 或分支与 lane 登记基线不符：停止落位，先核对再写
- patch 字节校验失败或 apply 冲突：如实报告并停止（有界任务边界）

## Verification
- 提交后 git show --stat 的文件集与 patch 目标文件清单 + manifest 逐一相等
- 宿主树原 patch sha256 复核逐字节不变（原件未动）
- 提交 SHA 可解析，且 HEAD 为 lane 登记 base_main_sha 的后代

## Counterexamples
- 非沙箱或全仓可写环境：clone 组合拳是多余绕路，且制造登记 worktree 与提交树双检出分裂
- 任务只需改工作区文件并跑测试、无提交需求：linked worktree 内即可完成，不触发本方法
- worktree 配置了位于可写区的独立 per-worktree gitdir：index 写可能成功，先一次探针实测而非预设失败
- 门禁契约要求提交与登记 worktree 严格同体时：clone 落位会造成身份分裂，应改用可写的统一检出或按身份卡如实登记实际形态
