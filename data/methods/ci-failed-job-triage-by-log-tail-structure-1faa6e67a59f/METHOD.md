---
method_id: ci-failed-job-triage-by-log-tail-structure-1faa6e67a59f
name: ci-failed-job-triage-by-log-tail-structure
description: CI run/job 级失败且失败步骤日志可得时，第一未知量不是『哪条测试挂了』或『是否超时』，而是『失败步骤的进程有没有跑完』。对已下载日志做一次尾部读取＋一次终态/终止签名检索即可定性：尾部仍是进行中标记（pytest 进度点阵、无 FAILED/ERROR、无 summary）并含平台终止行（runner shutdown signal）＝基础设施中断，直接 rerun --failed，不读 workflow/门禁脚本源码、不改代码；尾部有 FAILED/ERROR＋summary＝真实回归，转常规失败分诊。日志拿不到（conclusion=null / log not found / 无产物）时本卡不适用，应改读 check-run annotations 做权威归因。
aliases: CI 挂了先看日志结尾, runner 被杀还是测试真挂, GitHub Actions 失败该不该 rerun, pytest 没跑完就断, Actions 基础设施中断归因
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:bea95177-57fe-419f-b76a-e76435aa8bce:1353:5980a347d3fb0d5e45f8
evidence_refs: learning:learn:2b677618f9be
created_at: 2026-12-20T08:19:35.786367+08:00
updated_at: 2026-12-20T08:19:35.786367+08:00
---
## Trigger
workflow/job 级 CI 失败且失败步骤日志可下载、非空，需要归因『真实测试失败 vs runner/平台中途终止』来决定 rerun 还是改代码。

## Discriminator
失败步骤日志的尾部结构（日志下载后即持有，无需未来信息）：进度标记进行到中途戛然而止（如 pytest [9x%] 点阵，无 FAILED/ERROR 行、无 short test summary 段），且日志含平台终止行『runner has received a shutdown signal』→ 进程被外部终止，属基础设施中断而非测试失败。

## Short path
- 先用 jobs 级查询（--json jobs）定位失败 job/步骤、conclusion 与起止时间，只取失败面，不在定位前通读全 run 日志
- 一次性下载失败步骤日志到本地
- 读日志尾部＋一次 grep 终态签名（FAILED | ERROR | short test summary | shutdown signal | cancel | lost communication），判定进程是跑完还是被杀
- 判定为被杀（尾部进行中＋终止行）→ rerun --failed；不读 workflow YAML / 门禁脚本源码找超时或资源解释，不做代码改动
- 判定为跑完且有失败（FAILED/summary）→ 本方法停止，转入常规失败分诊只读失败段
- 核验 rerun attempt 同 commit 且原失败 job 全绿后停止

## Stop conditions
- rerun 后 attempt 对同一 headSha 全部 conclusion=success
- 日志存在 FAILED/ERROR＋summary → 归因为真实回归，退出本方法进入失败分诊
- 日志不可得或失败步骤 conclusion=null、无产物 → 退出本方法，改走 check-run annotations 归因路径

## Verification
- 失败步骤日志全段无可归因的 FAILED/ERROR 行，且平台终止行逐字存在
- rerun attempt 的 headSha 与原失败 run 一致，原失败 job conclusion=success

## Counterexamples
- 日志尾部已有 FAILED/ERROR 行和 pytest summary → 真实回归；套用本卡会 rerun 掩盖失败并浪费整轮 CI
- job 失败但日志拿不到（失败步骤 conclusion=null、log not found、无 artifact）→ 尾部结构无从读取，应改用 annotations 权威归因
- 失败发生在 setup/build/lint 等测试前步骤，不存在『进行中进度被截断』结构，需按该步骤自身错误输出归因
