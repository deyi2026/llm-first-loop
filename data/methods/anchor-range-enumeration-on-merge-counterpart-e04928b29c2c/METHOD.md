---
method_id: anchor-range-enumeration-on-merge-counterpart-e04928b29c2c
name: anchor-range-enumeration-on-merge-counterpart
description: 任务同时钉死多根指针（本地 main 头、远端 main、同步分支头）且定义了一个明确比较（把本地 main 并入既有分支、核『唯一独有提交/精确路径数』）时，区间枚举的 base 必须取任务定义的被比较方（被合并的 main 头），而不是随手取另一根已核实指针。第一次 `A..B` 枚举若输出混入已知在对方一侧的提交/路径，就是 base 选错的现场信号：换锚点做一次定点重算，而不是人工过滤噪声。枚举结果与任务书钉死的期望值逐字对上后，才进入合并与门禁。
aliases: git log 区间起点用哪个提交, 算分支独有提交别选错基准, 同步分支比 main 多了哪些提交怎么算, 合并前先对基准再数提交, 枚举出对方已有的提交说明 base 选错
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2552:cb398e5dd08bddccfd06
evidence_refs: learning:learn:25a9265995bc
created_at: 2026-12-19T07:22:42.986308+08:00
updated_at: 2026-12-19T07:22:42.986308+08:00
---
## Trigger
任务书同时钉死多根指针（本地 main 头、远端 main、目标分支头）并要求把其中一根接入另一根，或核实『唯一独有提交/精确路径范围』——需要做 commit/path 区间枚举的场景。

## Discriminator
进入枚举之前，比较对象（被合并方本地 main 头）的 SHA 已在任务书中给出并经一次定点读逐字核实——区间 base 由任务定义的比较关系唯一决定。当时已具备该事实，第一次枚举却以另一根已核指针（远端 main）为 base，输出 11 条中 10 条是已知已并入本地 main 的提交，随后只能换 base 重跑同一类命令。

## Short path
- 每根钉死指针各用一次定点读核实并逐字比对（git log -1 main；git ls-remote 取远端两值），不重复换参数重查同一指针
- 先定谁是比较对象：本任务是被并入分支的本地 main 头，`git log <本地main>..<分支>` 一次即得独有提交；`git diff --name-only <远端main>..<本地main>` 一次即得路径范围
- 若枚举输出出现已知在对方一侧的条目，判为 base 选错，直接换锚点重算一次，不逐条人工甄别
- 用 merge-base 确认 counterpart 是分支祖先（预期快进），再在干净工作树合并并跑官方校验器
- changed_paths 与独有提交数同任务书钉死值逐字一致后，走单次准入→受管推送→ls-remote 复核

## Stop conditions
- 独有提交/路径枚举结果与任务书钉死期望逐字一致（本集：独有提交=1 个清单提交、changed_paths=54）
- 推送回执为普通快进且 ls-remote 显示新 head、main 未变动

## Verification
- merge-base 确认被合并 head 是分支祖先，快进预期成立
- 官方校验器 PASS 且 changed_paths 数与钉死值相等
- ls-remote 复核两指针终值与预期一致

## Counterexamples
- 问题本身就是『分支相对远端 main 多了什么』（预估 PR diff、验证分支是远端 main 的超集）：此时远端 main 才是正确 base，本方法不适用
- 被比较方指针未钉死或已与远端分叉/落后：先用 fetch/merge-base 裁决权威 base 再枚举，否则对陈旧本地 pin 求独有集会漏掉远端独有提交
- 单指针等值问题（HEAD 是否等于某 SHA）：定点读一次即可，不涉及区间枚举
