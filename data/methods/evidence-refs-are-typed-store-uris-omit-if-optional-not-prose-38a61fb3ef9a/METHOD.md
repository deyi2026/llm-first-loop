---
method_id: evidence-refs-are-typed-store-uris-omit-if-optional-not-prose-38a61fb3ef9a
name: evidence-refs-are-typed-store-uris-omit-if-optional-not-prose
description: 向带证据引用字段的账本（task/goal）写终态时，evidence_refs 是指向持久证据库的类型化 URI 字段，不是自由文本：人工可读的溯源串（PR=MERGED(...)、独审 PASS(child=...)）无论怎么改写都不会变成可解析引用。被拒因点名格式合同（如'须 evidence:// 开头'）后，一轮内分流恢复：按建记录回执的 evidence_required 标志判断义务——可选则把链事实移入 acceptance/描述等文本字段、省略引用字段直接重发；同时一次 search_evidence 探测已有持久化证据，命中则引用真实 id；字段必填或终局证据门仍拒时，先用证据写入工具落盘真实证据对象，再引用其回执铸出的 URI。严禁给叙述串加 scheme 前缀伪造引用。
aliases: evidence_refs 被拒怎么补, done 更新证据格式非法, 证据字段不能写文字说明, 补登任务证据引用怎么填, 溯源串该放哪个字段
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:2105:151e172d5fe1a9f0d975
evidence_refs: learning:learn:93104df3a971
created_at: 2026-11-29T11:22:56.889731+08:00
updated_at: 2026-11-29T11:22:56.889731+08:00
---
## Trigger
task/goal 状态写入（如 task→done）被机器可读拒因拒绝，且回执点名 evidence_refs 格式合同（'须 evidence:// 开头'），而本次填入的是人工可读溯源叙述串（如 PR162=MERGED(merge=...,head=...)、review_admission PASS(child=...)）。

## Discriminator
拒因针对字段类型（scheme:// 指向持久证据库），不是证据内容不足；建任务回执中未见 evidence_required 标志（字段可选）；search_evidence 显示本会话无已持久化 Evidence。三个当时已知事实共同判定：改写/换措辞内联串无出路，正确出口只有'省略可选字段+prose 承载链事实'或'先落盘真证据再引用'。

## Short path
- 把拒因分类为'字段类型不匹配'而非'证据不足'，禁止对同一批叙述串换措辞或加 evidence:// 前缀重发
- 读建任务回执确认 evidence_required 标志，并行做一次 search_evidence 探测已持久化证据
- 可选且无既有证据：把合并/门禁链事实写进 acceptance/描述等文本字段，省略 evidence_refs 直接重发 done
- search_evidence 命中：改用真实 evidence:// id 引用重发
- 字段必填或终局证据门再拒：先用证据写入工具落盘真实证据对象，引用其回执铸出的 URI，转换成功即停

## Stop conditions
- 状态转换回执 success，关键链事实已落在文本字段或合法 evidence:// 引用中
- 已引用真实持久化证据对象的 id（非手拼字符串）

## Verification
- 重发回执 status=success 且不再出现同因拒收
- 若带 evidence:// 引用，逐条核对其来自真实写入/查询回执，而非由叙述串改造而来

## Counterexamples
- 任务或 Goal 显式 evidence_required、或存在终局证据门（拒因呈 evidence_below_threshold/unsupported_ref 类）：不可省略字段，须先落盘真实证据对象并走完 durable 状态机再引用
- search_evidence 已命中可解析的持久化证据：应引用真实 id，不得省略引用字段
- 拒因不是格式而是引用不可解析/依赖图不足（被引对象本身是合法 URI）：属拒因解码修复引用结构一类，不是本条的类型路由
