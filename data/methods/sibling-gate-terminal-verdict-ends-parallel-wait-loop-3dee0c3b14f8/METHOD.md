---
method_id: sibling-gate-terminal-verdict-ends-parallel-wait-loop-3dee0c3b14f8
name: sibling-gate-terminal-verdict-ends-parallel-wait-loop
description: 交付闭环短Run并行发起两道门（独审子代理+长CI job），合同规定『PASS才可下游动作，否则返回HOLD即结束』。任一binding门返回终局负判（REVISE/REJECT）后，run级决策已定为HOLD：另一job的终态不再改变本run的裁决与用户裁决点（修复本就需授权），继续轮询是充分后动作——本episode判后仍串了约13次调用、~900s的120s等待与重复output查询。本卡把『听到终局判』压成停止信号：收割齐交付物即收口，引用真实回执与发现，把仍在跑的job_id留给后续。判为正向、负判来自中间态或advisory面、或合同要求收齐全部终态时，本卡不适用。
aliases: 审查被拒后还要不要等CI, 门有结论了就别刷后台任务, 长任务来回干等120秒, HOLD定了早点交差收Run, 复审不通过收敛并行轮询
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:1835:2adb213e2aeae9c624ff
evidence_refs: learning:learn:28966a182810
created_at: 2026-11-29T23:45:08.513998+08:00
updated_at: 2026-11-29T23:45:08.513998+08:00
---
## Trigger
交付闭环短Run并行两道门（独立审查子代理+长CI后台job），合同写明『门PASS才可下游动作，否则返回HOLD即结束』；两侧仍在pending期间，任一binding门返回终局判决回执（如 qualification=REVISE/REJECT 且 reason 为终局性判定）。

## Discriminator
终局判决回执本身+合同明文的结束条款：当时已知 REVISE≠PASS ⇒ 下游（受管push）必HOLD ⇒ 另一job终态不再改变本run决策或用户裁决点，仅为报告素材。佐证信号：同一job的job_output连续多次只回显输出开头相同头段（总行数在涨但可见内容零增量），且repeat_guard已警告同形重复调用。

## Short path
- 先收割合同三交付物：lane CAS回执、审查child_id、CI job_id（本episode前几个调用内已全部到手）
- 按审查回执的waiting_protocol做有界等待，与CI job并行
- 任一binding门返回终局判决的瞬间：若为负且按合同映射到HOLD/结束 ⇒ 立即把决策冻结为HOLD，对另一job不再发出任何wait/job_output
- 收口短Run：报告真实CAS/child_id/job_id+引用判决字段与findings+另一job仍在跑的状态（留job_id供后续查询）+就修复授权边界请求裁决

## Stop conditions
- 任一binding门的终局判决映射到合同结束/HOLD条件（REVISE/REJECT/fail类）⇒ 立即结束，此后零轮询
- 交付物全部到手且两门仍运行 ⇒ 按合同交付即defer，不串同形短等待
- 同形查询连续≥2次零增量信息（输出头段重复、state仍running）⇒ 记入账本停止轮询，改预算化长等待或defer
- 仅当全部binding门终局判决均为正向（独审PASS且CI exit0）才继续等待并执行下游动作

## Verification
- 最终报告引用回执的终局判决字段（qualification/reason）与发现分级，而非转述
- 终局判决之后发出的wait/poll调用数为0（充分后动作=0）
- push/merge等被禁动作确未执行（无PASS凭证被消费），三交付物均为真实回执值

## Counterexamples
- 终局判决为PASS型且合同下游需另一门终态（独审PASS后仍须等R9 exit0才能受管push）——不得据此卡提前结束
- 负向信息是中间可重试阶段（如CI第1/5阶段fail可重进、审查仍pending）——非终局判决，不触发
- 合同交付面明确要求收齐全部门终态报告、且无『HOLD即结束』条款——可等到job terminal，但应按预算/预估改长等待减少同形轮询
- 判决来源面是advisory性质（shadow参考审计、未映射到合同结束条件）——不构成结束条件，继续等binding门
