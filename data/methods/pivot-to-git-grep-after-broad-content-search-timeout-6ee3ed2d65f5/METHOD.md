---
method_id: pivot-to-git-grep-after-broad-content-search-timeout-6ee3ed2d65f5
name: pivot-to-git-grep-after-broad-content-search-timeout
description: 通用『文件名+内容』全库搜索在本工作区已实测超时（≥60s）后，不重发同类宽搜索，按目标形态分流定位：目标是可逐字复制的 token（任务/消息/lane ID、提交号、枚举名）且回执已示工作区为 git 仓库时，直接 git grep -n 一次拿到文件:行，毫秒级；token 预期落在未跟踪/ignored 数据面（.tmp、data/audit 等账本工件）时 git grep 天然看不见，改走已示范命名模式的具名直读或专用账本查询。本环境无 GNU timeout，不要用不存在的命令做限时包装；时限靠路径收窄与工具自身速度满足。只有 token 缺失或经已知 token 复核索引后仍 0 命中，才升回宽搜索。
aliases: search_files 卡住了怎么换, 全仓库搜一个字符串, 定位某个 ID 在哪个文件, grep 找标识符出现位置, macOS 没有 timeout 命令
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:3009:a64316cb452b0cb759e5
evidence_refs: learning:learn:9ee7b5ab7eff
created_at: 2026-12-20T14:31:10.755357+08:00
updated_at: 2026-12-20T14:31:10.755357+08:00
---
## Trigger
下一步需要在工作区定位一个从验收文本/回执逐字可得的具体标识符或字串的出现位置，而同一工作区的通用『文件名+内容』搜索工具刚返回 ≥60s 超时回执。

## Discriminator
三条当时已知事实：① 宽搜索工具刚在同一工作区实测 60s 超时——重发是可预测的重复失败，不产生新决策输入；② 目标是逐字 token，且在先回执（git_head、.releases 路径、ANCESTOR_OK、merge 记录）已表明工作区是 git 仓库，索引化 grep 可用且快；③ 部分 token 的预期落点是未跟踪/ignored 数据面（.tmp 聚合文件、data/audit/*.jsonl），git grep 默认不覆盖——该面必须走具名直读而非任何树内 grep。

## Short path
- 从最近验收文本/回执逐字复制目标 token（不重造、不缩写），并判定其预期落点：git 跟踪面（src/tests/docs）还是未跟踪数据面（.tmp、data/audit）。
- 跟踪面：直接 `git grep -n "<token>"`（可加 `-- <路径>` 收窄），命中行即文件:行定位，零宽搜索。
- 数据面：按回执/文档已示范的命名模式直读（如 data/audit/tasks/<GOAL-ID>.jsonl）或用专用账本/队列查询工具，不做全目录内容扫描。
- 对每个命中文件做定向读取核对；多个 token 逐个各发一次精确 grep，不合并成模糊词。
- git grep 0 命中时先用另一确认存在的 token 复核索引有效；确认目标在 ignored 面或词面有误，才升回宽搜索或修正 token。

## Stop conditions
- 目标文件:行/记录已由 grep 或直读回执给出，且后续引用逐字来自该回执。
- 已确认目标不在跟踪面并改走具名直读/账本查询后，不再对同一目标做任何树内搜索。

## Verification
- 定位结论中的文件:行、记录 ID 逐字来自 git grep/直读回执原文，不凭记忆重写。
- 对未跟踪/ignored 面的『不存在』结论不得以 git grep 0 命中为证据；须引用覆盖该面的直读或专用查询回执。

## Counterexamples
- 目标是语义描述而非逐字 token（如『哪段代码处理输出预算归因』）→ 无关键词可 grep，需语义检索/目录发现，本方法不适用。
- 目标文件在 .tmp、data/audit 等 gitignored/未跟踪面（本集 .tmp-n1n2-sources.json 正是宽搜索命中、git grep 不可见）→ 套用 git grep 会得到假 0 命中。
- 宽搜索从未超时且相关词面未知的首轮 discovery → 仍应先宽搜索；本方法只在出现实测超时回执后接管。
- 要检索历史版本或已删除内容（何时引入某串）→ 用 git log -S/-G 而非工作树 grep。
