---
method_id: wait-between-identical-polls-of-unfinished-async-child-685bbc4dd322
name: wait-between-identical-polls-of-unfinished-async-child
description: 续跑任务需核实异步子代理真实终态、且任务书未定义轮询预算时：非终态回执（child_state=running、『尚未结算；可稍后再次查询』）本身就是判别信号——自上一回执起世界状态未变，只有等待才可能产生新信息，因此下一个信息承载动作只能是 wait 后单次查询。纪律：任何两条相同查询之间必须插入 wait，禁止无间隔连发；repeat_guard 提示重复时，把已核事实（child_id+状态+下一步）写入账本一次后继续等待式轮询，不再重复验证、也不新增旁支探测（如再查租约）；终态回执到达后逐字核对身份字段再进入下一步。
aliases: 子代理还在跑要不要再查一次, 轮询间隔怎么定, 连发相同查询, 重复调用告警之后怎么办, 等一会儿再核一次结果
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1271:a3fbf7af42ea0151cfe7
evidence_refs: learning:learn:98d8a771aaf0
created_at: 2026-12-18T17:46:16.085359+08:00
updated_at: 2026-12-18T17:46:16.085359+08:00
---
## Trigger
需要确认异步子代理（如 merge_review_start 派发的复审 child）的真实终态裁决，subagent_result 连续返回内容相同的非终态 running 回执，且任务书/交接未定义轮询等待参数与次数预算。

## Discriminator
连续两条回执逐字相同且都声明『尚未结算；稍后再次查询』——说明自上次查询以来无任何状态变化，唯一可能改变结果的变量是时间；wait 工具可用且回执确认其正常生效。repeat_guard 已点名该精确调用系重复执行时，该事实已核，落账本即可，不构成继续重查的理由。

## Short path
- 派发回执已含 child_id 与状态时跳过确认性首查；否则最多查询一次确认派发成功
- 首次非终态回执后写一次账本：已核=child X running（附 child_id），未决=终态裁决，下一步=wait 后单次查询
- wait 60~120 秒，elapsed 后查询一次
- 回执仍为相同非终态：循环『wait→单次查询』；两条查询之间必有 wait
- 收到终态回执后核对 gate/lane/base/head 与 plan 回执及交接逐字一致
- 按交接执行唯一的下一步动作并停止（如一次签发申请+回报）

## Stop conditions
- child 回执变为真实终态（completed/failed 等），轮询循环终止
- 回执语义切换为恢复/重派（如执行窗口过期），停止轮询并按回执 recovery 行动
- 任务书给定的查询预算耗尽（若存在）

## Verification
- 终态回执的身份字段与 plan 回执及任务交接逐字一致（gate/lane_id/base_sha/head_sha）
- 本 run 中不存在无 wait 间隔的两条相同查询；repeat_guard 至多触发一次
- 账本中 running 事实只落一条记录，后续无相同事实的重复写入或重复验证

## Counterexamples
- 回执携带增量信息（部分输出、阶段进度、token 计数变化）时，紧接的查询可能获得新信息，不适用纯等待节奏
- 任务书以『等待参数＋次数上限』显式定义轮询预算时，改用按预算计数的阻塞轮询方法，不套用本卡
- 查询工具本身是服务端阻塞长轮询（等到超时或终态才返回），其重复调用就是等待机制，无需再插入 wait
- 未知量是子代理存活性/租约风险且派发回执已声明『过期按代数重派即可恢复』时，该未知量已被权威回执回答，不要插入租约查询等旁支探测
