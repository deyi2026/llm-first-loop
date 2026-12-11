---
method_id: escalate-to-entity-detail-when-summary-field-is-invariant-2a5356a3fdaf
name: escalate-to-entity-detail-when-summary-field-is-invariant
description: 轮询异步任务（CI 检查、后台作业、委派 run）时，若聚合状态视图的某字段（如 pending+0s）对『排队/在跑/卡死』所有假设返回同一值，它就是该未知量的不变量，继续重采样零信息。此时应改用同一输出里已可见的底层实体 ID（列表项/URL 中的 job id、run id）直查实体级 detail 端点，一次取得区分字段（status、started_at、当前步骤、conclusion）。判为在跑且按任务名可预期长耗时后，把轮询目标换成 detail 的终态字段；终态到达再回聚合视图做一次全量复核。切勿把显示常量（0s）当成事实去推断『已排队 N 分钟』。
aliases: CI 一直 pending 0s 是排队还是在跑, 状态汇总页看不出作业有没有开跑, 轮询拿不到新信息就换查询端点, 从看板切到 job 详情, 0s 耗时是显示常量不是排队证据
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:611:5bafa518c1c713214174
evidence_refs: learning:learn:7ae072b7ffad
created_at: 2026-11-28T20:37:14.885909+08:00
updated_at: 2026-11-28T20:37:14.885909+08:00
---
## Trigger
聚合状态视图（如 gh pr checks）反复返回同一粗粒度状态（pending/0s），无法区分排队与在跑，而底层实体 ID 已出现在同一输出的 URL/列表项中。

## Discriminator
当时已可见：同一输出中的实体 ID（…/job/<id>）以及 run 明细视图的 *（in_progress）标记；而 pending+0s 对『排队』和『在跑』两假设取同一值，是显示常量而非状态事实——该视图对本未知量已无信息增量。

## Short path
- 识别聚合字段是不变量：pending 0s 同时兼容『排队』与『在跑』，假设空间未收窄
- 从已见输出提取实体 ID，单次调用实体 detail 端点取 status/started_at/当前步骤，裁决排队假设
- detail 判为 in_progress 且任务名可预期长耗时（全量测试+构建类）→ 轮询目标切换为 detail 的终态字段（status/conclusion）
- 终态出现 → 回聚合视图做一次全量矩阵与合并状态复核，再执行受 head-commit pin 保护的后续动作

## Stop conditions
- detail 端点返回区分性字段（in_progress + started_at/当前步骤）→ 排队假设已裁决，停止重采样聚合视图
- conclusion/status 到达终态 → 轮询结束
- 聚合视图本身能区分子状态、或实体 ID 不可得 → 本方法不适用，维持原轮询

## Verification
- 用 detail 的 started_at 与『已排队 N 分钟』假设交叉验证，矛盾即推翻原假设
- 终态后以聚合视图全矩阵（全部 pass、mergeState、head/base SHA 无漂移）复核一次再行动
- 不可逆后续动作绑定实体版本（如 --match-head-commit）防期间漂移

## Counterexamples
- 只关心终态、不区分排队与在跑：聚合轮询即足够，无需逐实体查询
- 系统已明确告知并发组排队（concurrency 排队提示）→ 排队是已裁决事实，不存在该未知量
- 底层实体 ID 未出现在任何已见输出中 → 需先发现 ID，不能跳级直查
- 实体 detail 调用显著更贵且子状态不影响下一步动作 → 保持聚合轮询更省
