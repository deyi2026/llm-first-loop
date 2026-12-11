---
method_id: pin-running-process-identity-read-its-deployed-copy-not-repo-copies-9ab47c3ff420
name: pin-running-process-identity-read-its-deployed-copy-not-repo-copies
description: 待核断言是『某个正在运行的受管服务此刻的行为/上限/配置』，而仓库里同一文件路径存在多个分歧副本（worktree 克隆、发布快照、旧分支）时：第一未知量不是『哪份副本写着答案』，而是『执行进程实际加载哪份』。先用服务清单/进程版本表把 pid→git_head→部署根一跳解析出来，只读该部署根下的那份文件（或按该 head 用 git show 取），并与被引源做 sha256/行数对账；再用各进程启动 head 与 code_current 标记把行为归因到具体入口——旧 head 且缺新符号的进程才可能是旧行为来源。禁止对身份已钉死的文件先全库枚举再逐份裁决副本。
aliases: 线上到底跑的哪份代码, 文件好多份先确认哪份生效, 按进程号反查生效版本, 还在跑历史版本的服务怎么找, 行为对不上源码先看真实加载那份
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3668:8d867df8f70530258dc0
evidence_refs: learning:learn:00e2d0527696
created_at: 2026-12-06T06:50:45.422493+08:00
updated_at: 2026-12-06T06:50:45.422493+08:00
---
## Trigger
需要核实一个已给或可查 pid/git_head 的在跑受管服务的实际行为、上限或配置，且工作区中该代码路径存在多个 HEAD 各异的同名副本（worktree 克隆、.releases 发布快照、旧分支头）。

## Discriminator
执行进程的身份（pid→git_head→部署根）在动手前已给定或一跳可查（用户指令/服务清单/进程版本表），它唯一决定哪份副本是权威；HEAD 不一致的本地副本、以及回执标 code_current=false 的旧进程，对该断言是干扰项而非候选答案。

## Short path
- 未知量：被指控行为是否属于执行权威。一跳解析身份：服务清单/进程版本表 → pid → git_head → 部署根路径。
- 只读权威副本：读部署根下该文件，或按该 head `git show <head>:<路径>`，定位被点名符号/常量核实际取值。
- 对账：权威副本与被引源（如具名分支）做 sha256/行数比对；一致则引用成立，不一致则分歧本身即结论。
- 归因其余入口：按各在跑进程的启动 head + code_current 标记枚举入口，仅旧 head 且缺新符号者可能是旧行为来源。
- 裁决完成即停；其余独立未知量按各自具名记录单独一跳直查，不回头再做宽发现。

## Stop conditions
- 权威副本中被点名的行为/取值已读到，且与被引源对账一致（或差异已定位到具体入口）→ 断言裁决完成。
- 进程身份无法解析（无清单/无 pid→代码映射）→ 不在本地副本间猜测，上报请求运行身份。
- 旧 head 进程已能解释被指控行为来源 → 归因完成，停止继续溯源。

## Verification
- 引用行号前先核对该副本的行数/sha 与被引源一致；行数悬殊（如几百行 vs 两千行）即副本分歧的机械信号。
- 归因行为前核对进程回执的启动 head 与 code_current 标记，确认该入口确实加载被指版本。
- 遇『空文件/读取异常』类回执，先用目录列表行数与该副本所属 HEAD 复核再采信，不得据此下结论。

## Counterexamples
- 任务目标就是盘点/重构全部本地克隆或该文件的 git 历史——枚举副本即目标本身。
- 断言只针对具名分支的仓库状态（『该分支现在包含什么』）——直接按分支 git show 即权威，无需解析进程。
- 目标文件不属于任何已部署服务（本地脚本/文档）——运行身份不构成约束，按所属树 HEAD 裁决。
- 无受管部署、无进程清单的普通仓库——不存在多入口归因问题，按被审树的 HEAD 走即可。
