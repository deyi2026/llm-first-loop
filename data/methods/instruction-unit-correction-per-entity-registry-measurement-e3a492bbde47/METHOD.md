---
method_id: instruction-unit-correction-per-entity-registry-measurement-e3a492bbde47
name: instruction-unit-correction-per-entity-registry-measurement
description: 核数/审计类任务中，指令已显式给出指标的计算单位并否定错误口径（如“量各Lane实际冻结diff，不是把组合材料总量当每Lane”）时，把指令单位当作计算合同：直接从每个实体自身的权威登记记录（按goal_id过滤的lane登记：paths、base/head SHA、worktree）用一个有界脚本逐实体实测并与阈值比较。不发起通配search_files/全树find等宽枚举去重建答案，也不继承任何聚合总数当单实体证据——聚合值与单实体值之间没有任何可推关系，超限判断只能来自逐实体实测。凭证复用等伴生检查也只在登记字段与惯例收据目录定点查。
aliases: 别拿总量当单量, 按每个lane实测量diff判断超限, 指令改了口径就按新单位重算, 从lane账本直读路径算diff, 组合包大小不等于单条lane大小
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:2721:675802d14bce448e1fb0
evidence_refs: learning:learn:3b50659abcef
created_at: 2026-12-05T10:15:51.543946+08:00
updated_at: 2026-12-05T10:15:51.543946+08:00
---
## Trigger
指令显式纠正或指定指标的计量单位（点名“逐实体”并否定“聚合总量”口径），且存在按实体组织的权威登记记录（每实体含路径清单+基线/头指针+worktree），需据此做阈值或分批决策。

## Discriminator
进入任何搜索前已有两条当时事实：①指令文本写明单位并给出反例口径（“各Lane实际冻结diff；不是把组合材料总量当每Lane”）；②coordination_status已列出四个goal_id作过滤键，lane/goal登记结构可见。因此这是对4条具名记录的有界计算问题，不是开放发现问题。

## Short path
- 由coordination_status取各实体的goal_id；未知量：哪些lane记录属于这些goal
- 按goal_id过滤实体登记，读出每lane的登记paths/base/head/worktree；未知量：每lane实际冻结什么
- 一个有界脚本逐路径实测字符数（tracked=base..head，untracked=/dev/null diff）按实体求并与阈值比较；未知量：哪条实体超限
- 凭证复用只在登记verify_ref字段与惯例收据目录定点核查；未知量：有无可复用PASS
- 全部逐实体值与路线状态到手即停，输出逐实体对照表与精确待决点

## Stop conditions
- 每个具名实体的指标已按指令单位实测并与阈值比较完成
- 某实体登记缺失/不可读时该实体标unknown，不从总量推断
- 逐实体值齐备后不再发起任何发现类搜索

## Verification
- 每实体总和可由逐路径回执复算（分组和=总和，如251,592+132,420+194,245=578,257）
- 每个值溯源到逐路径git diff回执，而非任何聚合产物
- 实际变更路径数vs登记路径数偏差显式记录（如32/21、51/50），防登记漂移

## Counterexamples
- 决策真正取决于总量时（如单分支整体发布的全量diff），聚合就是正确单位，不应逐实体拆分
- 不存在按实体组织的登记记录、实体只能靠文件系统枚举发现时，先做宽发现是正当的
- 指令是自带file:line出处的完整诊断时，应逐条定点核对断言，而非重设计量单位
- 登记记录可能过期（worktree漂移、巨量登记外untracked）时，登记paths只定求和口径，仍须与实际树对账，不能盲信记录
