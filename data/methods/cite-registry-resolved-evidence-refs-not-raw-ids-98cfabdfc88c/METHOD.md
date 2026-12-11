---
method_id: cite-registry-resolved-evidence-refs-not-raw-ids-98cfabdfc88c
name: cite-registry-resolved-evidence-refs-not-raw-ids
description: 带证据注册表的账本/任务系统里，状态变更要求附 evidence_refs 时，引用地址必须来自注册表真实入库记录，不得由原始工件标识（commit/tree sha、子代理 id、job id）自行拼接。先对每个待引工件用其最具区分度的单一绑定标识符做一次注册表检索，直接使用返回的注册表 ref；未命中先放宽查询（去掉多字段并列、保留单标识符）再试一次，仍无则如实标注来源属性（如用户提供、未独立核验），绝不伪造地址。把『组装引用』从试错写改成先解析后引用。
aliases: 任务收口时证据引用从哪来, 原始 sha 不能直接当引用地址, 引用格式被拒怎么办, 检索回执入库记录拿证据地址, 状态变更前先查证据库
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3629:285d6e11b6f92ee1d023
evidence_refs: learning:learn:a6622c61edce
created_at: 2026-12-02T13:59:00.267107+08:00
updated_at: 2026-12-02T13:59:00.267107+08:00
---
## Trigger
需要为 task/goal 状态变更或账本登记附带 evidence_refs，而手头证据只有原始工件标识（sha、子代理 id、job id、命令回执文本），尚未持有任何注册表地址。

## Discriminator
引用字段的命名空间属于证据注册表（evidence:// 前缀的哈希地址），原始对象 id 不是该命名空间的合法地址；本会话过往回执会被自动入库为可检索 evidence 记录、内容含绑定 id——因此『已有入库回执』与『从未入库的外部事实』是两条引用路径的判别点，写入前手头是否持有注册表 ref 决定该走哪条。

## Short path
- 列出待引工件与各自单一最具区分度的绑定标识符（完整/前缀 sha、子代理 id），每工件一次检索，不用多字段并列查询
- 只使用检索返回的注册表 ref；多条命中时按 source 类型与『绑定 id 是否出现在记录内容中』选定
- 写入前自检每个 ref 的前缀格式，然后带 refs 执行目标写操作（如状态收口）
- 若写仍被拒：把拒绝 reason 当合同差分机械修正一次后重发（兜底，非首选路径）

## Stop conditions
- 已取得断言面覆盖任务要求的注册表 refs（如实测回执＋审查 PASS），立即停止检索并写入
- 单标识符查询放宽一次后仍 miss：判定该工件无入库记录，转为『用户提供、未独立核验』标注，不再换词反复搜索

## Verification
- 每个 ref 的 source/内容含被引工件的绑定 id（同一 sha 或子代理 id 出现在记录文本中）
- ref 数量与任务要求的证据面一致；本次写入不再出现同一格式类拒绝 reason
- 未被注册表覆盖的证据在回报中显式标注其来源属性，不冒充已验证

## Counterexamples
- 系统直接接受自由格式 ref、无证据注册表时，无需预检索
- 被引事实从未产生过本会话回执（外部口头提供），注册表不可能命中——直接标注来源属性，不做检索
- 写入被拒但 reason 指向缺字段/权限/状态前置而非 ref 格式：属按拒绝原因做合同差分修正的场景，不是引用组装问题
- 上下文已直接持有目标的注册表 ref（先前回执已逐字打印）：直接使用，不再检索
