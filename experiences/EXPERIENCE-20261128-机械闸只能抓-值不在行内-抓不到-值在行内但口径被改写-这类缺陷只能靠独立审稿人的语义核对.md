---
title: 机械闸只能抓「值不在行内」，抓不到「值在行内但口径被改写」——这类缺陷只能靠独立审稿人的语义核对
scenario: LFL 推广第 120 期的审稿收敛过程：R5 台账逐行核对（249 行全部回到论文纯文本或仓库文件核对 token 是否真在行内）本班全部 PASS，但独立审稿人仍抓到 4 条 P2a——Table 5/6/7 三处漏抄论文表注的样本与聚合限定（15/16 个任务、三个延长任务的中位、仅 GPT-5.6 Sol 延长运行）、重跑变异读数出自 GPT-5.6 Sol 的 ProgramBench 随机任务却被外推到跨代次跨基准的「1 到 5 个点」、以及一处图内口径错挂。这些数字本身都对、也都在台账里，只是挂错了口径。
root_cause: ""
solution: ① 把「值级覆盖」与「口径归属」分成两道闸：机械闸只保证每个数字都有出处、每个出处行里真含该数字；口径归属（哪个基准/代次/任务集/聚合方式）必须靠独立审稿人逐条语义核对。② 审稿清单里显式写「转述论文表格读数时必须连表注的样本与聚合限定一起转述」这一条，而不是只问「数字对不对」。③ 审稿人提出口径问题后，改法要落到正文、图内文案、图注 alt 与台账说明四处，不能只改正文。④ 窄复审（R2）要附「事实类全量清单兜底」，否则窄审只覆盖 diff 会漏掉同段里仍未修的口径问题。
evidence: docs/promotion/STATUS-20261128-daily120.md（第 4/6 步）；receipts/d120research/r5_audit_d120.json（n_missing=0、n_mismatch=0 仍漏 4 条 P2a）；审稿回执 subagent_a26160f79d8d（R1 REVISE 6 条）、subagent_28bf0cf3d461（R2 PASS，遗留 4 条 P2b）
tags: [推广, 审稿, R5, 口径归属, 机械闸局限]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T13:57:31.975287+08:00"
updated_at: "2026-11-28T13:57:31.975287+08:00"
---