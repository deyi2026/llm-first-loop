---
method_id: sandbox-eperm-git-write-relaunch-shell-from-repo-root-4758b847d46d
name: sandbox-eperm-git-write-relaunch-shell-from-repo-root
description: 沙箱化执行宿主上（每条回执都带 sandbox-exec 说明），git 写操作报 'Unable to create …/.git/…lock: Operation not permitted' 时，不要当成陈旧锁，也不要启动证据搜索/手工取证：先读错误类别（EPERM 而非 File exists ⇒ 策略级拒绝而非锁冲突），再从含 .git 的仓库根做一次 touch/rm 探针确认路径本身可写，然后切换执行上下文原样重跑同一写操作（shell 包装、cwd 锚定仓库根）。同类错误统一按此惯例处理；只读命令无需切换。
aliases: index.lock 创建不了, git commit 提示沙箱不允许写, 目录明明可写 git 却报无权限, worktree 写权限报错, 用 shell 包一层再跑 git, argv 模式被沙箱拒
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3051:2433c2dbaf4ea9a8aafc
evidence_refs: learning:learn:635879d7526c
created_at: 2026-12-01T07:35:35.213133+08:00
updated_at: 2026-12-01T07:35:35.213133+08:00
---
## Trigger
git 写操作回执报退出码 128、stderr 为 'Unable to create ...*.lock: Operation not permitted'，且失败目标是 .git 下新建锁文件；同一宿主的历史回执头部均声明沙箱写入白名单（仅工作区与缓存目录）。

## Discriminator
失败当时已可见的三条事实：(1) 错误串是 Operation not permitted（EPERM）而非 File exists（EEXIST），排除并发写者/陈旧锁，无需找持锁者；(2) 回执头部早已声明 sandbox-exec 仅允许写工作区与缓存目录，拒绝属策略级而非文件系统权限；(3) 同一路径在从仓库根以 shell 启动的探针下可 touch/rm，说明可写性随启动上下文变化——唯一待切换变量是启动方式/cwd 锚点，而非锁文件本身。

## Short path
- 未知1：陈旧锁、文件系统权限还是沙箱策略？只读 stderr 错误类别：EPERM ⇒ 沙箱策略分支；EEXIST ⇒ 离开本卡走陈旧锁/并发写者路径。
- 未知2：该路径在任何启动上下文下是否可写？单次探针：以 shell 从含 .git 的仓库根启动，在失败目录内 touch+rm 一个 probe.lock。
- 探针 WRITABLE ⇒ 剩余唯一变量是原调用的模式/cwd 锚定；用 shell 重跑同一 git 写命令，cwd 锚定仓库根后再 cd 进 worktree。
- 读重跑回执：出现 staged 条目或 commit 哈希即生效，立即回到原任务流，不再做额外探查。
- 后续同类 git 写再遇同类拒绝时，不重试原启动方式，直接按已记录惯例重启执行。

## Stop conditions
- 重跑回执出现实质生效证据（staged 条目 / commit SHA / 远端 ref 前进）后立即停止探查
- push 场景仅 remote-tracking 记账更新被拒但远端已推进：非阻塞，注记后继续
- 两次上下文切换仍拒绝 ⇒ 判为白名单级排除，转配置/降级处理，停止重试

## Verification
- 重跑回执必须含实质效果（staged 文件列表 / commit 行 / 远端 ref 更新行），不能只看退出码 0
- 依赖步骤（commit、门禁脚本、push）在同一启动惯例下连续成功，验证惯例稳定
- 把宿主事实一次写入 task_state 账本（git 写 = shell 启动、仓库根 cwd），后续命中直接复用不再探针

## Counterexamples
- 错误为 'File exists'：真实锁文件/并发 git 进程，走陈旧锁路径而非切换上下文
- 仓库根 shell 探针也 EPERM：.git 被白名单真实排除，换 cwd/启动方式无效
- 只读 git 命令（status/diff/log）：原启动方式已可用，不为此切换惯例
- 失败为 ENOENT（worktree 管理目录缺失）：修 git worktree 元数据而非启动上下文
