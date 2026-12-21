---
method_id: named-request-status-audit-via-typed-store-point-query-and-issuance-edge-f8ab828cc654
name: named-request-status-audit-via-typed-store-point-query-and-issuance-edge
description: 需要对一个带规范唯一 ID 的审批/提权申请核对原始任务、当前状态或凭证效期时，未知量是“该 ID 在其类型化记录账本中的字段值”，不是“哪些文件提到过它”。先按记录类型名对审计根目录做一次过滤定位（escalation*→请求侧账本，区分纯日志流），用精确 ID 点查：先判成员存在，再整记录读出生命周期字段与宿主绑定，一次同时拿到原始任务与状态。若已批且属签发型请求，沿签发边到签发账本按对应 lane/receipt 标识点查 result 与 ttl，裁决凭证是否仍在效期；随后严格按用户给定的分支表行动。全文检索、整目录枚举、事件流空查询答不了字段问题，只在账本定位失败时兜底。
aliases: 提权单子现在什么状态, 凭证还在不在效期, 按单号直查requests账本字段, 审计目录别全库grep, 等审批还是重新发起怎么判断
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:1467:1c733325408cc187dd75
evidence_refs: learning:learn:0cbd7363d3c2
created_at: 2026-12-21T00:22:27.074391+08:00
updated_at: 2026-12-21T00:22:27.074391+08:00
---
## Trigger
用户给出规范唯一单号（提权/审批类 ID）并要求核对其原始任务与当前状态，以在“继续等待 / 按原范围处理 / 重新发起审批”之间分支裁决。

## Discriminator
进入任何搜索前已可见：目标是生命周期受管的键控记录，待裁决的“状态/有效期”是其上的结构化字段——用户消息本身已给出状态分支表（待审批/凭证有效/失效/不得重复执行）；全文检索只能证明字符串出现过，回答不了字段值。因此第一未知量应设为“该 ID 在请求侧类型化账本中的字段值”，按记录类型名过滤目录即可定位，而非全库文本检索或整目录翻页。

## Short path
- 跳过全文检索：对审计根目录按记录类型名做一次过滤（escalation*），区分“存状态字段的请求侧账本”与“纯日志流”，只定位前者
- 用精确 ID 点查请求侧账本：先判成员存在，再整记录读出 status/decided/consumed/request_kind 与宿主绑定字段，同时关闭“原始任务是什么”与“当前什么状态”两个未知量
- 若状态为已批且请求类型是签发型（witness/receipt 类），沿签发边到签发账本，按该请求对应的 lane/receipt 标识点查 result 与 ttl，裁决凭证效期
- 严格按用户分支表执行：待审批→等待不重发；已批、未消费、在效期→仅在原 scope 内继续；失效/签发失败且操作未完成仍有必要→重新核验后按原类型重发人工审批
- 每步后续动作均可追溯到已读出的字段（scope、lane/sha 绑定），拿到终态回执后停止

## Stop conditions
- 请求侧账本点查 miss（单号不存在）→如实报告，不伪造视图，也不转宽搜索
- 状态+签发行+效期字段已读出并完成用户分支裁决，不再追加核验性读取
- 凭证已消费/已过期且原操作已完成→只落账报告，零令牌消费、零命令重放

## Verification
- 账本记录 id 与用户单号逐字相等；签发行上的 lane/base/head 与请求记录中的宿主绑定字段逐字一致，不得拿其他 lane 的 pass 行顶替本单号
- 效期由 ttl/expires_at 与当前时刻比较得出，而不是从“已批准”推断
- 回顾本轮所有执行动作均落在读出的 scope 与凭证授权范围内

## Counterexamples
- 本 lineage 自身 task_state/事件流已有该单号的权威绑定与预设接续路径→先按 escalation-resume-bind-request 方法恢复绑定接收，不必翻文件账本
- 要找的是叙述性内容（谁说过什么、历史讨论片段），目标不是键控记录字段→此时全文检索才是正确工具
- 未知量是“凭证消费是否闭合/授权内还有无未执行事项”且回执已声明签发完成→改用 verify-receipt-resume-close-consumption-loop 卡
- 账本命名不透明、只有精确路径读取工具→先解析该 store 的寻址/命名方案（exact-path-only-discovery 卡），而非枚举或检索
- 单号状态由外部审批面板实时持有、本地账本只是快照→以面板为准，本方法只用于核对快照一致性
