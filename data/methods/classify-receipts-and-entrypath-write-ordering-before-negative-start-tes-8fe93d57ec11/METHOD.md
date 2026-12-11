---
method_id: classify-receipts-and-entrypath-write-ordering-before-negative-start-tes-8fe93d57ec11
name: classify-receipts-and-entrypath-write-ordering-before-negative-start-test
description: 要实跑一个可能波及共享/生产状态的负向验证（如验证启动闸拒绝错误 cwd）前，先做两个源码级裁决：①在证据库中检索具名拒绝码，只有带拒绝标签的真实启动回执才算可复用反例——源码/单测/文档命中不算，dry-run 输出也不算（其入口路径在闸之前提前 return，根本没走到被测机制）；②读入口路径源码确定『写点 vs 闸 vs 提前返回』的次序：若受管 launcher 在闸之前就写 manifest，改用直连被闸入口，且仍用全新隔离根+独立 DATA_DIR/env/port，跑前对全部共享 manifest 取 SHA256。有界后台实跑到终态，仅当『具名拒绝标签+预期退出码+指纹逐字节不变+隔离根零写入』全成立才收证。推论：把某次写入归因给某入口路径的前提是该路径代码会在返回前经过写点，提前返回路径（dry-run）不可能是写入原因，应按 pid/started_at 归因给真实启动。
aliases: dry-run输出不算证据, 负向测试隔离目录, 怕污染生产不敢实跑验证, 错误cwd启动拒绝验证, manifest被覆盖谁写的, 零副作用真实启动反例
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:1909:5bf875a17632eb934a0a
evidence_refs: learning:learn:719191828eb8
created_at: 2026-12-05T12:51:31.555623+08:00
updated_at: 2026-12-05T12:51:31.555623+08:00
---
## Trigger
任务要求用真实执行验证某守卫/闸正确拒绝一个坏输入（如错误 cwd 启动、非法状态写入），但真实执行可能触碰共享或生产状态，且任务同时给出『已有等价回执则复用、勿重复测试』的约束。

## Discriminator
当时已知两件事：①证据目录与全库检索中不存在带具名拒绝标签（STARTUP_ISOLATION_DENIED / cwd_not_runtime_root）的真实启动回执，只有代码/单测/文档命中与 neg_n1_wrong_cwd_dryrun.out 这类 dry-run 产物——而任务输入已明确 dry-run 入口在 launch.py 提前 return、不经过 web 闸，故它不能充当等价反例；②入口路径源码次序：launcher 路径在 runpy 服务模块之前已写 manifest，直连入口（python -m llm_loop.web）的拒绝发生在任何写入/engine 初始化之前——这决定了必须换入口并加隔离根。

## Short path
- 先按具名拒绝码检索证据库：命中若是源码/单测/文档，或在闸之前提前返回的入口产物（dry-run 输出），一律不算真实回执；若存在带拒绝标签的真实回执则直接复用、结束。
- 读被测闸与各候选入口路径源码，记下 deny 标签名和每条路径『写点/闸/提前返回』的次序。
- 选入口：launcher 路径若先写后闸，改用直连被闸入口；无论哪条，都新建全新隔离根，独立 DATA_DIR/env/HOME/port，与被测树和生产零共享。
- 跑前对触手可及的全部共享 manifest（被测树+生产五份）做 SHA256 前置指纹。
- 用有界后台作业实跑坏输入（如错 cwd）至终态，保留完整输出与退出码。
- 验收：输出含具名拒绝标签、预期退出码、指纹逐字节不变、隔离数据目录仍为空、无端口监听、无残留进程，全成立才写回执；否则按污染事故处理。

## Stop conditions
- 证据库中已有带具名拒绝标签的可信真实回执（等价反例）→ 复用，不实跑。
- 实跑被正确拒绝：具名拒绝标签+预期退出码，且指纹/零写入验证通过 → 完成。
- 实跑未被拒绝，或任一共享指纹发生变化 → 立即停止其余动作，按『闸失效或意外写入』事故排查。

## Verification
- 输出中正面匹配到具名拒绝标签（如 STARTUP_ISOLATION_DENIED / cwd_not_runtime_root），不能只看非零退出码。
- 所有共享 manifest 的 SHA256 跑前跑后逐字节一致（含被测树与生产）。
- 探针根的数据目录无新增文件（无 manifest、无 runtime/ 子目录），探针端口无监听，无残留进程。

## Counterexamples
- 证据库已有带具名拒绝标签的真实回执 → 按任务指令直接复用，不得再实跑。
- 守卫在服务端守护进程内、CLI 只发请求 → CLI 源码的写点次序证明不了服务端安全，应改分析服务端路径或默认全隔离，不得宣称零写入。
- 所读次序的源码树与实际要运行运行的树不一致（不同版本/即将重建）→ 次序事实作废，直接上最保守隔离。
- 全新一次性沙箱、周围无任何共享状态 → 无需完整指纹仪式，直接跑即可，方法不适用。
