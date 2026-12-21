---
method_id: fresh-session-evidence-ref-via-recency-listing-not-query-retuning-b177085d6ad8
name: fresh-session-evidence-ref-via-recency-listing-not-query-retuning
description: 需要为本会话刚执行的工具调用（如终局证据门所依据的回执读取）取得 evidence:// 引用时：该登记必然已自动入账、带 source=工具:id 与 acquired_at，并位于 list_evidence 的 recency 顶部。首次精确关键词 search 未命中只说明查询串与匹配器词表不合（miss 回执已声明匹配域是“当前会话”），不代表证据缺失；不要换措辞反复重搜，直接用 recency+source 的一次机械对应定位 ref，核对内容前缀后提交门禁。旁支只读观察放到收口之后一次性完成，避免中途插入、收尾重读。
aliases: 刚执行的命令怎么取 evidence 引用, search_evidence 搜不到刚才的回执怎么办, 终局证据门缺证据引用, 证据库里按时间找最新一条, 证据检索零命中别瞎换词
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2304:4cd2037a2f663cbc2c98
evidence_refs: learning:learn:062a55d64c06
created_at: 2026-12-18T23:42:52.192085+08:00
updated_at: 2026-12-18T23:42:52.192085+08:00
---
## Trigger
收口/门禁类终局步骤需要提交某工件的 evidence 引用，且该工件由本会话刚执行的工具调用产生（如刚 git show 的合并回执）；或对该证据的首次精确关键词 search_evidence 返回 0 命中。

## Discriminator
miss 回执明示匹配域是“当前会话 Evidence”：刚执行动作的登记必已入账，0 命中只证明查询串不匹配，不证明证据不存在；且每条登记带 source=工具:id 与 acquired_at，list_evidence 按 acquired_at 倒序排列——刚产出条目必在顶部，可按 source id 与刚执行的命令一一对应。匹配语义对长精确查询不可靠（含精确文件名的查询也会 0 命中，命中记录 match_char 可为 0）。

## Short path
- 执行产生目标工件的读取/命令，保留其回执中的命令 id 与内容前缀
- 需要其 evidence 引用时先做至多一次 search；若 0 命中，读 miss 回执里的域声明（当前会话、原查询串），确认是查询词问题而非数据缺失
- 不再换措辞重搜，直接 list_evidence 取按 acquired_at 倒序的最近条目，用 source=execute_command:command#<id> 与刚执行命令一一对应定位 ref
- 核对该条内容前缀与刚读到的工件一致后，将 ref 作为 evidence_refs 提交终局门禁
- 门禁通过即停；旁支只读观察（如另一作业收结果）放到收口之后一次完成

## Stop conditions
- 已取得 source/内容与刚执行命令一一对应的 evidence ref
- 终局门禁已用该 ref 通过，对象状态变更回执确认

## Verification
- ref 的 source 命令 id 与刚执行命令的回执一一对应（或 acquired_at 晚于该命令且内容前缀一致）
- 门禁/update 回执确认接受该 ref 并完成状态变更

## Counterexamples
- 目标证据产生于先前会话/历史库（不在“当前会话”域）：recency 顶部必不含它，仍需按标识符做定点 search 或探测
- 环境匹配语义为可靠子串、且目标登记已被大量后续调用掩埋出 recency 首页：一次精确 search 优于翻列表
- 证据库需显式登记而非工具回执自动入账：“刚执行过”不保证已登记，先触发登记再取引用
