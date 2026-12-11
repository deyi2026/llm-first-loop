---
method_id: verify-named-record-outcome-before-gate-implied-recovery-b6e0e74abb18
name: verify-named-record-outcome-before-gate-implied-recovery
description: 受管闸门以类型化状态码拒绝续作并附文档化恢复路径时，状态码只是账本对'子记录失败'的机械归档，可能把'审查者进程死亡（零判决、零findings）'与'真实代码需返工'归为同一码，其隐含恢复（修复P0/P1后补审）因此可能在事实层面不成立。正规链路：把拒绝码当终态事实→读一次契约定位官方只读探针拿权威义务态与child_id→一次直查被点名记录真实终态→据此裁决隐含恢复是否适用→用回执对账出单元矩阵→把逐字回执、精确阻塞与有限选项交还闸门所有者。禁：按码面重试或等待到期重派（契约常明示该码含过期情形）、自建替代审查、拿本地验证替代、对已收口未知量做确认性宽搜索。
aliases: 独审子代理没交卷却被记成要重审, 续派被拒先查审查单元真实下落, 续派被拒能不能等TTL到期再试, 账本状态和子代理实际结局对不上, 审查单元上下文爆窗后找谁解锁
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3544:7eb6d6a3aa373cff0755
evidence_refs: learning:learn:f081ba3c6bc0
created_at: 2026-12-06T05:37:47.301527+08:00
updated_at: 2026-12-06T05:37:47.301527+08:00
---
## Trigger
受管操作（续派/重审/重签等）被类型化状态码拒绝、拒绝码隐含一条文档化恢复路径，且指令要求在原机制内继续推进而非新开审查面时。

## Discriminator
被点名子记录的真实终态：本集 child_state=failed、无任何 verdict、findings 为空（tokens_in≈36.8万即被上下文预检拒断）——'需修复后重审'所预设的可返工缺陷并不存在，隐含恢复在事实层面失效；契约又明示该状态码含过期情形，等待到期重试同样不合法。该事实由一次 subagent_result 直查即得，且在收口后仍发生了 grep 实现位点（空结果）、事件流复参与超时命令等确认性宽搜索。

## Short path
- 拒绝回执原样留档为终态事实，不做瞬态重试；码义不明时读一次工具契约/schema，定位官方只读探针（如 action=plan）
- 用探针取权威义务态：state/reason_code/child_id/expires_at/recovery 原文——拿到被点名的 child_id
- 用 child_id 一次直查该子记录真实终态（subagent_result：state/verdict 有无/findings 计数/失败原因与规模）
- 对比隐含恢复与现实：无 verdict 且 findings 为空→'修复后补审'不适用；余下正规路径（同 plan 重开保留PASS/授权全量重审/重分类为 infra 未完成）均属闸门所有者权限
- 用各单元回执+哈希绑定对账出真实矩阵（PASS/infra失败/未派发），并核候选 head/base 未漂移、schedule 只读生产 store 直读一次
- 产出升级交接：逐字回执、精确阻塞点、Host 可裁决的有限选项清单，随即停止不绕行

## Stop conditions
- 权威探针/生产 store/子回执已回答义务态与被点名记录终态——发现阶段即止
- 所有模型侧自助路径被契约或指令边界关闭——立即产出 blocked 交接，不探任何绕行姿势
- 升级交接已列出全部有限选项并交还授权方——不再轮询等待

## Verification
- 矩阵每行绑定 child_id 与回执哈希（batch_paths_sha256/full_diff_sha256），无法核实的项明示'不可断言'而不猜
- 闸门与 schedule 结论只来自只读探针与生产 store 直读；推断性判断（如到期后行为）显式标注为未验证事实
- 升级报告中的候选 head/base 与任务起点核查一致，证明未漂移冻结候选

## Counterexamples
- 被点名记录带真实非PASS verdict 且 findings 非空：隐含恢复成立——按 finding 自标注分诊、最小修复后正式重审，而非升级
- 拒绝 reason 是自描述的缺失字段差分：机械补上'字段=取值'后重发即可，无需深查记录终态
- 拒绝但契约内存在合法续作（如已有有效 PASS 凭证可复用直发 verify_ref）：按正规入口直接继续
- 失败确属瞬态且回执自带重试指引（等待参数+预算上限）：按契约做有界阻塞重试
