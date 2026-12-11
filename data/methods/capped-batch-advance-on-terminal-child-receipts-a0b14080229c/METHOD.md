---
method_id: capped-batch-advance-on-terminal-child-receipts-a0b14080229c
name: capped-batch-advance-on-terminal-child-receipts
description: 并发上限闸制的分批异步子单元计划（分批独审、并行审查等）中，推进回执已机械标注全部 pending 单元 reason=concurrency_cap、global_unit_state=blocked_by_incomplete_units：任一子单元到终态前，父级不存在能改变计划状态的动作。因此运行中子单元的非终态回执（『尚未结算…可稍后再次查询』）是零新信息事件，原样重发同一查询只烧轮次；推进节奏交给已授权的定时哨兵/巡查，工具预算只花在终态回执解锁的动作上——PASS 立即补位派发下一批（复用已结清单元），REVISE/FAIL 或守护拒绝则停止推进、撤哨兵、记录精确回执并交外部裁决。
aliases: 别盯着运行中的子代理反复查, 并发槽占满时父级还能做什么, 子任务出终态结果才派下一批, 手动轮询烧轮次不推进, 独审进度推进靠什么信号
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:5266:26864b21985bb6df7637
evidence_refs: learning:learn:11650cca1d44
created_at: 2026-12-06T20:37:02.876253+08:00
updated_at: 2026-12-06T20:37:02.876253+08:00
---
## Trigger
批量异步子单元受共享并发上限闸制：计划/推进回执逐项给出 pending 单元 reason=concurrency_cap 且 global_unit_state=blocked_by_incomplete_units，父级唯一状态改变路径是『某子单元到终态→补位派发』。

## Discriminator
两个当时已见的机械事实把可行动作缩成一个事件触发器：①推进回执明示全部 pending=concurrency_cap、blocked_by_incomplete_units，说明闸门是子单元终态而非父级努力程度；②非终态 child 回执自带『尚未结算…稍后再次查询』的零信息信号。据此，紧随其后的对同一 child 的原样重查必然空转（本集 44 次调用中 20 次为重复查询、repeat_guard 两次触发）。

## Short path
- 读 plan/start 回执，记下并发上限、pending 单元及其 gate reason、在跑 child 清单
- 注册或确认定时巡查哨兵作为推进节奏；每个在跑 child 每周期至多查询一次，收到『尚未结算』后不再立即重发
- 把已核事实（终态回执、pending 结构、哨兵 id）一次写入持久状态，后续引用不再重查
- 收到终态 PASS→立即调用一次推进动作补位派发，确认回执显示复用已结清单元而非重跑
- 收到 REVISE/FAIL 或推进被守护拒绝→停止推进、撤销哨兵、记录精确回执并交外部裁决

## Stop conditions
- 全部单元终态 PASS 且 global 整合片齐全→转入 Host 复核/凭证签发，停止轮询
- 任一单元 REVISE/FAIL 或推进被守护拒绝→停止推进、撤哨兵、升级裁决
- run 窗口/租约耗尽→在途状态落账交给哨兵或后续正规入口，不用剩余预算反复重查

## Verification
- 同一 run 内同一 child 的相同查询每巡查周期至多一次，repeat_guard 不再触发
- 每个终态 PASS 恰好对应一次补位推进，回执中复用清单显示已结清单元被复用、无重跑
- 重复查询占比显著下降（本集为 20/44），节省的轮次用于补位推进与状态落账

## Counterexamples
- 非终态回执明示『可继续父级工作』且父级确有不被子单元闸住的独立工作→先做该工作，轮询间隔由有用工作填充，而非空转重查
- 任务书以等待参数+次数上限显式定义子代理轮询预算→按该预算做有界阻塞轮询并计数，不套用哨兵节奏
- 子单元回执含部分信息（进度迹象、疑似卡死）或需要 steer 纠偏→该查询/steer 本身有信息量，不受『零信息』约束
- 子单元并行无共享上限、父级无派发职责只需汇总裁决→『补位派发』这半边不成立，仅轮询纪律可参考
