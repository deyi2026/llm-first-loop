---
method_id: receipt-anchored-verdict-one-probe-absence-no-recheck-5134ed58bb6d
name: receipt-anchored-verdict-one-probe-absence-no-recheck
description: 交付物要求引用生产方（Reviewer/Host）自产的格式产物（报告原文、FINGERPRINT 等），而权威终态回执已含结论与授权面、唯独缺这些字段时：回执字段缺失＋约定路径直读失败（且 Host 明示停止该路径搜索）＋精确标识符检索无命中，这三个当时在场事实已足以裁决『产物未产出』。此时至多做一次目录级存在性检查，随即改走权威审计/history 通道取可独立复核的结论（verdict、policy_digest、recorded_at），对未产出的格式文本如实披露并指明产物出现后的直读路径；绝不代填格式文本，也绝不对已确认的缺席做第二次目录/检索确认——两种结果都不改变交付内容的检查一律跳过。
aliases: 子代理报告一直没生成怎么办, 审查通过了但指纹字段没下发, 回执里没报告路径还要翻目录吗, 文件不存在别查第二遍, 拿历史审查记录当交付依据
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:588:0f35d7e46a3ed4f9b43f
evidence_refs: learning:learn:5aab7af51b40
created_at: 2026-12-02T22:54:13.375558+08:00
updated_at: 2026-12-02T22:54:13.375558+08:00
---
## Trigger
需要向委托方交付『生产方自产格式产物』（如 Reviewer 三行结论＋FINGERPRINT、落盘报告原文），而终态 status 回执已给出 qualification/artifact_reviewed 等结论字段却不含这些格式字段，随后按约定命名直读报告路径失败。

## Discriminator
进入宽枚举前已同时在场的事实：(a) 终态回执无 report path/FINGERPRINT 字段，结论与授权面本身已可独立复核；(b) 直读失败回执明示『该路径已登记不存在，停止该路径搜索』；(c) 以 child_id 精确标识符做文件名检索无匹配。三者把未知量收敛为『至多一次目录级存在性检查』，且结论要素可由权威审计通道补全。

## Short path
- 先解析终态回执字段：结论与授权面已在、缺失的恰是格式产物字段，未知量收敛为『产物是否已落盘』
- 至多一次定位探查：按约定命名直读；失败并带 Host 停止提示时，改用一次目录 listing 确认最新文件仍属上一轮 child 即可
- 随即转权威审计通道（review_admission history）取 historical_verdict、policy_digest、recorded_at
- 交付：结论逐字段锚定结构化回执并附独立复核命令；格式产物未产出则如实披露，注明产物出现后直读即可、无需重审
- 停止；不重发任何目录/检索动作去二次确认缺席

## Stop conditions
- status 终态回执 + history 记录已提供可独立复核的全部结论要素
- 候选探查动作的存在/不存在两种结果都不会改变交付内容（post-sufficiency 检查）
- 目录 listing 显示目标报告已存在，缺席分支失效，转直读并逐字引用

## Verification
- 回执 qualification 与 history 的 historical_verdict 一致，且 candidate_sha256 贯穿两条回执
- 交付文本中每条结论性事实可指认到一条具体回执字段
- 整个 run 内对『不存在』的目录/检索确认零次重复
- 格式缺失披露中不含任何代填的三行结论或指纹文本

## Counterexamples
- 目录 listing 已显示目标报告文件存在：直读并逐字引用，不走缺席分支
- 终态回执本身携带 report_path/FINGERPRINT 字段：零文件探查，直接引用回执交付
- history 返回 found=false：结论尚不可核，按 waiting_protocol 有界轮询，而非据此下缺席结论
- 受闸执行动作（push/merge/deploy）前不得用 historical 记录替代 live status 核验（回执自述 historical audit only）
