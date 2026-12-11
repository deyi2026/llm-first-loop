---
method_id: reconcile-resume-step-id-in-branch-commit-ledger-before-pending-sweep-326361d113d8
name: reconcile-resume-step-id-in-branch-commit-ledger-before-pending-sweep
description: 带精确步骤标识（审批单/队列单/合并单号）的续跑指令到来时，第一个未知量是『授权范围内哪些事项尚未执行』。本管线中完成事实有权威持久账本：受管分支 refs/heads/main 的提交主题按惯例内嵌流水线单号（开局命令输出的 ahead 提交主题已可见 sched- 等单号）。因此先用续跑消息中的逐字单号对分支做一次定向提交检索完成消费裁决：命中（合并提交以该单号作 verify_ref/esc）即证明该步骤已完成、无待消费动作，直接转入剩余未知量（如 push 被哪个门禁拒绝：直读门禁脚本原文并机械复核其判据）；未命中才需要队列/收件箱等广域发现。对账必须以分支引用为准，detached 工作树的 ahead 列表会漏计合并提交。
aliases: 提权接续前先查合并提交里用没用掉审批单, 这个单号是不是已经被消费过了, 续跑别先把队列和收件箱翻个遍, grep 提交记录确认单号用过没有, 提交主题里内嵌流水线单号的惯例
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:552:8d40ac42098ceac78915
evidence_refs: learning:learn:d21deef6d3a7
created_at: 2026-12-05T21:24:30.687043+08:00
updated_at: 2026-12-05T21:24:30.687043+08:00
---
## Trigger
续跑/接续消息点名精确流水线步骤标识（审批单/队列单/lane 合并单号），需要判断授权范围内还有哪些事项未执行、该标识对应步骤是否已被消费

## Discriminator
提交账本惯例在动作当时已可见：开局输出的 ahead 提交主题内嵌 sched-50432bfc 等流水线单号，且续跑消息自带逐字单号——一次对 refs/heads/main 的定向提交检索即可裁决消费状态，无需先枚举 170 项队列与 161 项收件箱

## Short path
- 从续跑消息提取逐字单号，把唯一未知量定为『哪些事项尚未执行』
- 用该单号对 refs/heads/main 做一次定向提交检索（log --grep 单号），裁决该步骤已否被消费（本集命中：e0b032b81 合并提交主题内嵌该 esc/queue 单号）
- 命中→确认无待消费动作，转向剩余未知量：比较分支与 origin/main 差集，确定剩余步骤是 push
- 沿最窄证据链核实门禁：直读钩子脚本原文，机械复核其判据（未跟踪回执 json 计数=37 与拒推条款一致）
- 修复或决定超出本授权→写 checkpoint、列出决定项与选项交还授权方，不代选、不重放原命令

## Stop conditions
- 单号对账已裁决：该步骤已消费或确认未消费
- 门禁阻塞判据已用机械计数复核且与脚本原文一致
- 剩余动作需授权方决定且选项已列出，等待裁决

## Verification
- 命中提交中内嵌的单号与续跑消息逐字一致（ESC-20261205-f78e8e7e 出现在 e0b032b81 提交主题）
- 对账基准是分支引用 refs/heads/main 而非 detached 工作树 HEAD：后者按 HEAD 算的 ahead 列表会少计（本集实测 2 vs 6，漏掉合并提交）
- 门禁计数（未跟踪 docs/receipts/*.json=37）与脚本拒推条款吻合，非 json 项与 governance 回执项不触发该条款

## Counterexamples
- 续跑消息无精确单号、只有模糊描述：账本检索无判别力，必须走队列/收件箱等广域发现
- 仓库提交主题没有内嵌流水线单号的惯例：log 检索命不中，先确认完成事实记在哪里再检索
- 完成事实不落 git 账本（纯外部服务动作且无回执/提交记录）：提交检索不适用，需查对应服务的状态接口
- 单号已消费不等于整个授权完成：本集 esc 已用于合并提交但 push 仍未做——对账只裁决被点名的那个步骤，剩余步骤仍需按管线推导
