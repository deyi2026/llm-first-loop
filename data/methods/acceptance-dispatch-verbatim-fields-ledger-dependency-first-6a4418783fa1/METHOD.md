---
method_id: acceptance-dispatch-verbatim-fields-ledger-dependency-first-6a4418783fa1
name: acceptance-dispatch-verbatim-fields-ledger-dependency-first
description: 派工型验收任务（depends_on 前序、指令点名精确 title/acceptance、evidence_required=true、只执行一条点名只读命令）的闭环走法：依赖满足与否是 goal 账本事实——status=complete 且 checkpoint 含验收标记即已证，不重跑前序命令；title/acceptance 逐字照派工原文登记，因为收口门按派工原文差分校验任务字段，改写要到最后的 goal 更新才以证据缺失类拦截显形（本集明确引用 T1 教训：逐字一致后未被 plan_task_evidence_missing 拦截），事后修补成本远高于创建时照抄。顺序固定：核依赖+复用检查→create→claim→执行点名命令→定位并水合持久化 evidence→checkpoint→done→释放 claim→收口子 Goal。纯验收任务对 spec_archive 类附加提示判不适用，不追加动作。
aliases: 验收任务一次通过的完整步骤, 派工单标题逐字照抄, 依赖任务完成后才接手, 验收回执登记成证据, 收尾提交前的核对清单
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:66:0feae2c17dca9622f1fb
evidence_refs: learning:learn:f06caa54f6ff
created_at: 2026-12-01T11:37:52.895848+08:00
updated_at: 2026-12-01T11:37:52.895848+08:00
---
## Trigger
派工到达的验收任务：指令要求创建精确 title/acceptance 且 evidence_required=true 的任务，依赖前序任务（depends_on），仅执行一条点名的只读命令并按子 Goal 规则登记真实回执证据后收口。

## Discriminator
两条当时可见事实：(1) 派工文本自身就是 title/acceptance 的权威源且明写『精确』——收口门按派工原文差分校验任务字段，改写登记要到收尾写入时才以 plan_task_evidence_missing 类拦截显形；(2) 依赖满足是账本事实：前序 goal 状态为 complete 且其 checkpoint 记录里已含验收标记，无需重跑前序命令来重新证明。

## Short path
- 先查两个 goal 账本：依赖 goal 为 complete 且 checkpoint 含其验收标记⇒依赖已证，不重跑前序命令；同时查本 goal 任务图确认无既有任务可复用
- task_create：title/acceptance 逐字照派工原文登记，evidence_required=true
- claim 后置 in_progress，只执行派工点名的唯一只读命令，取得真实回执
- list_evidence 定位该命令回执的持久化 evidence，水合读取核对内容与完整性
- checkpoint→task_update done 挂 verified evidence→释放 claim→收口子 Goal
- 对本任务不产生的附加提示（如 spec 变更归档）判定不适用并如实说明，不追加动作

## Stop conditions
- 依赖 goal 在账本上非 complete 或账本不可读→不开工，如实记录阻塞
- 命令回执或持久化 evidence 未逐字含点名验收标记→停，不写终态
- 派工约束（只读、不改产品文件、不发布、不外发）无法满足→停止上报
- 已存在逐字同 title/acceptance 的任务→复用，不重复 create

## Verification
- task_create 回执中的 title/acceptance 与派工原文逐字比对一致
- 命令回执退出码为 0 且输出逐字含点名验收标记
- 水合后的 evidence 内容与命令回执对应（同 source 标签），done 回执 evidence_verification=verified
- 收口写入前确认两项前提齐备：字段逐字一致+证据已验证

## Counterexamples
- 派工允许自拟 title/acceptance（无『精确』要求）时，逐字照抄并非必要，语义登记即可
- 验收合同要求重新执行命令取证而非引用已持久化回执时，跳过 evidence 定位与水合，直接以新回执登记
- 依赖账本缺失或不可读时，不能凭派工声明认定依赖满足，需先向权威状态面求证再动
- 任务是开放性实现/多环节工作而非一次性验收闭环时，本卡固定序列不适用
