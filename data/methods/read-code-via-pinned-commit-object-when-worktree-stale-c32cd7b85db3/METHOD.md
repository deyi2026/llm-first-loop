---
method_id: read-code-via-pinned-commit-object-when-worktree-stale-c32cd7b85db3
name: read-code-via-pinned-commit-object-when-worktree-stale
description: 多 worktree/受管镜像仓库中，指令或回执已钉死权威 main 提交 SHA，而本地检出到期或停在旧 detached HEAD 时，源码发现与核对的读取通道应选 git 对象（git show <sha>:path）而非工作树文件：文件系统搜索读到的是过期树，轻则 miss 浪费一轮，重则把旧版本逻辑当现状分析。先一条 rev-parse 对比检出 HEAD 与钉死 SHA 定通道，再按已知符号/行段有界读取；运行时数据（账本、子代理终态 JSON）不在 git 内，仍走直接路径。修改一律从钉死 SHA 新开 lane，不在旧检出上动手。
aliases: 镜像仓库代码读旧了怎么办, 游离HEAD下读最新实现, 别在过期worktree上搜函数, 按指令给的基线提交读码, 本地检出和main不一致先对HEAD
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:5613:b8ba00e85227a07c1fcc
evidence_refs: learning:learn:4cd44e65e6c6
created_at: 2026-12-06T13:02:54.800825+08:00
updated_at: 2026-12-06T13:02:54.800825+08:00
---
## Trigger
任务指令或工具回执已给出权威提交 SHA（如『基于 main 4ad52c92 开 lane』、发布回执 git_head=4ad52c92…），需要读取/核对当前权威源码，而本地检出的 HEAD 未知或可能停在此 SHA 之外。

## Discriminator
权威 SHA 已被指令/回执钉死；一条 rev-parse 即可显示本地检出 HEAD ≠ 该 SHA（本集镜像停在旧 detached 0d52015d8），且紧接着的工作树内容搜索确实 miss。两个事实共同判定：文件系统通道读的是过期树，权威代码只存在于对象库；在验证检出 HEAD==钉死 SHA 之前，任何工作树读取结果都不能当作当前版本。

## Short path
- 先一条 git rev-parse：确认合并后 main == 指令钉死 SHA，同时暴露本地检出 HEAD（未知量：哪个读取通道指向权威代码）。
- 之后所有源码读取统一走 git show <钉死SHA>:<path>，按指令点名的函数/符号做有界 grep/sed 定位段（未知量：分类逻辑与终态信任源现状），不做全树枚举。
- 运行时记录按命名 id 直接路径读取（账本 jsonl、子代理终态 json；未知量：失配的逐字段形状）——这些数据不在 git 对象里。
- 实施修改时从钉死 SHA 新开唯一干净 lane；旧检出只读或不动，不在其上搜索或补丁。

## Stop conditions
- 目标函数及其分支逻辑已在钉死 SHA 的对象输出中读到、且与指令描述的根因吻合 → 停止定位，进入修复。
- 账本行与子代理终态的逐字段比对矩阵已取得 → 停止取证。
- rev-parse 显示检出 HEAD 已等于权威 SHA 且工作树干净 → 本方法关闭，文件读取即权威通道。

## Verification
- 每条源码读取回执的命令里都是同一钉死 SHA（git show <sha>:path），无旧检出内容混入。
- 所引符号（函数名、unsettled/contradiction 分支等）在该对象输出中逐字可见，而非凭记忆或旧版本假设。
- 新开 lane 的 base 字段与钉死 SHA 逐字一致。

## Counterexamples
- 本地检出 HEAD 已等于权威 SHA 且工作树干净：文件读取/搜索本身就是权威通道，git show 是纯开销。
- 目标是某 lane worktree 内未提交的 WIP：对象库根本没有这些内容，必须直接读该 worktree。
- 指令与回执对权威 head 各执一词且无仲裁来源：第一个未知量是『哪个 ref 权威』，先解决它再谈通道。
- 目标是运行时数据或生成产物（账本、日志、构建产物，不入 git）：文件系统通道本就是正解，对象通道不适用。
