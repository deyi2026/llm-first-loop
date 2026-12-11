---
method_id: cas-fix-fields-before-terminal-state-transition-ece768ec6685
name: cas-fix-fields-before-terminal-state-transition
description: 对带生命周期状态的共享登记记录（lane/账本类）执行同时包含『字段级CAS修正』和『终态转换』的写序列时，必须把可变字段修正放在终态转换之前完成。指令/契约文本中给出的操作顺序不是可自由重排的建议清单，而是目标登记状态机『终态不接受更新』约束的编码：先在记录仍可变时以CAS写对身份字段并取得成功回执，再执行close并让reason承载完整语义说明；终态后任何字段更新都会被结构性拒绝且不可补救，只能以偏差声明+指定权威字段收场。一旦写回执为constraint_violation即停在该步，不重发、不做后续转换。
aliases: closed之后head改不动, 关登记前先把字段写对, 终态锁定前完成写入, lane账本写顺序, 转交收口先修字段再置终态
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:7094:2f032a5177ef45f596ad
evidence_refs: learning:learn:029a7a437e09
created_at: 2026-12-02T14:32:38.261246+08:00
updated_at: 2026-12-02T14:32:38.261246+08:00
---
## Trigger
即将对带生命周期状态的共享登记记录（lane/task/goal类账本）执行多写序列，且该序列同时含字段级CAS修正（如恢复真实head）与终态转换（close/closed）；尤其当任务指令已显式排出先后顺序时。

## Discriminator
动手前已知事实：指令文本明确把字段修正排在终态转换之前（『CAS恢复旧head…再以status=closed关闭』）。这个顺序本身就是登记系统『终态记录不接受更新』写门的编码，足以判定先close再CAS必然被拒——无需试错验证。

## Short path
- 单次批量只读复核全部身份事实（保全引用、旧head+dirty补丁SHA、新候选head与净路径清单），不零散多次读。
- 确认记录仍处可变状态后，先执行字段级CAS修正（head→真实旧head），取得成功回执。
- 拿到CAS成功回执后，才执行终态转换（status=closed而非merged，reason写全转交目标与保全说明）。
- 其后才用正规入口登记新记录（真实branch/绝对worktree/base/精确净路径），并CAS置verifying。
- 任何写回执为constraint_violation即停在该步：不重发、不推进后续转换，按偏差如实上报并指定权威字段。

## Stop conditions
- 字段级CAS修正被拒：停在终态转换之前，报告阻塞，不强行close。
- 终态转换完成后发现仍有身份字段未写：不重试终态记录，声明字段偏差并指定下游门禁的权威字段（reason/checkpoint）。
- 所有只读事实已核实且全部写回执与目标终态一致：停止，不再追加确认动作。

## Verification
- 关闭回执中status=closed（非merged）、head字段=旧真实head、reason含转交目标与保全说明。
- 新登记的branch/worktree绝对路径/base/净路径清单逐项与git实测输出一致，verifying回执head=新候选SHA。
- 失败回执逐字留痕，且同一参数未重复重发。

## Counterexamples
- 登记记录无终态不可变语义（任意时刻可更新）时，写序不敏感，按数据依赖排序即可，不必强行先改字段。
- 指令明确要求先终态、再由独立审计通道修正字段的例外流程：按指令顺序，不套用本方法。
- 字段值本身由终态转换动作计算写入（如close自动汇总head）时，应先转换，本方法的先后关系不成立。
