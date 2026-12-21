---
method_id: sha-anchored-runbook-authority-skip-source-rederivation-b122f78602dc
name: sha-anchored-runbook-authority-skip-source-rederivation
description: 交接或执行一条门控 CLI 命令前，若工作区 runbook/清单已记录该工具的内容哈希基线，且会话内第一方输出或回执显示当前制品 sha 与之相等，则 runbook 对该版本逐字有效：直接用其步骤模板＋请求/回执中的具体值组装交付物，不要再 grep/sed 实现去重新推导 flag 与行为。回执判定哪些步骤已完成，runbook 判定剩余步骤与命令形状；仅当模板缺某个字面量时对该定义符号做一次锚点 span 读取；哈希不匹配才切换为源码契约重建。
aliases: 文档基线哈希一致就别再逆向源码, runbook 过没过期看哈希锚, 照着清单模板拼交接命令, 哈希一样等于版本一样, 回执判完成清单判剩余
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:715:1943369df730fb739248
evidence_refs: learning:learn:66eaaa707c9b
created_at: 2026-12-20T23:52:15.152742+08:00
updated_at: 2026-12-20T23:52:15.152742+08:00
---
## Trigger
需要给运营者交接（或亲自执行）一条多 flag 门控命令，任务工作区存在记录该工具契约与命令模板的 runbook 清单文档，且会话内已有该工具当前制品的 shasum/安装回执输出。

## Discriminator
runbook『已核对事实』类表格中记录的制品内容 sha（或 blob id）== 当前观察到的制品 sha（用户第一方输出/回执中的 shasum）。哈希相等即版本同一：文档对该制品的全部契约性陈述逐字适用，源码重建是 post-sufficiency 动作。

## Short path
- ls 任务目录与 receipts/：用回执时间与标题判定哪些 owner 步骤已完成
- 只读 runbook 中与剩余步骤相关的 span（事实表＋命令模板），取得命令形状与基线哈希
- 核对 runbook 记录 sha == 用户输出/回执 sha；相等 ⇒ 契约适用，停止发现
- 读请求/见证 JSON，将模板占位符替换为具体值（请求 sha、信封文件名、截止时间）
- 仅当模板缺字面量（如人工确认提示串）时：grep -n 定义符号后读单个 span
- 组装交接：已完成项、剩余命令、期望回执、deadline，停止

## Stop conditions
- 交付物由模板＋具体值组装完整，且每个替换值都能溯源到请求/回执字段
- runbook 基线 sha 与当前制品 sha 不相等 → 方法失效，切换为读当前源码重建契约

## Verification
- 所有 sha 断言双向核对：runbook 记录 ↔ 用户第一方输出 ↔ 回执，三方一致才声明『已核对』
- 前置一致性在答案中明示（如见证原文 sha == 请求中的 review_sha256、义务状态及时间戳）
- 确认声称的命令行为不依赖哈希锚覆盖不到的运行时条件（env、权限、TTY、隔离解释器）

## Counterexamples
- runbook 基线 sha ≠ 当前制品 sha（上游已前进或制品被改动）→ 文档过期，必须读当前源码
- runbook 缺少所需具体字面量（如终端确认格式）→ 只对该符号做一次锚点 span 读取，不顺序通读整个 mode 的数百行实现
- 工作区没有任何 runbook/清单文档 → 从源码重建契约是正道，本方法不适用
- 待交接的行为取决于运行时环境而非文件内容 → sha 相等不足以证明行为，需实测或读运行路径
