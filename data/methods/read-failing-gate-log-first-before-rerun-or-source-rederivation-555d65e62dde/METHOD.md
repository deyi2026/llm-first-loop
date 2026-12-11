---
method_id: read-failing-gate-log-first-before-rerun-or-source-rederivation-555d65e62dde
name: read-failing-gate-log-first-before-rerun-or-source-rederivation
description: CI/自动门禁 check 失败且失败作业日志可取时，第一步是读该作业日志尾部，而不是先按因果假设行动（重跑/改触发）或从 workflow 源码、PR API 重推门禁输入：机器生成的 FAIL 行已逐字点名违约工件，并打印门禁实际生效输入（base/head SHA）。一次日志读取即可同时证实/证伪归因假设，把未知量收敛成一个命名缺失工件。拿到 reason 之后的『按 reason 补齐并复验』属于另一张合同差分卡；本卡只约束『先取到权威 reason』这一段。
aliases: CI 红了先看日志别瞎猜, 门禁挂了别急着重跑, 先读作业报错再动手, 失败原因就打印在 log 尾部, checks 失败排查第一步
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8350:c3ffa9b1e01de0902477
evidence_refs: learning:learn:77b80140bf44
created_at: 2026-11-29T06:56:19.301818+08:00
updated_at: 2026-11-29T06:56:19.301818+08:00
---
## Trigger
自动门禁/CI check 失败、失败作业的日志或回执可取（checks 列表已给出 job id/链接），且尚未读过失败输出；此时下一步动作候选是按因果假设触发重跑/回滚，或从 workflow 定义、PR API 重推门禁的输入参数。

## Discriminator
失败的持久化日志尾部同时含有两类当时即可获得的权威事实：①逐字机器错误行，直接点名缺失/违约工件（本集为 missing declaration 'existing-unified-release-authority'，把『为什么 fail』从所有候选原因缩到一个 declarations 数组缺口）；②门禁实际生效输入（A5_BASE_SHA/A5_HEAD_SHA），可直接证实或证伪 base 漂移类假设。在读它之前，一切归因都只是未验证假设。

## Short path
- 列出当前 PR checks，只取失败 check 的 job id/链接做定位，不做归因
- 立即读该 job 日志尾部，抄下逐字错误行与门禁生效输入（base/head SHA）
- 用错误行证实/证伪已有因果假设并丢弃猜测，把未知量收敛为错误行点名的那个缺失/违约工件
- 只读该工件的合同来源（校验器常量与一份现成合格样例）及当前工件全文，按 reason 机械补齐
- 本地用与 CI 完全相同的参数复跑同一校验器，逐条清零残余契约错误后提交推送，CI 重验 PASS 即停

## Stop conditions
- 日志已给出确切违约项，且本地同参复跑校验器 PASS——目标事实已被权威来源验证，停止归因与发现
- 日志无任何诊断输出（裸 exit 1/timeout/killed）——本方法失效，转入假设或环境级调查

## Verification
- 本地复跑校验器时使用日志里打印的生效 base/head SHA（而非记忆中的 PR base），确保参数与 CI 完全一致后再推送
- 确认修复只改变了错误行点名的契约项，未夹带其他变更，且日志打印的输入与此前假设一致（避免对过期 run 下结论）

## Counterexamples
- 失败作业日志为空或无诊断信息（挂起、被 kill、裸 exit 1）——没有 reason 可读，此时才需要源码/环境级调查
- 该 head 尚无任何 run（checks 未触发）——第一步应是触发运行，不存在可读的失败日志
- 日志访问无权限或已被清理——退回从定义面推导门禁输入
- 错误行命名的症状由日志范围外的环境因素导致（runner 崩溃、基础设施 flake）——日志回答了『什么失败』但回答不了『为什么』
