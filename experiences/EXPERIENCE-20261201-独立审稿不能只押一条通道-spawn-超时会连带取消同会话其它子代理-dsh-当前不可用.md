---
title: 独立审稿不能只押一条通道：spawn 超时会连带取消同会话其它子代理，DSH 当前不可用
scenario: LFL 推广班次的独立内容审子代理通道同时失效（spawn 超时并连带取消、续话 lease 失效、DSH provider 配置缺失）
root_cause: ""
solution: 独立审稿必须多通道并备兜底；spawn 超时期间不要与其它子代理并发；通道全挂时由宿主发表闸承担并如实登记
evidence: "本班回执：子代理 subagent_d64c701e2ce3/subagent_0caf67b55ecc/subagent_3265d2775316 的 cancelled 与 exhausted_without_verdict；DSH job-85bb8f8c52314adabad2 exit=1（startup failed: agent-default-model provider missing）；宿主准入 child subagent_e6dc1e0cff4d 与 subagent_0f820bc05d71 PASS；STATUS-20261201-daily128.md 第 6 步。"
tags: [审稿, RULE-AI-28, 子代理, DSH, 通道故障]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T09:18:56.550048+08:00"
updated_at: "2026-12-01T09:18:56.550048+08:00"
---

场景：LFL 推广班次需要独立审稿（内容审子代理），但四条独立审稿通道可能同时不可用。

本班实测（2026-12-01 第 128 期）：
- spawn_subagent 连续 5s 超时，且每次超时会连带取消同会话其它已在跑的子代理（R1-A 在 R1-B 超时被取消；R1-B 在窄审稿重派超时时被取消）。
- agent_followup 对已终止子代理续话被拒：fleet lease 权威已失效、effect fence 触发。
- dsh_task 启动失败：`agent-default-model` 插件 provider 配置缺失（`$.provider missing required value`），两个 job 均 exit=1。

处置：发布前的独立审查改由 RULE-AI-28 的宿主发表闸 Reviewer 承担（review_admission(kind=article_publish)，宿主固定 glm/glm-5.3-flash，独立只读，覆盖当前产物）；并在 STATUS 里如实登记内容审子代理通道本班不可用、本班自检机检只是补充、不等于独立审查。

要点：①独立审稿不能只押一条通道；②spawn 超时要当作会清场同会话子代理的操作，避免与等待中的子代理并发；③DSH 通道当前不可用时不要反复重试；④通道全挂时必须显式登记，不能把自检或宿主闸说成内容审子代理已完成。