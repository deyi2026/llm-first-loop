---
method_id: upstream-merge-state-check-before-local-gate-or-child-rerun-on-handoff-c-98922da41b29
name: upstream-merge-state-check-before-local-gate-or-child-rerun-on-handoff-closure
description: 前任 owner 负责交付链（独审门禁→push→merge→CI）且明令避免重复独审/开发的收口任务中，首个 ref 查询若已显示目标分支在共享远端等于目标 SHA，即 push 腿已完成；剩余唯一未知量是『上游是否已 merge 且 CI 绿』，一次 PR 状态查询向系统 of record 裁决。merged 绿且检查覆盖与所需证据 scope 等价时，整条链已闭环，任务坍缩为逐项状态汇报+缺口清单：不再提交本地静态门、不 spawn 真跑子代理。本集反向成本：静态门被 no_delta 拒、spawn 子代理审计写 EPERM 死、120s 等待全为冗余，而 PR 已 merged+8 绿的权威证据本在一查之遥。
aliases: 分支已经推上去了还用不用重跑门禁, 收口前先看PR合没合并, 交接任务别重复跑CI验证, origin已有提交先查合并状态再动手, 上游已合并绿了就直接汇报别再spawn验证
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8749:f4bc10fe5172050bdecd
evidence_refs: learning:learn:fc9f4ead92a2
created_at: 2026-11-29T09:01:45.122224+08:00
updated_at: 2026-11-29T09:01:45.122224+08:00
---
## Trigger
交接/收口类任务：交付链（独审→push→merge→CI）按指令归前任 owner 完成、明令避免重复独审/开发，且首个 ref/commit 查询回执已显示共享远端分支（origin/<branch>）指向目标 SHA。

## Discriminator
origin ref 已等于目标 SHA＝push 腿已被 owner 完成，剩余未知量只有上游 merge/CI 状态，一次按分支 head 查 PR 即可裁决（该事实在第 1 步回执就已可见）。在拿到裁决前提交本地静态门或 spawn 真跑子代理，是对已存在证据的重复生产——本集静态门被 no_delta 按设计拒绝、spawn 子代理因审计写 EPERM 失败并白耗 120s 等待。

## Short path
- 核验候选对象存在性与 refs 指向 → 未知量：目标 SHA 在哪；读到 origin/<branch>=目标 SHA 即转入上游完成度检查
- 按分支 head 查 PR 状态（上游系统 of record）→ 未知量：owner 是否已完成 merge
- 读 merge commit 与 CI checks → 未知量：双 parent 是否精确、检查是否绿、覆盖范围是否与所需证据 scope 等价；等价则链路闭环
- 对既有独审资格做一次 status/ownership 查询 → 未知量：资格能否由本会话复用；确定性命名拒绝即记为缺口，不复活、不换通道考据
- 只读核对 lane/审计记录现状 → 未知量：交接面是否完好；完好则列为 owner 收口项
- 按指令逐项输出完成+缺口汇报并停止，不提交任何本地门、不 spawn 验证子代理

## Stop conditions
- 上游 PR 已 MERGED 且 CI 绿、检查覆盖与所需证据 scope 等价 → 任务坍缩为状态汇报，立即停止一切本地重跑/复验/spawn
- 上游未 merge、CI 红或 origin ref 为旧 SHA → 上游检查裁决不了完成度，如实报告确切缺口并交回指名 owner/协调入口，不自行代跑（除非指令明确授权本会话执行）
- PR 绿但覆盖与所需 scope 不等价（如远端缺 WebUI build/serial 补跑）→ 只承认远端实际覆盖部分，差量显式列为遗留项后停止，不得宣称全量 PASS

## Verification
- merge commit 的 parent 集精确含基线 SHA 与目标 SHA（如双 parent 一致）
- CI checks 数量与零失败结果与所需证据 scope 逐项对齐，不等价处显式列为差量
- 汇报中每条『已完成』结论都绑定可独立复查的远端证据（PR 号、merge SHA、checks 结果），缺口项如实标注不假造

## Counterexamples
- origin/<branch> 指向旧 SHA（push 尚未发生）：上游完成度检查裁决不了任何事，方法不适用，走缺口报告或真实执行链
- 全新开发任务（非前任交付收口）：目标变更尚不存在于远端，必须真实跑门禁后再 push；『查上游即停』会跳过必要工作
- 上游 CI 与本地门禁覆盖不等价：merged-green 只证明远端跑过的部分，不能借它签发覆盖差量的全量 PASS
- 指令本身要求本会话执行链路（无『避免重复』条款、无在途 owner）：上游是目标而非已完成事实，仍需本地产出证据
