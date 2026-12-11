---
method_id: constraint-refusal-cas-salvage-on-surviving-lane-declared-field-gap-abbf7de5473f
name: constraint-refusal-cas-salvage-on-surviving-lane-declared-field-gap
description: 正规登记入口返回自描述的结构性拒绝（基数约束如 lane:goal 1:1、点名已占用记录），而非缺字段报错时：同一入口重发必再度失败；回执自带的替代建议（如另开并行 sub lane）若违反任务'保全旧记录、不绕行'条款则不得采纳。正确动作是：当任务已预授权带已知字段限制的回退 CAS 通道时，先用已取回的提交链日志做一次祖先检查（旧记录 head ∈ 新候选提交链 ⇒ 重指是超集延续、不会孤儿化旧工作），随后只把通道支持的字段（head/base/paths/status）以 CAS 写到幸存记录上，不伪造不可写字段；在回报中把不可写字段（branch/worktree 残留旧值）显式声明为已知偏差，并指定下游门禁的权威字段，拒绝原因逐字上报。旧分支覆盖结论须由 base 相对路径集包含+祖先拓扑证明，不能以 a..b diff 统计替代。
aliases: 账本不能改branch worktree偏差怎么记, 结构性拒绝和缺字段拒绝两种, 把旧lane的head改指向新整合分支, 合并审查看head别看过期branch字段
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:7068:a2192c423a1256cea2f4
evidence_refs: learning:learn:ba76533ce906
created_at: 2026-12-02T14:15:20.875624+08:00
updated_at: 2026-12-02T14:15:20.875624+08:00
---
## Trigger
任务同时点名一个正规新登记入口（如 lane_open）和一个带已知字段限制的回退通道（如 lane_update CAS），并带'被拒即回报原因、不绕行、保全旧记录'条款；正规入口返回自描述的结构性拒绝（同一 goal 一条 main lane 之类的基数裁决、点名现存占用记录），而非命名缺失字段的合同差分错误。

## Discriminator
写入回退通道之前，三个当时已可见的事实共同收敛行动：(1) 拒绝回执本身是约束陈述（1:1 基数+点名现存 lane），证明重发同一入口是确定性浪费，回执建议的替代通道在该任务约束下等于绕行；(2) 任务文本已预授权回退通道及其可写与不可写字段集（branch/worktree 改不了）；(3) 先前 git 日志回执已显示旧 lane 的 head 位于新候选提交链内——据此重指 head 是超集延续而非错误归属；若日志中无此包含关系，head 重指必须叫停。

## Short path
- 逐字读拒绝回执并分类：结构性约束 vs 缺字段；结构性约束⇒绝不重发同入口；回执给的替代建议若违反保全/不绕行条款则不采纳
- 用已取回的 log/merge-base 结果做一跳祖先核对：旧记录 head 是否为新候选 head 的祖先；不是则停止 head 重指
- 经预授权回退通道，只对幸存记录做通道支持字段的 CAS 写（head_sha/base/paths/status），逐字段拿版本递增回执
- 回报中显式声明残余偏差：通道不可写字段残留旧值，指明下游门禁应key的权威字段，拒绝原因逐字留痕
- 旧分支独有改动覆盖用 base 相对路径集包含+祖先拓扑证明，不用 a..b diff 统计替代

## Stop conditions
- 正规入口只探一次、拒绝原因逐字上报、未开任何并行/绕行记录
- 授权通道可写字段全部 CAS 落账并取得版本回执，不可写字段已作为已知偏差声明并指定权威字段
- 若旧 head 不是新候选祖先：不执行 head 重指，改为请求授权或 blocked 交接

## Verification
- 回读幸存记录：version 递增，head/base/paths 与实测候选一致，branch/worktree 为设计内旧值且偏差已声明
- 账本 head_sha 与 git 任务回执中实测 HEAD 逐位一致（身份交叉核验）
- 覆盖结论有两件独立证据：旧 head 非新候选祖先（is-ancestor 负回执）+ 旧相对 base 路径集 ⊆ 新相对 base 路径集

## Counterexamples
- 拒绝原因是命名缺失/错误字段（合同差分类拒绝）：应机械译成 field=value 在同一入口单次补发，不降级通道
- 新候选不包含旧 lane 的 head（历史分叉）：重指 head 会把未包含的旧工作错误归属，保持旧 lane 原样并请求授权
- 任务允许关闭/收编旧 lane：先正规收敛旧 lane 再 lane_open 新记录，无需残留偏差声明
- 无预授权回退通道或全部通道关闭：应做冻结候选身份的 blocked 交接，不做部分字段写
