---
method_id: gate-failure-reason-string-to-window-ledger-holder-forensics-8175ccacb4f4
name: gate-failure-reason-string-to-window-ledger-holder-forensics
description: 两阶段受控动作（restart/update 的 requester_exit→idle 门禁）以 failed 终态返回、需裁决『调用方行为 vs 程序缺陷』时，回执 detail 里的原因串就是第一判别事实：它已命名失败的探测类与计数（如 confirmed_busy: active run locks: 1，而非 unconfirmable/假忙类），配合定点代码读取即可锁定失败阶段；Phase1 已过即请求方已正确退场，剩余未知量唯一＝等待窗口内哪个第三方会话持锁、持锁是否合法。这是过去窗口问题，只有该窗口的事件流/动作账本能回答；live 全树枚举既昂贵又结构上无法回溯过去，且已返回过结果的发现块不得原样重跑。
aliases: 延迟重启卡在别人持锁怎么判责, 超时 failed 的动作找谁占着锁, 空闲门禁超时归因到具体会话, 自锁还是程序缺陷怎么裁, 查历史窗口事件账本别扫现场目录
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6049:ff411d961fcaff7b7289
evidence_refs: learning:learn:02ca2e86b669
created_at: 2026-12-06T14:36:59.865953+08:00
updated_at: 2026-12-06T14:36:59.865953+08:00
---
## Trigger
受控异步动作（含多阶段门禁）failed 后，detail 给出命名原因串与计数，任务要求区分『请求方自锁/调用方行为』与『程序错误识别或缺合法事件接续』，并以现有代码与真实动作账本为准。

## Discriminator
两个当时在手事实：(1) failed 回执 detail 已标明原因类＝机械 flock 探测的 active run locks 及计数（排除 unconfirmable、探测不足、历史假忙路径）；(2) 回执结构标记（Phase1 已通过、next_step 为空、超时串格式对应 idle 阶段）表明请求方已正确退出。二者合并把候选空间缩成一个未知量：等待窗口内持锁的第三方会话身份与合法性——只有该窗口的历史事件/动作账本能回答，当前锁表或目录扫描无法回溯过去。

## Short path
- 从在手 failed 回执解析 detail：原因类别、计数、超时时长（不重发动作、不重测）。
- 以原因串精确子串做定点检索命中其代码形成点，直读该探测函数与超时分支：确认失败阶段与探测作用域；用结构标记（next_step 是否为空、超时串格式）排除另一阶段假设。
- 把剩余未知量写成一句话：『<窗口起止时间>内哪个 session 持锁、该持锁是否合法』。
- 直查该窗口的历史证据面（事件流、动作账本目录），按时间戳定位覆盖等待窗口的持锁活动（如另一会话的审查/子代理启动）。
- 用代码语义裁决二分：持锁合法且全局门语义正确 ⇒ 记录调用方正确模式并收尾；原因类异常或事件接续缺失 ⇒ 才进入最小修复建议分支。
- 仅当需要『现在是否仍忙』的现在时佐证时，做一次有界 live flock 探测，不扩展为全树枚举。

## Stop conditions
- 窗口账本已定位持锁 session/活动且时间戳覆盖失败窗口，代码语义确认其合法。
- 原因类＋阶段标记＋窗口证据足以完成『门禁正确 vs 恢复缺陷』二选一裁决。
- 发现类命令的输出已在手后，同一枚举/检索/读取块不再执行第二遍。

## Verification
- 每条结论可回指三类在手证据：回执原因串（探测类与计数）、代码行（该原因串的语义与作用域）、窗口事件条目（谁在何时持锁）。
- 裁决与用户问题的二分一一对应：调用方行为→沉淀正确模式；程序缺陷→仅最小修复建议，不越界改代码或开新线。

## Counterexamples
- 问题是『当前是否还有锁、能否立即重发』——现在时问题，live flock 实测就是对的第一跳（本集 14:26 的 held 探测即此用法）。
- 回执 detail 为空或未命名原因类（纯 timeout）：未知量变成『失败发生在哪个分支』，应先读动作 worker 的超时分支代码，而非假设存在持锁者。
- 原因类是 unconfirmable（探测能力不足）而非机械锁计数：方向完全不同，查的是探测链路为何失能。
- 事件账本不含锁粒度活动、窗口内持锁者无法定位：此时才需要 live 探测＋会话目录枚举收敛，或如实给出证据不足结论。
