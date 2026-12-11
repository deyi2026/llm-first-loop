---
method_id: route-lane-state-queries-to-owning-plane-not-filename-guesses-11f821d66c64
name: route-lane-state-queries-to-owning-plane-not-filename-guesses
description: 续跑多日批次需定位本批 worktree/lane 工作树及其在途状态时，先把问题归位到持有真值的平面：worktree/分支/HEAD 归 git 枚举（git worktree list），跨会话归属归协调回执，repo 文件只承载文件面内容。用 goal/设计文档/本会话回执中的批次 tokens 一次过滤枚举即得唯一命中；不要对协调状态文件做文件名模式猜测检索——那是向文件面问状态面的问题，miss 后换新 guess 只会无界扩散。
aliases: 找不到工作树怎么办, 定位本批 worktree, lane 工作树在哪, 分支名关键词过滤, 别猜协调文件名
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:4183:894c8e460d175516b902
evidence_refs: learning:learn:d0ef50bc7232
created_at: 2026-12-05T21:57:06.399899+08:00
updated_at: 2026-12-05T21:57:06.399899+08:00
---
## Trigger
续跑长周期批次（如 day-N 续跑）时需定位本批活动 worktree/lane 工作树与在途修改，任务只给批次关键词、未给路径；或对协调状态文件的一次文件名猜测检索已 miss。

## Discriminator
手头已有权威枚举面与命名约定证据：早前 git worktree list 输出已显示分支名=批次 tokens+日期的约定；goal 记录、设计文档路径与本会话 D19 回执已含本批 tokens（longrun、L01-L02、20261204）。目标状态可在枚举面按 tokens 唯一过滤，不必藏身于某个猜测文件名的 repo 文件里。

## Short path
- 从 goal 记录、设计文档路径与本会话既有回执提取批次 tokens（域名/编号/日期）
- 对 git worktree list（已在手或重跑一次）按 tokens 过滤——未知量：哪棵树属于本批→唯一命中
- 进入该树跑 git status --porcelain——未知量：在途修改完整清单（后续冻结/收编的输入）
- git log --oneline -5 核对树顶 HEAD 与最新 checkpoint 声明的 lane head 一致
- 停止发现，转入具名缺口定位（精确标识符/测试名检索），不再做状态面文件猜测

## Stop conditions
- 唯一 worktree 命中且分支名含批次 tokens
- 树顶 HEAD 与 goal 最新 checkpoint 声明的 lane head 逐字一致
- 过滤命中为空或不唯一时：不得切换为另一轮文件名 guess；改用 goal id/日期收窄或先读命名约定来源

## Verification
- 分支/worktree 命名 tokens 与 goal/设计文档标识对应
- git log 顶部 commit 即 checkpoint 回执声明的 lane head（本集 67311caf7）
- porcelain 清单与最终冻结交接的文件集/SHA 一致

## Counterexamples
- 该管线协调状态确实以 repo 文件持久化且回执给出常驻路径（如 lanes.jsonl 类常驻文件）：此时词根文件名检索才是正确平面，勿套用
- 冷启动、无任何命名 tokens/约定证据（无 goal/协调回执在手）：先枚举或读约定文档，token 过滤无从谈起
- tokens 命中多棵树（同名批次跨日期共存）：grep 不唯一，须加日期/goal id 收窄后才能停
