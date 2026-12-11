---
method_id: search-code-at-named-release-ref-not-unverified-worktree-checkout-3d322062c468
name: search-code-at-named-release-ref-not-unverified-worktree-checkout
description: 当任务要定位运行中系统某行为的实现代码，而任务上下文记录已点名权威版本（release/base 的 SHA 或分支引用）时，把『本地工作树 checkout 是否等于该权威版本』当作搜索前的先决未知量：要么一次 HEAD 对照，要么直接在点名的引用上搜索目标符号、按引用读段。未核实的镜像工作树可能停在旧 commit，对仅存在于新版本的符号会产生假阴性（全树 0 命中，权威 ref 上十余处），还会让命中文件列表悄悄缺项、诱导在错误文件上反复定点 grep；按引用搜索一步同时锁定文件位置与版本正确性。
aliases: 工作树是旧版 grep 搜不到运行代代码, 镜像目录落后于 release 版本, 本地代码是不是旧版本先确认再搜, 直接在发布分支上搜代码, 按任务记录里的版本号查源码
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2416:9c12a12f5995f987bf00
evidence_refs: learning:learn:78c86e38aec7
created_at: 2026-12-10T03:56:57.163916+08:00
updated_at: 2026-12-10T03:56:57.163916+08:00
---
## Trigger
任务要求定位/阅读『运行中系统』的实现代码（某状态机、门禁检查、工具入口），且任务上下文的记录/回执已点名权威版本（release SHA、base 分支引用），而本地工作树/镜像目录的 checkout 版本未核实——本地内容搜索结果可能与运行代代码版本不符。

## Discriminator
在任何文件搜索之前，任务记录已给出两个当时可知事实：(1) 运行代的权威版本被显式写出（release/base 指向具体 SHA 的分支）；(2) 目标符号在记录正文里被逐字引用。因此『本地工作树内容搜索』带有一个未验证前提：checkout 是否等于该权威版本；不成立时搜索会系统性漏报，并把‘符号不存在’的假阴性当成‘未实现’的结论。

## Short path
- 先决未知量只有一个：本地 checkout 版本是否等于记录点名的 release SHA？用一次 git rev-parse HEAD 对照，或直接跳过工作树。
- 直接在点名的引用上搜索记录中逐字出现的目标符号：git grep -n <符号> <release 引用或 SHA> -- —— 一步同时得到文件位置与版本正确的证据。
- 用 git show <引用>:<路径>（必要时 sed 取段）读取目标代码，确保读到的是运行代内容而非旧 checkout 内容。
- 仅当要在本地工作树就地修改、且 HEAD 已核对一致时，才切换回工作树搜索/编辑。
- 之后的设计与实现照常：沿用既有权威判据、fail-closed、按正式门禁流程验证收口。

## Stop conditions
- 已核实 HEAD 与记录中的 release SHA 一致 → 版本未知量闭合，工作树搜索可信。
- 任务目标就是修改当前工作树本身（而非复现/扩展运行代行为）→ 工作树即目标，无需按 release 引用搜。
- 上下文完全没有版本信息、且工作树是唯一可得代码源 → 直接内容搜索即可。

## Verification
- 每条定位回执的路径前缀必须来自与记录一致的引用（ref:path 形式），或附上 HEAD==release SHA 的对照回执。
- 假阴性自查：当搜索报『符号不存在』而任务记录曾逐字引用该符号时，先怀疑版本差，再下『未实现』结论。
- 最终实现/合并的 base 与记录点名的版本一致（合并与审查回执中的 base SHA 应等于记录中的版本）。

## Counterexamples
- 任务就是要在本地工作树上直接改代码：工作树就是要编辑的对象，按 release 引用搜索反而绕远。
- 上下文未点名任何版本，工作树是唯一代码源：没有可对照的权威版本，直接搜即可，不适用本方法。
- 已核实工作树 HEAD 与运行 release 同 SHA：版本判别已闭合，两种搜索等价，无需强制走引用。
- 刻意检索历史版本或快照镜像以比较差异：目标是旧内容本身，不适用『以运行代为准』。
