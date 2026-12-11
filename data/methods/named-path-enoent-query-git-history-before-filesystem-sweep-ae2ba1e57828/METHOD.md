---
method_id: named-path-enoent-query-git-history-before-filesystem-sweep-ae2ba1e57828
name: named-path-enoent-query-git-history-before-filesystem-sweep
description: 在 git 版本化的工作区中，对具名精确路径的首次探测（read/grep/HTTP）返回确定性未命中（No such file or directory / 404）时，这不是"搜索没搜到"，而是"当前 checkout 不含该目标"的确定性断言——此时对全仓做 search_files/find/grep 宽扫必然落空，因为目标根本不在当前树里。唯一未知量是"哪个 ref/commit 含这条路径"：一次 git log --all -- <path> 即得提交集，再用 contains / is-ancestor 判定相对 HEAD 的可达性；内容用 git show <ref>:<path> 直接读，不 checkout、不动基线；最后把"磁盘树落后于 main / 运行进程是新版"的分歧作为部署态事实上报，不在任务内擅自改树。
aliases: 文件找不到先查git历史, git show读历史提交里的文件, detached工作树缺文件, grep报没有那个文件, 旧检出缺新代码, 读取落空别全仓搜
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1224:f5101e5225db2a21361c
evidence_refs: learning:learn:9dcc6a279b5a
created_at: 2026-12-03T13:01:15.688841+08:00
updated_at: 2026-12-03T13:01:15.688841+08:00
---
## Trigger
git 版本化工作区内，对一条具名精确路径的首次读取/grep/HTTP 探测返回确定性未命中（ENOENT / Not Found），且目标就是这条路径本身，而非"任何具备某属性的文件"。

## Discriminator
失败回执点名精确路径且为 No such file or directory / 404——属确定性缺席，与 timeout、EPERM、锁等瞬态/权限失败可区分；同时工作区为 git 仓库（任务上下文含 commit/PR/SHA 标识），git log --all -- <path> 可一跳回答"哪条 ref 含此路径"，而文件系统搜索空间已被该回执证明为空。

## Short path
- 先判失败类别：路径点名的 ENOENT/404 = 确定性缺席，走 git 路线；timeout/EPERM = 瞬态或权限问题，不适用本方法
- git log --all --oneline -- <path>：未知量=哪些提交包含此路径
- git branch --contains <commit> + merge-base --is-ancestor <commit> HEAD：未知量=该提交相对当前检出 HEAD 是否可达
- git show <commit>:<path>（含相关文件 diff）读取内容与实现：不切换分支、不改 worktree
- 对比运行进程 provenance（lsof cwd / 启动版本）与磁盘 HEAD：若运行代码新于磁盘树，将基线漂移登记为部署缺口上报宿主，结束发现

## Stop conditions
- 已定位包含该路径的提交，且经 git show 取得完整内容
- git log --all 为空 → 路径可能拼写错误或从未存在，改核路径来源/列父目录
- 目标位于未跟踪或生成物区域（如 .tmp 运行时载荷）→ git 历史盲区，直接列父目录定位

## Verification
- 定位到的提交 diff 确实触及该精确路径（stat 核对）
- contains 与 is-ancestor 输出相互印证 ref 拓扑结论（如：在 main tip、非当前 HEAD 祖先）
- git show 输出与预期制品一致（模块 docstring / 入口函数 / 注册逻辑可辨认）
- 全程 git status 不变，未发生 checkout/分支切换等基线变更

## Counterexamples
- 失败是 timeout 或权限错误而非 ENOENT/404：判别面已变——那是瞬态/访问问题，应重试或修复访问，而非查历史
- 目标是未跟踪的运行时产物（如 .tmp 下的派工脚本/回执）：git 历史看不见它，应直接列父目录
- 没有精确路径、只有属性或 token 描述：不满足"具名路径"触发条件，改走内容精确词/词根簇检索方法
- 文件就在工作树中、只是内容或版本可疑：这是内容核验问题，不是存在性定位问题，本方法不适用
