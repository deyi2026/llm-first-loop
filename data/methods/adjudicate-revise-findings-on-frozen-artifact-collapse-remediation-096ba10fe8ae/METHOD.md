---
method_id: adjudicate-revise-findings-on-frozen-artifact-collapse-remediation-096ba10fe8ae
name: adjudicate-revise-findings-on-frozen-artifact-collapse-remediation
description: 批次/准入类受管审查返回 REVISE 且列出具体 findings 时，不要把 REVISE 当纯 verdict 直接开修，也不要原样重投：每条 finding 都是关于冻结工件可观察状态的可检验断言，先在与回执冻结身份一致的工件上用只读命令逐条复测。'不存在'类断言要查全文件而非 diff——审查证据面是 diff hunk，hunk 外的既有内容是 reviewer 系统性盲区，驳回时须同时给出工件直接证据与盲区成因；'矛盾'类断言给出两处互斥原文。再用裁决模式坍缩选项：全部驳回才可 counter_review；任一属实则指纹绑定使字节不变重投必然复现同 findings，唯一路径是修复→推进→全量重审。残余未实测面如实声明。
aliases: 审查打回的意见是误报还是真缺陷, REVISE 后该修还是该申诉, reviewer 说缺少某配置但文件里实际存在, diff 里看不见的行被审查点名, 原样重投会不会还挂同一批问题, 逐条复测 findings 再定修复方案
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:676bf20e-173b-4c50-ba6d-c2ed05374531:2535:670f44a798e3b6f83620
evidence_refs: learning:learn:af9532a6181c
created_at: 2026-12-17T22:16:23.327022+08:00
updated_at: 2026-12-17T22:16:23.327022+08:00
---
## Trigger
受管审查（git_push 批次准入等）返回 REVISE、回执/审查报告列出带分级的具体 findings（引用文件、行、断言），被审工件（冻结 head 的干净 worktree、落盘回执文档）本地可读，需在 counter_review / 原样重投 / 修复后重审之间选路。

## Discriminator
三点在当时已知即可收窄搜索空间：一、findings 是可本地复测的具体状态断言（'rescue 否定行不存在'可对全文件 grep、'回执两行矛盾'可直接对照原文）；二、reviewer 的证据面是 diff hunk，'不存在'类断言对 hunk 外既有内容系统性不可靠；三、审查合同（完整工具描述/回执注记）写明 counter_review 需全部 findings 被驳回、资格按工件指纹（candidate_sha256）受理——字节不变重投必然复现已确认 findings。另须核对被测工件 sha 与回执冻结身份一致（cwd 可能已 detach 到另一血缘）。

## Short path
- 从 REVISE 回执与 review_report_path 逐条摘出 findings 及其引用的工件位置（文件/行/断言），不触发任何受保护动作
- 核对被测 worktree/sha 与回执冻结身份一致后，在冻结 head 上只读复测每条：'不存在'类查全文件（git show/grep/check-ignore 类机械命令）而非 diff；'矛盾'类直接对照两处原文；同时跑 diff hunk 覆盖检查，解释 reviewer 为何误判
- 落裁决表：每条标 驳回/属实 + 证据（行号、退出码、互斥原文）+ 残余未实测面（如未在干净 worktree 做真实 git add 行为验证）
- 按合同坍缩选项：全驳回→counter_review 才可行；任一属实→收敛为最小修复（文件+行+新文案），并按'资格键绑定 head'合同预期：修复推进会使全部批次资格作废、需全量重审，把该成本计入路径而非当作意外
- 报告裁决与最小修复文案；修复所需新授权向用户明确要一句，不借 resume 的旧授权执行任何变更

## Stop conditions
- 每条 finding 都有只读证据支撑的裁决（驳回或属实），无'待定'残留
- 修复路径已具名到文件+行+具体文案，且所需新授权已向用户明确声明本 resume 不含

## Verification
- 驳回类裁决必须同时给出：工件与断言不符的直接证据 + reviewer 盲区成因（diff hunk 未覆盖该内容）；缺一不可
- 属实类裁决必须给出两处互斥原文引用
- 路径坍缩逐条对合同：counter_review 全驳回门槛、指纹受理条款、资格键是否含 head/推进即作废
- 复测前核对被测工件 sha/分支与回执冻结身份一致，不在当前 cwd 所在血缘上复测

## Counterexamples
- finding 依赖冻结环境内的运行时行为（测试执行结果、外部服务状态），本地只读无法复现——只能读 review_report_path 复核其证据，不得自行驳回
- 工件不可本地读取（仅经 Host 接口），或复测需受保护动作（写冻结 worktree、git add/push）——先找只读等价姿势，找不到就不套用本方法
- 回执 findings 为空、或只剩不可驳回的 P0——裁决坍缩退化，直接按合同修
- 审查合同没有 counter_review/重投选项——'全驳回才可申诉'的前提不成立，坍缩逻辑退化为'属实即修'
