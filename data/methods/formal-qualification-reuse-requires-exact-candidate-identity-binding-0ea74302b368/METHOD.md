---
method_id: formal-qualification-reuse-requires-exact-candidate-identity-binding-0ea74302b368
name: formal-qualification-reuse-requires-exact-candidate-identity-binding
description: 为冻结候选接续审查/push 等正式资格，历史记录中有旧 PASS 回执但对当前候选适用性未定时：先做身份绑定裁决——旧回执绑定的候选身份（tree/patch SHA、覆盖路径集）必须与当前冻结候选逐位一致，且经权威 checker 实时确认 live，复用才成立；哈希不一致、historical_only、覆盖路径与当前改动集零重叠，均只能判历史结论、留档参考，不得冒充新 base 资格。启动新审查前先核实准入历史无同目标审查（非重复），新启动即官方接续；随后只读核验冻结面，按派工 kind/scope/command 逐字启动一次，绑定终态唤醒，CAS checkpoint 在途状态，只回报资格结论与 checkpoint，不修改候选。
aliases: 旧PASS能不能带去新树, 审查记录哈希对不上还算数吗, 旧审查是不同base的, 历史PASS只能当参考, 新一轮审查不重复启动
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:841:d800a71f6a1088edfad7
evidence_refs: learning:learn:31bf30d98717
created_at: 2026-12-03T03:46:58.576113+08:00
updated_at: 2026-12-03T03:46:58.576113+08:00
---
## Trigger
任务要求为冻结候选做正式资格判定/接续（审查、push 资格等），历史记录中存在旧 PASS 回执，但其与当前候选身份的绑定关系未定。

## Discriminator
旧回执上绑定的候选身份（tree/patch SHA 与覆盖路径集）对照当前冻结候选身份：逐位哈希比对 + checker 的 live/historical_only 裁决；两个哈希通常在派工文本中已逐字给出，裁决无需宽扫描。

## Short path
- 用派工文本已给出的旧回执 ID 与双方哈希做定向记录检索，只确认绑定关系（精确标识符检索，不做宽枚举）
- 用绑定 id 向权威 checker 发一次实时查询，取 live_qualification/historical_only 字段
- 身份不一致或 historical_only → 判旧回执仅历史；再核实准入历史无在册同目标审查 → 新启动为官方接续而非重复
- 只读核验冻结面：git status 暂存集与派工路径清单精确一致、gate 脚本在位
- 按派工 kind/scope/command 逐字仅启动一次；pending 时绑定终态唤醒（按 schema 补 predicate_ref），CAS checkpoint 在途状态
- 回报正式资格结论与 checkpoint，不修改候选、不重跑

## Stop conditions
- 旧回执绑定身份与当前候选逐位一致且 checker live_qualification=true → 复用成立，不启动新审查
- 新审查受理 accepted=true 并进入 pending → 回报在途，等终态唤醒后仅以 status 核验真实终态与精确 SHA
- 准入历史已有同目标审查 → 不再启动，改为回报既有 child

## Verification
- 结论中并排引用旧绑定哈希与当前 tree/patch 哈希，确认不相等（或相等才复用）
- checker 回执显式含 found/historical_only/live_qualification 字段，而非仅叙述性判断
- 只读 git status 输出的暂存项数与路径逐条等于派工 paths 清单
- 启动回执 accepted=true 且 kind/scope/command/reviewer 与派工一致；checkpoint 回执含 CAS 版本号

## Counterexamples
- 旧 PASS 绑定哈希与当前候选完全一致且 live 有效 → 直接复用，再启动一次即重复，违反防重复约束
- 旧增量资格的覆盖路径集可机械证明包含当前候选全部改动路径（同 base 且路径相交非空）→ 判增量覆盖可复用，而非新全量审查
- 任务文本明确无论身份一致与否都要求重审（评审资格/轮次规则已变）→ 身份绑定不豁免重审义务
- 旧回执没有可绑定的候选身份（只有时间叙事、无哈希）→ 先补权威查询确认绑定关系，不能据此直接判复用或重审
