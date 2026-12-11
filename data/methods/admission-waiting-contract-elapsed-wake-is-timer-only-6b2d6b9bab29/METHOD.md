---
method_id: admission-waiting-contract-elapsed-wake-is-timer-only-6b2d6b9bab29
name: admission-waiting-contract-elapsed-wake-is-timer-only
description: 向异步审查/子代理服务提交受理后，若受理回执自带逐字等待合同（各 wake_reason 的含义、何时再查询），以该合同而非墙钟习惯驱动等待：elapsed 类唤醒只表示计时到点、不含任何终态信息，其下一动作固定是 status 查询；仅 status 回执为 pending/running 才允许进入下一轮等待；连续两个零信息动作（连等两次墙钟）即已偏离合同。status 返回终态资格即停止。等待合同缺省时才退回默认有界轮询。
aliases: elapsed唤醒后先查状态还是再等, 异步审查结果等待方式, 受理回执的轮询约定, wait返回下一步做什么, 别干等墙钟
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5166:e200a1fff1465aa4e55a
evidence_refs: learning:learn:5d07339fd036
created_at: 2026-11-27T19:28:01.121897+08:00
updated_at: 2026-11-27T19:28:01.121897+08:00
---
## Trigger
已向异步审查/子代理类服务提交受理且回执内声明了 waiting_protocol/等待合同，需要等待其终态资格。

## Discriminator
等待合同在受理回执里就已逐字可见（先于任何等待动作）：合同明文声明『普通 wait 返回后立即查 status、不连续只等墙钟；elapsed 类唤醒只表示计时到点』——即 elapsed 唤醒被服务合同定义为零终态信息，真正携带信息的动作是 status 查询本身。

## Short path
- 受理返回后先解析 waiting_protocol，把每个 wake_reason 映射到合同声明的含义，确定携带信息的动作（通常是 status 查询）
- 优先用自带 wait_seconds 的 status 查询做有界等待；若用普通 wait，返回后立即发一次 status
- elapsed 唤醒的下一动作固定是 status；只有 status 回执为 pending/running 才进入下一轮等待
- status 返回终态资格后停止轮询，核对回执与受理的绑定一致再消费
- 任何时刻发现自己连续做了两个零信息动作，立即切回合同指定的查询动作

## Stop conditions
- status 回执返回终态资格判定（PASS/FAIL 且已审字段齐全），轮询结束
- 出现合同声明的完成型唤醒（wake_reason 直接绑定终态），径直读取终态，不再空等

## Verification
- 每次等待返回后先按合同解释 wake_reason 再选下一动作，而不是按'再等一会儿'的默认习惯
- 全程不出现连续两次零信息等待；同型无信息动作第二次出现即视为偏离合同
- 消费资格前核对终态回执与受理回执的绑定字段（受理标识/材料摘要）一致

## Counterexamples
- 受理回执没有 waiting_protocol 或 wake 语义声明（通用后台作业）：默认有界轮询即可，不必对 elapsed 过度解读，也不硬套'必查 status'
- 合同声明存在完成型唤醒或 elapsed 兼作完成信号：elapsed 后直接读终态，本卡的'必查 status'不适用
- status 查询昂贵或限流、合同明文要求长固定等待：按合同连等是正确执行；本卡仅在合同明文禁止连等时成立
- 任务书自带等待预算合同（等待参数+次数上限、非终态提示即原样重发有界等待）：按预算计数的方式执行，不套用本卡改变轮询节奏
