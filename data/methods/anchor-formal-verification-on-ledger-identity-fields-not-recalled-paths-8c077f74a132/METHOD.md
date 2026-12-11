---
method_id: anchor-formal-verification-on-ledger-identity-fields-not-recalled-paths-8c077f74a132
name: anchor-formal-verification-on-ledger-identity-fields-not-recalled-paths
description: 多轮会话续跑受门禁/账本约束的正式核验（lane 独审、R9 full_test 准入、发布绑定检查）时，worktree 路径、branch、head sha 等身份字段必须一次读取自拥有它们的权威记录（lane 账本行），再逐字用作后续全部 git/身份读的锚点。禁止把一批读取锚在上轮记忆的路径/命名上：锚点失败会级联成多条 fatal/ENOENT 加整轮重测；本集猜测路径产生 6 条 fatal: cannot change to，而账本读一步就给出真实 worktree。存在性探针（test -d）仅在权威记录不可得时作机械兜底。Why shorter：一次权威读同时供给全部身份未知量，把『猜→失败→找路径→重做』压成单一路径。
aliases: worktree 路径不存在, fatal cannot change to, 核验锚点路径从哪来, lane 账本提供 worktree 路径, 多轮任务续跑用错路径, 身份字段以权威记录为准
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7009:14758328eec1d88e8cd1
evidence_refs: learning:learn:4b0a19029fca
created_at: 2026-12-07T20:46:20.404579+08:00
updated_at: 2026-12-07T20:46:20.404579+08:00
---
## Trigger
正式门禁/账本绑定的核验任务在多轮会话中续跑，而即将作为读取锚点的身份字段（worktree 路径、branch、head sha）当前会话没有回执背书，只来自记忆或前几轮输出。

## Discriminator
当时已存在且可读的权威 lane 账本行含有 worktree 字段——正式流程本身按 lane 绑定，账本必然拥有这些身份字段；凡不逐字取自它的路径均为未验证值。该事实在猜路径之前即在手（下一步读账本一步取得，证明其单读可达），足以把『哪些路径可信』从任意猜测缩成账本逐字值。

## Short path
- 先花一次读取得 lane 账本行，拿到权威 worktree/branch/base/head 值。
- 用账本 worktree 逐字作 $W，一次跑身份束（HEAD/tree/status/untracked/branch ref/main 与 merge-base/diff 字节与路径数）。
- 将实测值与用户声称的冻结身份（head/tree）逐项比对；全部吻合才调用 merge_review_start(plan)→start。
- 以同一账本身份准备并提交 R9 正式准入（review_admission full_test），期间不再做任何猜路径式发现。

## Stop conditions
- 账本锚点下实测身份（HEAD/tree/clean/branch ref/base）与声称值全部吻合 → 停止发现，进入正式门禁调用。
- 账本行缺失或读不到 → 允许且仅允许一次存在性探针证伪记忆路径；仍失败即停并询问，不猜测第二个名字。
- 任一实测字段与账本或声称值矛盾 → 作为阻断事实当场上报差异，不继续用任一侧取值推进。

## Verification
- trace 中锚点路径零 fatal: cannot change to / ENOENT；每条身份读取所用目录等于账本 worktree 字段。
- 身份束各值与账本及用户声称逐项一致（head sha、tree sha、status 行数 0、untracked 0、branch ref==HEAD、main==base、diff 字节/路径数）。

## Counterexamples
- 权威路径/值已在当前任务消息逐字给出，或同会话回执已按 sha 绑定（如本集用户给出的归档目录 data/backups/lfl-v13-…-preserved-…）——直接使用，再读账本不改变任何未知量，属纯开销。
- 非正式绑定的临时探索：对记忆路径先跑一条 test -d 即可证伪，比读账本更便宜；不应机械要求先读权威记录。
- 权威记录属其他 Owner 或其读通道不可用（租约内账本在可读面之外）——此时以单次存在性探针兜底，且始终禁止对未验证锚点做成批读取。
