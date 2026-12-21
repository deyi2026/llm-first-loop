---
method_id: wall-clock-assertion-flake-triage-and-determinize-7ba9392bee84
name: wall-clock-assertion-flake-triage-and-determinize
description: CI 门禁红灯且失败断言输出本身是墙钟/时间戳比较时，先从断言原文定性为时序抖动而非产品回归：elapsed 恰好越过窄阈值（余量仅百分之几）、两个 unix 时间戳相差几十毫秒且排序颠倒、同一 run 多轮各红不同的时间敏感用例——三者齐即非确定性时序失败；再核对变更 diff 与失败测试文件无交集，即可关闭回归假设，无需继续源码考古。修复不调宽阈值、不靠重跑碰运气，而是把非确定断言确定性化：并发性证明改用同步原语（Barrier(N, timeout)，串行必然栅栏超时）；异步落盘/最终一致类改为有界等待后再执行原断言。本地按 CI 原命令对点名测试多轮压测 0 失败后走正常 PR 门禁。
aliases: 测试时红时不绿怎么定位, flaky test 修复套路, CI 上 sleep 计时断言误杀, 并发测试别用秒表断言, 偶发红是不是代码改坏了
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:4049:ea4c7698152b4d7812d2
evidence_refs: learning:learn:bb3dc2079be0
created_at: 2026-12-20T02:50:24.798452+08:00
updated_at: 2026-12-20T02:50:24.798452+08:00
---
## Trigger
CI 门禁失败，且失败测试的断言输出显示墙钟比较（elapsed vs 窄阈值、time.time() 时间戳排序），或同一 run 多轮各红不同用例。

## Discriminator
失败断言原文自带判据：比较对象是 wall-clock 数值且余量在毫秒/百分之几级；跨轮失败对象漂移（每轮红不同测试）= 非确定性；变更 diff 不触及失败测试文件 = 排除回归。这三条在 grep FAILED 输出与一次 diff 核对时即已可见，无需进一步考古。

## Short path
- grep 失败日志的 FAILED/short test summary，读断言原文的数值语义：比较的是什么量、余量多大
- 对照同 run 多轮结果判断失败对象是否漂移；做一次 diff 核对（变更文件 vs 失败测试文件）
- 三判据齐 → 定性为时序抖动，停止源码考古，不按回归排查
- 确定性化修复：并发性证明换 Barrier(N, timeout)（串行必然栅栏超时，弃墙钟阈值）；异步落盘换有界等待（设上限，超时后仍执行原断言）
- 本地按 CI 原命令多轮复跑被点名测试（如 10 轮）0 失败，再走正常 PR 流程

## Stop conditions
- 断言墙钟语义 + 跨轮漂移 + diff 无交集三者齐 → 诊断完成，转入确定性化修复
- 任一判据不成立（纯逻辑断言、同一测试每轮都红、diff 触及被测产品代码）→ 立即停止套用，按真实回归排查

## Verification
- 被点名测试按 CI 原命令本地多轮复跑 0 失败
- 新断言仍保留原验证目标（并发性/落盘顺序语义未弱化，仅更换判据机制）
- PR 门禁与合入后 main push run 全绿

## Counterexamples
- 断言是纯逻辑比较（期望值 vs 实际值），数值恰为时间只是巧合格式 → 真回归，勿按抖动处理
- 同一测试每轮稳定红且 diff 改动了被测代码 → 回归，需修产品代码而非测试
- 阈值断言的目的是度量真实性能 SLA（而非证明并发结构）→ 不能改 Barrier，应处理性能/环境
- 测试已用注入时钟/mock 时间实现确定性 → 失败另有原因，本方法不适用
