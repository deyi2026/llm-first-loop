---
method_id: prelaunch-lane-base-triple-check-hold-on-deterministic-gate-rejection-67ddb9879b7d
name: prelaunch-lane-base-triple-check-hold-on-deterministic-gate-rejection
description: 收口任务收到『凭证齐全、复用成立即启动门禁（merge_review_start/verify_receipt）』的交接时，发起前先用各一条定点读把门合同的确定性前提核完：①基线三指针 refs/heads/main==origin/main==lane.base（lane 账本+一次 ls-remote 即得）；②在手凭证的 kind/approved_base/consumed 绑定（无本回合回执的绑定字段标注为交接断言）。任一确定失配（如 lane.base 落后远端 main N 提交、凭证为已消费 push 类）即判 HOLD：报精确失配值与必拒码，附各通道最小增量路径及各自前提，交人工裁决；不发起必拒门禁、不改写 lane.base 冒充对齐、不拿推送审查冒充合并凭证、不自动补审/重跑/越权合并。
aliases: 本地远端 lane 三个指针一致才提交审查, 旧推送审查凭证不能当合并凭证用, 发起门禁前先判断会不会必拒, 基线落后十几个提交怎么收口, 别为过审把 lane 基线改写成 main
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:2035:672d649153fbec74b580
evidence_refs: learning:learn:9f107a74058f
created_at: 2026-11-30T00:34:20.209485+08:00
updated_at: 2026-11-30T00:34:20.209485+08:00
---
## Trigger
收口/合并交接宣称凭证齐全并授权『复用成立才启动门禁流程』，且该门合同含本地确定性前提（lane.base 与 main 指针等式）；lane 账本与远端 ref 各一条定点读即可核完，且尚未发起任何门禁

## Discriminator
lane 账本 base_main_sha 与 ls-remote origin/main（及本机 refs/heads/main）是否构成门合同要求的三指针等式，加上在手凭证的 kind/approved_base/consumed 绑定；任一失配意味着必拒码（如 lane_base_or_head_stale）在发起前就已确定

## Short path
- 一轮定点探针拿齐判定输入：ls-remote(main/lane分支/PR head) + 按 lane_id 读 lane 账本（base_main_sha、worktree、owner、status）
- 比对三指针等式 refs/heads/main==origin/main==lane.base；对手中凭证按 kind/approved_base/consumed 分类判定能否精确复用
- 任一确定性失配→不启动门禁：报出精确失配值（两个 sha、ahead/behind 计数）与必拒码，判 HOLD
- 列各通道最小路径并先验各自前提：基线对齐+新独审；远端直接合并（PR MERGEABLE+CI 全绿+merge ref 已由远端权威计算）；队列通道仅 base 新鲜时可行——推荐但等待裁决，不擅自切换已授权通道
- 仅当三指针全等且存在未消费的合并类凭证时，才启动 merge_review_start 并申请 verify_receipt

## Stop conditions
- HOLD 判定已交付且含精确失配值、必拒码与各通道最小路径，等待人工裁决
- 三指针全等且合并类未消费凭证在握→转入正常门禁流程
- 用户裁决改走某通道后按该通道前提执行并记账

## Verification
- 每个失配值引自本回合工具回执（账本定点读、ls-remote、merge-base ahead/behind），凭证绑定字段若无本回合回执须标注为交接断言而非实测
- 推荐路径的每个前提各绑一条回执：PR state/check rollup、refs/pull/N/merge 指针、R9 exit 文件绑定候选 sha 与退出码
- 确认未发生 base 改写、重复 reviewer、R9 重跑或未经签发的 merge/部署

## Counterexamples
- 三指针全等且凭证为未消费合并类→不该 HOLD，直接发起门禁
- 目标通道门禁全在远端（如 GitHub 保护合并）、lane 漂移对该通道属 off-path→不做本地基线诊断或修复，直接沿远端门禁走（与 gate-set-enumerated-remote-skip-off-path-local-repair 的适用域区分：本方法只管被授权通道自身含本地前提的情形）
- 交接已附新鲜权威回执证明三指针与凭证绑定→不重复探测，直接裁决复用成立与否
