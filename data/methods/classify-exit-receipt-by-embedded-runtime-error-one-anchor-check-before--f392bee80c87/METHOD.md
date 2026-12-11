---
method_id: classify-exit-receipt-by-embedded-runtime-error-one-anchor-check-before--f392bee80c87
name: classify-exit-receipt-by-embedded-runtime-error-one-anchor-check-before-sweep
description: 后台作业/观察器终态回执 exit≠0，但输出内嵌确定性解释器级错误（No module named / import 失败 / 文件不存在）时，先按错误类别定性：失败属于『运行器基线缺工件、harness 根本没跑起来』，而非被观察对象给出的判定。未知量收缩为『该具名工件在运行器实际所用基线中的存在性』——对磁盘 HEAD 与 main tip 各做一次定点存在性检查即可定性（磁盘缺、主干有 ⇒ 部署缺口，非候选缺陷）。拿到该错误后禁止转入队列/账本/目录宽扫描；落账前先从权威列表解析真实 goal id，引用 id 查询 miss 时禁止新建记录。
aliases: CI 等待脚本跑不起来算不算失败, 作业回报里的导入错误怎么定性, 退出码异常先读 stderr 定性, 运行器缺脚本等于部署缺口, 起不来的观察器别去扫队列账本, 回执自带报错类别直接分诊
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1274:88d4f9bc4b8b32c158c1
evidence_refs: learning:learn:8ade7cad4586
created_at: 2026-12-03T13:03:37.064183+08:00
updated_at: 2026-12-03T13:03:37.064183+08:00
---
## Trigger
查询一个后台作业/观察器的终态回执得到 exit≠0（failed），且回执输出里已可见一条确定性的解释器级运行错误（No module named / ImportError / 文件不存在），需要为该失败定性并决定下一步；同期引用的 goal/对象 id 查询返回确定性 miss。

## Discriminator
回执内嵌的错误类别本身：确定性运行时缺工件错误把『对象真实判定失败』与『harness/基线缺工件未跑起来』机械分开，把未知量缩成具名工件在磁盘基线与主干两端的存在性检查；id 查询的确定性 miss 则把身份未知量缩成『从权威列表解析真实 id』。两者均在任何宽扫描之前已可见。

## Short path
- 读唤醒卡：取 job_id 与 authority 声明（hint-only 等约束照办）
- 按给定 id 查终态回执：读 stderr/stdout 的错误类别，未知量=exit≠0 是谁失败
- 若为确定性缺工件错误：对该具名路径做一次定点检查，覆盖磁盘 HEAD 与 main tip 两个锚点
- 由两端存在性差异定性（磁盘缺+主干有=基线落后/部署缺口），不启动队列/账本/目录宽扫描
- 落账前先解决身份：引用 goal id miss ⇒ 从权威 goal/coordination 列表解析真实 id，禁止新建；checkpoint 记录在真实对象上后停止

## Stop conditions
- 两个锚点（磁盘基线、main tip）的工件存在性已确认，失败类别已定性
- 真实 goal id 已从权威列表解析并完成 checkpoint 落账

## Verification
- 定性结论必须同时引用回执内错误类别与双锚点存在性检查结果，二者互相印证
- 身份纠偏记录在真实 goal 上，误建重复对象显式标注待回收

## Counterexamples
- stderr 是对象级或非确定性错误（测试断言失败、目标站限流 403、超时）→ exit≠0 可能是真实判定，应查被观察对象本身而非只查基线
- 具名模块在磁盘与主干都存在 → 不是基线问题，应转向解释器/依赖环境选择等环境未知量
- 回执只有 state=running/timeout、无错误载荷 → 无分类信号，按等待契约继续阻塞到终态唤醒再读
