---
method_id: opaque-session-alias-resolve-via-minting-registry-3e7b6ee231fd
name: opaque-session-alias-resolve-via-minting-registry
description: 解析另一会话/另一批次铸造的不透明短代号（checkpoint 序号、组合编号、lane 别名）时，去铸造它的登记面定点读取，而不是全仓字面搜索：短代号+协调语境本身就指明登记面（goal checkpoint 序列、lane 登记簿、coordination status）。首轮内容搜索若只回哈希子串与无关同形词噪声，即判定『仓内容不是该代号的定义面』并立即止损转向台账。解析出的身份锚点（head sha/base/owner/status）须在两个独立登记面交叉一致，并按『推断+证据』呈报，待 owner 会话确认后才当权威事实。
aliases: 批次代号指向哪个提交, 会话标签反查提交号, 代号全仓搜出来全是哈希, 候选组合编号怎么定位, 别名查不到该问谁
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:228d5cb8-0770-4768-8766-79999071327f:235:5acc8efab98b031f705d
evidence_refs: learning:learn:756e5a1a443f
created_at: 2026-12-06T14:48:38.359063+08:00
updated_at: 2026-12-06T14:48:38.359063+08:00
---
## Trigger
任务需要先确定一个来自跨会话协调语境的不透明短代号（如 checkpoint 序号、批次组合编号、lane 别名）指向哪个具体制品（head sha/分支/工作树），才能继续对账或裁决；该代号不是路径、文件名、sha 前缀或代码符号。

## Discriminator
代号的铸造面在协调台账而非仓内容，两条当时可见的判别事实：(1) 用户文本中代号与 goal/lane/候选等跨会话词汇同语境出现；(2) 首轮全仓内容搜索的命中分布全是哈希子串（如 …a3c42be65003e…）或无关领域同形词（如混凝土标号 C42.5），没有任何协调/命名类文件命中——继续换词 grep 只会枚举更多噪声，应立即转读铸造该代号的 checkpoint/lane 台账。

## Short path
- 先按词形+语境定铸造面：短代号且出现在协调语境 → 目标是 goal checkpoint 序列/lane 登记簿，不是仓内文本
- 读台账中点名该代号或其相邻序号的最新条目，提取身份锚点：候选 head sha、base、owner 会话、status、worktree 路径
- 在第二登记面（lane 记录/coordination status）交叉核对同一锚点是否逐字段一致
- 以锚点身份驱动下游探针（祖先关系、符号存在性、路径重叠），交付物中把解析结论标注『推断+证据出处』，留待 owner 会话确认
- 台账读不到或无对应条目 → 停止 grep，直接向 owner 会话求证或升级

## Stop conditions
- 代号已解析为带交叉验证锚点（head/base/owner）的身份，下游对账可继续
- 台账无条目或不可读 → 改走 owner 会话求证，不再做全仓 token 扫描

## Verification
- checkpoint 文本与 lane/coordination 记录对 head sha、base、owner 逐字段一致
- 解析结论在报告中附证据出处并明确标为『推断』，不冒充已确认事实
- 不把 grep 命中数当作存在/不存在的结论依据

## Counterexamples
- 代号本身是精确标识符（完整 sha 前缀、唯一符号名、精确路径）→ 直接精确串检索/祖先查询更短，不应绕台账
- 别名由仓内文件显式定义（配置 alias 表、README 命名约定）→ 读该定义文件即可，会话台账不在因果链上
- 完全无可读台账且 owner 不可达 → 这时才退回宽发现，且『仓内不存在』类结论必须受覆盖率门控
