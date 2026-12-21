---
method_id: expand-truncated-session-ids-via-authoritative-registry-not-content-sear-36f11f0ff82b
name: expand-truncated-session-ids-via-authoritative-registry-not-content-search
description: 用户要求把待办转给『对应 owner 会话』时，协调回执往往只给截断 id（8位hex前缀）和归属线索。此时剩余未知量是标识符展开（前缀→完整session id、EVO→属主会话），不是语义问题：到以全id为键的权威面（sessions 目录文件名、sessions 索引、handoff 暂存记录）做一条有界命令定点枚举匹配，而不是在 evidence 内容索引上反复换措辞搜索——内容索引不保证含目标会话的全id。本集 8 次 search_evidence 多次重复返回同一 coordination_status 快照、1 次零命中，37 次工具调用才完成本可 3-5 次完成的投递。归属未知时先对 EVO id 做一次精确检索取 handoff 记录；前缀在权威面唯一命中才投递。注意与『直读权威账本核记录终态』卡区分：那张是核状态，本卡是解地址。
aliases: 会话id只有前缀怎么拿到完整的去发消息, 跨会话投递的收件人地址怎么解析, sessions目录文件名就是完整会话号, 截断的hex前缀扩成全id再投递, 别拿标识符当关键词在evidence里扫
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:441:eb424d077a846ecdd1d9
evidence_refs: learning:learn:5331896f6d25
created_at: 2026-12-19T17:39:33.726417+08:00
updated_at: 2026-12-19T17:39:33.726417+08:00
---
## Trigger
需要在协调回执给出的截断会话 id（如 8 位 hex 前缀）基础上向 owner 会话投递/转发（help_request 等工具的 to_session 需要全 id），或需要把待登记 EVO/goal 映射到属主会话；回执已确定『转发什么、转给哪类角色』，缺的只是可寻址的完整 id。

## Discriminator
未知量的答案是标识符本身而非内容：会话记录以全 id 为键持久化（data/sessions/ 下文件名即全 id），可一条有界命令枚举并按前缀过滤；而 evidence 是内容索引，目标会话的全 id 是否出现在任何快照里是随机的——本集检索 'b5319fe8 session_id 完整' 零命中、多次命中却只是别的会话快照，即为当时可观察的证据。

## Short path
- 从 coordination_status 回执直接提取路由目标：goal owner 前缀、待登记 EVO 清单（回执已写明『owner 会话重调 evolution_complete 自动取用暂存参数』）。
- 归属未知的 EVO：对每个 EVO id 各做一次精确标识符检索/直读 handoff 暂存记录，取得属主会话前缀；不对 id 做宽措辞扫描。
- 一条有界命令展开全部前缀：ls/jq sessions 注册面并按前缀过滤，要求每个前缀唯一命中得到全 id。
- 用全 id 逐条 help_request 投递（need=info，topic/body/goal_id 填齐），投递回执即终态。
- 汇报『已投递+投递即止边界』，并向用户确认是否需要额外 wake。

## Stop conditions
- 全部前缀在权威面唯一展开成功，且各 help_request 回执成功（投递即止，按合同不自动唤醒）。
- 某前缀在权威面零命中或多命中：停止枚举，回退 handoff/审计账本或问用户，不得用内容索引硬凑答案。
- 回执或已有证据已含全 id（如 task_state 中的完整 session_id）：跳过展开直接投递。

## Verification
- 每个投递回执中的 to_session 全 id 与展开结果逐字一致。
- 展开 id 的前 8 位 hex 与 coordination_status 回执的前缀一致，且在注册面命中数恰为 1。
- help_request 的 need=info（提醒收口/请登记类不用 block），goal_id 关联正确。

## Counterexamples
- 未知量是语义归属或责任判断（『谁适合接手 X』）且无键可查：内容/evidence 检索是正当路径，本卡不适用。
- 回执或手头证据已直接给出全 id：无需任何展开动作。
- 要核实具名记录（lane/队列项）的簿记终态而非寻址：应走『权威账本按 id 取当前行』那张卡，不是本卡。
- 目录型 store 的命名方案本身未知且只有精确路径读工具：先解决命名方案，再谈前缀展开。
