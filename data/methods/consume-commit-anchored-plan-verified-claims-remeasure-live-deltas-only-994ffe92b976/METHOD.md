---
method_id: consume-commit-anchored-plan-verified-claims-remeasure-live-deltas-only-994ffe92b976
name: consume-commit-anchored-plan-verified-claims-remeasure-live-deltas-only
description: 执行一份自带验证锚点的方案/收口文档（自报 basis commit、数据时点、已只读核对的文件清单与修正项）时，先取一次 live 锚点回执（HEAD commit + coordination 快照）与文档比对；一致则文档已验证断言（可见口径、账本路径、状态机语义、逐项处置）按已核证据直接采信，不重扫源码重推导。只对锚点时点后可能漂移的面补测：他会话新增 Goal、活跃 lane 等协调/账本增量，并逐项解释计数差。文档未覆盖的单点缺口做定点查找即停。用户点名例外项在批量变更前裁决并落成承接结构。区别于『已读文件的有界重读』：这里根本不发起重读。
aliases: 方案已经拷问过还要不要再读源码, 锚点比对通过直接采信文档结论, 只补测数据漂移不重推导口径, 执行前核对文档基线commit, 增量对账代替全库重扫
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:516:471e440307cbe02e6da7
evidence_refs: learning:learn:641fab066faf
created_at: 2026-12-20T00:48:30.923874+08:00
updated_at: 2026-12-20T00:48:30.923874+08:00
---
## Trigger
接到『按已批准方案执行』类指令；方案文档自带验证锚点（basis commit、数据时点、已核对文件与修正清单）；目标就是当前工作区；随后 git 回执确认 live HEAD 与文档 basis commit 相同。

## Discriminator
探索开始前已可见的三件事实：(1) 文档头部自报验证基础——basis commit『未变』、数据时点、与投影同源的可见口径、账本数据路径、已逐文件只读核对并修正的清单；(2) pwd+git rev-parse 回执的 live HEAD 恰为该 commit；(3) coordination_status 快照已列出锚点时点后的他写增量。三者齐备 ⇒ 重读展示/会话层源码不产生新信息，唯一剩余未知量是『锚点之后漂移了什么』。

## Short path
- 读方案全文，摘出自报锚点与已验证断言清单（口径、账本路径、状态机语义、逐项处置）
- 一次锚点核对：pwd/git rev-parse + coordination_status，比对 live HEAD 与 basis commit、盘点锚点后的他写增量
- 锚点一致 → 文档断言按已核证据采信；只补测漂移面（新增 Goal、活跃 lane），对计数差逐项归因
- 文档确无覆盖的单点缺口（如未具名的 lane 文件路径）才定点查找，查到即停
- 用户点名的例外项先于批量变更裁决，例外落成承接 Goal/Task，其余保持文档处置
- 可写面先落地（承接结构、含 SHA256 manifest 的 Phase 0 备份）；门禁内批量写显式延后为受管脚本+dry-run

## Stop conditions
- 锚点比对通过，且实测计数与文档口径的每处差异均有已解释的增量来源
- 用户条件项（点名保留检查）全部裁决并落账，无剩余探索未知量
- 承接结构与备份回执在手，剩余动作均为显式延后的门禁内迁移

## Verification
- 备份 manifest 的 SHA256 与实测计数可从『文档口径+已解释增量』完整推导（如 active 62→65 由他会话新建+本次新建解释）
- 每个承接 Task 绑定源 Task ID 且 evidence_required；旧 Goal 零状态改动可由账本 receipts 证明
- 后续若把某条『已验证』断言用于门禁级动作，在 dry-run 中用真实校验器复核该条

## Counterexamples
- 方案断言本身正被质疑或文档无 commit/时点锚点：属裁决场景，必须走定义面逐条核对，不得把未验证断言当证据采信
- live HEAD ≠ 文档 basis commit，或锚点时段内受治理账本出现未解释他写：相关断言视为过期，需重核被改面
- 任务目标就是修改该机制本身（如实现 wake、改状态机）：读源码是任务本体，不是重推导
- 所需事实文档根本没有（如某文件名未具名）：仅对该缺口定点补查，仍不应扩散成全树 find/grep sweep
