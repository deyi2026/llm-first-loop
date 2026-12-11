---
method_id: zero-hit-absence-verdict-needs-same-class-positive-control-probe-e069d99846bb
name: zero-hit-absence-verdict-needs-same-class-positive-control-probe
description: 在持久化审计面核对某具名制品（审查PASS回执、lane登记、admission记录）是否存在、目标grep返回零命中时，先校准该面对此制品类的灵敏度，再决定零命中算不算缺席证据：面内已见同类记录（同文件其他行）即隐式对照；否则显式对照一条已知存在的同类阳性样本（如上轮已实锤的PASS candidate）。对照命中⇒零命中=真实缺席；对照也零⇒该面根本不落此类制品，其零命中是无效证据。缺席结论只能建立在其余敏感面+规范挂载字段（如verify_ref为空）之上，全部缺席时按fail-closed报告缺口、视为未完成需补办，不凭会话记忆推断存在。
aliases: 搜不到记录是没发生过还是没存档, 拿已知成功样本试检索面灵不灵, 翻遍记录都空白能算没发生吗, 缺席裁决怎么取证, 查无实据按未完成处理
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:2182:42954d3f349f51b5f8c1
evidence_refs: learning:learn:163f2a38b9c3
created_at: 2026-12-04T11:53:48.134582+08:00
updated_at: 2026-12-04T11:53:48.134582+08:00
---
## Trigger
需核实某具名制品是否存在于持久化审计面（action_trace、escalation/admission审计、merge queue条目、账本挂载字段），对目标做定点grep/读取返回零命中，且必须给出存在/缺席/不可验证三选一裁决时。

## Discriminator
该面能否被证实确实记录同类制品：面内已有同类阳性行，或同批对照一条已知存在的同类样本。对照也零命中即证明面盲——它的零命中不得计入缺席证据；对照命中而目标零命中，才是可采信的缺席。

## Short path
- 列出该制品类的权威面集合：trace日志、admission/escalation审计、queue条目、账本规范挂载字段（如lane行verify_ref）。
- 每个面只探一次；目标与已知同类阳性对照放在同一批命令中发出，一次往返同时取得两个结果。
- 读对照分流：对照命中→该面灵敏度成立，目标零即真实缺席；对照也零→标记该面盲，弃用其零命中，换下一敏感面。
- 聚合裁决：仅敏感面上的目标缺席+规范挂载字段为空（verify_ref空、无admission行、queue无条目）才支持缺席结论。
- 全部敏感面缺席→按fail-closed输出'视为未完成、需补办'，如实列已排查面清单与对照结果，然后停止。

## Stop conditions
- 任一敏感面命中目标：存在性已证，读取该回执内容即停止扩面。
- 对照命中且目标在全部权威敏感面缺席：缺席裁决成立，停止检索。
- 对照与目标双双零命中且无其他敏感面可判：输出'不可验证/fail-closed'并停止，不无限换面或重试同一grep。

## Verification
- 缺席结论必须同时引用：各面的对照校准结果+制品规范挂载点为空（账本verify_ref空、queue无对应条目），不得只凭单一grep零命中。
- 对照必须与目标同类制品、同一面、同一批探针；grep退出码1（零命中）、git退出码128（对象不存在）按证据事件解读并留存，不作为工具故障重试。

## Counterexamples
- 回执带coverage/range元数据、读取是有界部分覆盖：适用'部分覆盖下禁下不存在结论'的既有规则，本卡不覆盖该情形。
- 该面从未被见过记录任何制品（找不到任何同类阳性可作对照）：单次零命中证据力不足，不能宣布面盲，只能扩面或直接fail-closed。
- 对照与目标不同制品类型（该面只记录另一类事件）：对照零命中不能推出对目标类盲。
- 面本身是该制品唯一规范存储且已见同类记录（如lanes.jsonl刚读出其他lane行）：隐式对照已成立，零命中即缺席终局，无需额外显式对照探针。
