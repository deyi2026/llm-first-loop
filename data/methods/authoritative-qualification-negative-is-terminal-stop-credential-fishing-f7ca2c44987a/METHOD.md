---
method_id: authoritative-qualification-negative-is-terminal-stop-credential-fishing-f7ca2c44987a
name: authoritative-qualification-negative-is-terminal-stop-credential-fishing
description: 跨会话接手/接续受管交付、需裁决既有独审或审批凭证能否被本会话复用时，资格的裁决面只有三个：本会话可执行且 fail-closed 的权威资格探针结果、凭证与冻结候选的精确 tree/SHA 绑定、本会话对该凭证有无可行动的消费路径。他会话 Goal 的 checkpoint 断言（如'独审及人工审批通过'）只是定位线索——当其 owner 对象对本会话写拒绝、消费措辞又门在更高签名（一次性 Owner 签发）时，不构成本会话的可用资格。三事实合成否定即终局：直接执行任务书预授权的 fallback（对冻结候选只做一次正式独审+完整 R9，允许并行），不要再用宽通道找凭证：含终态的全量队列扫描、反复换关键词钓事件流、重读收件箱都只产噪声不改判定。
aliases: 上一棒说审过了算不算数, 跨会话审批回执认不认, 接手前先确认能不能沿用前置审查, 资格查无还要不要继续翻记录, 别的会话签的凭证我能消费吗
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:938:d67021c705f1d6eaabcd
evidence_refs: learning:learn:2f2fe2b0a17e
created_at: 2026-12-03T23:57:41.888886+08:00
updated_at: 2026-12-03T23:57:41.888886+08:00
---
## Trigger
接手或接续他会话的受管交付，任务书要求优先核验既有审查/回执/审批凭证的复用资格，且不可复用时的 fallback 已被预授权。

## Discriminator
权威资格探针（如 review_admission history）返回 found=false/live_qualification=false；凭证主张所在的 Goal 归属他会话且 cross_session_write_denied、checkpoint 消费措辞门在一次性 Owner 签发；任务文本已声明既有回执与目标无精确匹配。

## Short path
- 只读核对现状与冻结候选保真：branch/HEAD/staged 清单、frozen patch SHA256、staged tree 逐 blob 比对；写操作被沙盒结构性拒绝时改只读命令，不重试写姿势
- 沿 coordination_status 的 active goals 定位他会话的凭证主张，读归属与最新 checkpoint，确认 owner 与消费门
- 对本会话执行一次权威资格探针，读取 found/live_qualification 字段
- 三事实合成裁决：不可复用 → 立即启动预授权 fallback（对冻结候选一次正式独审+完整 R9，允许并行），回执绑定精确 SHA/tree
- 凭证问题裁决完成即停止检索，转入后续门禁与人工审批汇报

## Stop conditions
- 权威探针返回可复用 live 资格且精确绑定当前冻结候选 → 走复用分支，停止检索
- fallback（正式独审+完整 R9）已启动 → 凭证检索终止
- 出现本会话可行动消费路径且绑定 exact tree 的新证据 → 才可重开复用分支

## Verification
- 复用与否的结论必须同时有权威探针结果、精确绑定证据、可行动消费路径三者支撑，不得仅凭他会话 checkpoint 文字
- fallback 产出的独审/R9 回执必须绑定冻结候选的 frozen patch SHA 与 staged tree
- 不以旧基线 PASS 或他会话断言冒充本会话资格

## Counterexamples
- 权威探针 found=true 且 qualification 绑定当前候选 exact tree → 直接复用，此时重跑独审才是浪费
- 任务未预授权 fallback，且凭证位于被点名的具名存储/路径 → 一次定点读取是正确动作，不属于本方法反对的钓鱼式枚举
- 凭证对象本会话可读且 evidence_refs 精确绑定目标 tree、准入规则允许跨会话消费 → 应沿 evidence_refs 定点核验，而非直接否定
