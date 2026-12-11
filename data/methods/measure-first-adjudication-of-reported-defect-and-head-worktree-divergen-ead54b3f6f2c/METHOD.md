---
method_id: measure-first-adjudication-of-reported-defect-and-head-worktree-divergen-ead54b3f6f2c
name: measure-first-adjudication-of-reported-defect-and-head-worktree-divergence
description: 协作消息点名缺陷或要求裁决“已提交增量 vs 工作树回退”时，以本地可验证证据而非消息叙述为准：引用的 blob SHA 先一次 cat-file 验证，不可解析即作废并改用实测 blob；点名的闸/扫描命中先按规则真实词法精确复现，复现失败给零改动裁决并附穷尽反证（逐 blob 历史、全部权威 worktree、--range 实测），不代改他 lane 产物；分叉去留用物化实跑裁决——把 HEAD 版本物化后对当前 src 实跑，恢复版 RED（失败归因于增量断言）= 有意且必需的回退，核实旧语义已由后继测试覆盖后保持零改动；GREEN = 候选漏增量，恢复并跑局部回归。裁决后冻结双方 blob SHA 与实测 exit code 写回执。
aliases: 工作树比HEAD少了提交是有意还是漏了, 恢复旧版测试先物化实跑会不会打红, 统筹消息里的blob SHA查不到怎么办, red green裁决增量去留, 扫描命中复现不了先零改动裁决
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:2936:4d6cf84ece540bfda97c
evidence_refs: learning:learn:f7af073256e5
created_at: 2026-12-05T16:00:08.670456+08:00
updated_at: 2026-12-05T16:00:08.670456+08:00
---
## Trigger
收到统筹/协作消息：点名某文件存在闸命中或缺陷（常附可能失效的 blob SHA/行号），并/或要求裁决 lane HEAD 的已提交增量相对工作树（=main/旧版）是有意回退还是漏提交；需在不破坏当前行为的前提下决定修复/零改动/恢复增量。

## Discriminator
当时即可取得的三类事实：(1) 引用 SHA 在本地 object store 的一次 cat-file 可解析性；(2) 三方实测 blob（HEAD:path / main:path / hash-object 工作树）确定的分叉形态，以及点名词法按规则真实语义是否真能命中；(3) 被裁断版本对当前依赖树的可执行行为（通过/失败）——这是把“有意回退 vs 漏增量”二元收敛的决定性事实，比历史叙事和引用标识符都窄。

## Short path
- 对消息引用的每个 blob SHA 做一次 git cat-file -t：不可解析即作废该引用、改用本地实测，不做跨 clone 猎取
- 实测三方 blob：git rev-parse HEAD:<path>、main:<path>、git hash-object 工作树文件，确定分叉形态（工作树=main=旧版，还是含未提交新改动）
- 缺陷/命中分支：按被点名规则的实际词法逐条核对（如 /Users/ 后是否跟真实用户名段、是否仅注释示例字符串），精确复现；复现失败 → 零改动裁决 + 穷尽反证（rev-list 逐 blob、全部 worktree 同版本、--range 实测 exit 0）
- 分叉分支：读 main..HEAD 该文件 diff 明确增量新增了什么断言，然后把 HEAD 版本物化到临时文件，对当前 src 同环境实跑目标测试，并以当前版本作对照
- RED 且失败归因于增量断言 → 有意且必需的回退：保持零改动，仅核实旧断言语义已由后继测试覆盖（点名文件与断言数）；GREEN → 候选漏增量：恢复增量并跑局部回归
- 冻结双方 blob SHA、实测 exit code、覆盖证据与零改动反证，写回执并停止

## Stop conditions
- RED/GREEN 双向实测完成且语义覆盖确认 → 立即冻结回执，不为“保险”而恢复已被实测会打红的增量
- 点名缺陷经规则词法逐条核对后无法在本 lane 复现 → 零改动 + 反证入回执，不扩大改动面、不代改其它 lane 的临时版本
- 引用 SHA 一次校验即定存在性；本地 object store 已否证后不再寻找该对象

## Verification
- 回执保存两份同环境运行的 exit code 与断言失败原文：HEAD 物化版（RED）与当前版本（GREEN）
- 确认被弃断言的语义由哪些后继测试覆盖（点名文件、断言计数）
- 零改动裁决须附穷尽反证：逐 blob 历史、全部权威 worktree 的 blob 一致性、闸 --staged/--range 实测结果
- 回执记录分叉双方 blob SHA 与被点名词法的逐条核对结论

## Counterexamples
- 工作树相对 HEAD 的差异是未提交新改动（worktree blob 既≠HEAD 也≠main）→ 不是回退意图问题，走未提交工作盘点/提交卫生；物化 HEAD 版本无意义
- 引用的 SHA 本地可解析且与实测一致 → 不作废引用，直接进入物化实跑，无需排查引用来源
- 测试 flaky 或强依赖环境（同版本重复运行结果不稳）→ RED 不能裁断回退意图，先固定环境或改用确定性断言
- 物化版 RED 的失败归因与增量语义无关（缺依赖、路径问题等）→ 先归因再裁决，只有断言级失败才支持“有意回退”
- 点名的命中属于其它 lane 在组合树中的临时版本且本 repo 权威 blob 无此内容 → 属该 lane 事务，本 lane 不代改，回执请求原始命中输出以归位
