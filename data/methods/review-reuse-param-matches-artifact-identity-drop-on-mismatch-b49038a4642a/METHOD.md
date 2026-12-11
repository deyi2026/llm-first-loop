---
method_id: review-reuse-param-matches-artifact-identity-drop-on-mismatch-b49038a4642a
name: review-reuse-param-matches-artifact-identity-drop-on-mismatch
description: 受管审查/推送门禁的『复用/续审』参数（引用旧 child 审查）同时绑定工件身份与归属：匹配的是 kind+target（冻结工件/tree），不是补丁内容。先前审查之后工件一旦变更（合并 main、rebase、新提交），即使补丁 diff 哈希逐字节不变、且已恢复真实 parent，参数仍按『不同 kind/target 的审查』被拒（previous_review_not_applicable）。处置：调用前零成本对表旧审查冻结哈希与当前工件哈希；不匹配即判定复用结构性不可行，直接丢弃参数按当前 scope 发起一次全新审查（旧审查仅作上下文输入）；若按指示先带参数调用被拒，按回执自述补救选 drop 并立即重发一次。与 previous_review_not_owned（归属类，恢复 parent 即解）区分，两类拒绝补救不同。
aliases: 合并后想复用旧审查被门禁拒, 续审提示引用的是另一份产物的审查, 分支树变了还能继承上一次独立审查吗, 门禁说不适用于当前产物怎么补救, 旧审查哈希和新树对不上怎么补审
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:0420304a-f3e2-48c2-a5b4-e89d5a45c019:44:ec6372dca0a44bc18e34
evidence_refs: learning:learn:371ebd0ecc6e
created_at: 2026-11-29T15:31:01.839098+08:00
updated_at: 2026-11-29T15:31:01.839098+08:00
---
## Trigger
受管审查/推送门禁支持『复用/续审』参数（引用一次先前独立审查），调用方要求复用；且自该审查以来目标工件已变更（合并 main、rebase 或新提交导致 tree/候选哈希不同）。

## Discriminator
两个身份在调用前均已可见且可零成本对表：被引用旧审查冻结的候选/工件哈希（任务文本给出旧 candidate 0a9264ad… 与旧树）vs 当前工件哈希（任务文本给出当前 tree be37787b…、HEAD 7bd23e8b…）。二者不等 ⇒ 该复用参数按定义指向『不同 kind/target 的审查』，必然触发 previous_review_not_applicable；恢复真实 parent、补丁 diff SHA256 逐字节不变（740dfd6a…）均不能豁免——门禁按 tree 匹配，不按补丁内容。且前一会话的拒绝是 previous_review_not_owned（归属类），本次是 not_applicable（身份类），是两类不同拒绝，补救动作不同。

## Short path
- 调用前对表两个身份：被引用旧审查冻结的 kind+候选/工件哈希 vs 当前工件哈希（均来自任务文本/门禁元数据，无需工具）
- 身份匹配且归属正确：按指示携带复用参数发起一次 start
- 身份不匹配：判定『复用原审查』在门禁层面结构性不可行，方案坍缩为丢弃参数、按当前 scope（tree）发起一次全新审查，旧审查仅作叙述性上下文（补丁哈希不变的事实可写入上下文）
- 若调用方坚持先带参数调用：预期确定性拒绝 previous_review_not_applicable，按回执自述补救（'pass the id of a review of THIS artifact or drop it'）选 drop，立即重发一次，不换措辞重试
- 新审查受理后按回执 waiting_protocol 有界轮询至终态；REVISE/HOLD 原样上报，不重试

## Stop conditions
- 身份对表发现不匹配：停止继承尝试，转为丢弃参数的全新 scope 审查
- 门禁返回终态资格（PASS/REVISE/HOLD）且 fingerprint 与 candidate 一致：停止轮询，原样上报
- 任务书明令『拒绝即 HOLD 不重试』且拒绝属 HOLD 类（非自述补救的合同差分类）：不重发，直接上报

## Verification
- 拒绝 reason 逐字分类：previous_review_not_owned=归属类（恢复真实 parent 可解）；previous_review_not_applicable=工件身份类（归属正确仍拒，需丢参数重审）
- drop 后重发回执 accepted=true，且 push_src_commit/first_push_anchor 与只读冻结核验的 HEAD/远端 main 一致
- 终态 qualification 回执的 candidate_sha256/fingerprint 与受理回执一致，报告路径可读且 counts 与 review_tail 一致

## Counterexamples
- 被引用审查与当前工件身份相同（同一冻结哈希）且 parent 归属正确：应照常携带复用参数；此时被拒属归属/合同差分类，先按 reason 排查而非丢参数
- 门禁文档或回执表明该参数只校验 session/parent 归属、不校验工件：身份不匹配的预测不成立
- 工件未变更、仅调用方非真实 parent（previous_review_not_owned）：恢复真实 parent 即可解决，不应丢弃参数
- 任务书明令『任何拒绝都 HOLD 原样上报、禁止重发』：即使预测补救可在本调用内完成，也应先上报交用户裁定
