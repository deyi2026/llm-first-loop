---
method_id: closure-gate-block-resolve-contract-at-definition-surface-before-retry-ca159b810c70
name: closure-gate-block-resolve-contract-at-definition-surface-before-retry
description: 受管记录的收口写被带机器可读 reason_code 的门禁拒绝时，不要换引用格式、抄已完成样例继续盲试：reason_code 是实现源码里的字面串，而工作区本身就是 loop 体系镜像，验收合同的权威定义一次定向检索可达。先读门禁规则与官方出口清单，再按出口行动。本集出口为：零任务图 Goal 把已真实完成的交付逐项登记为任务（acceptance 原文即逐项证据，evidence_required=false，不伪造），逐项 done 后 complete；未验缺项如实写入收口理由留痕，不 waive。
aliases: complete 被证据门挡住怎么办, 把已完成工作登记成任务再收口, 跨 run 证据引用被判未授权, 去源码里查门禁规则再重试, 空任务图 goal 的正式完成走法
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:3246:f3a0a63e68e509c7c648
evidence_refs: learning:learn:cb3be80122e2
created_at: 2026-12-01T11:45:22.744575+08:00
updated_at: 2026-12-01T11:45:22.744575+08:00
---
## Trigger
对受管 Goal/记录做终局写（如 update_goal complete）时，门禁以 reason_code（unsupported_ref / unresolved_or_not_authorized / evidence_below_threshold）拒绝，且该门禁属于本地代码库内可检索的自身体系。

## Discriminator
首次被拒时即已可见：被拒回执给出字面 reason_code 并点名工具（update_goal/终局证据门），而该门禁的实现就在本工作区镜像中——验收语义是本地可读事实，一次 grep 可达；继续重发任何格式的自报 refs 都是在未知合同上盲采样。

## Short path
- 先核实质：逐字读点名的验收 JSON 与两个 Goal 记录，确认『实质完成、状态未翻、任务图为空』。
- 首次被拒后停止盲试：以 reason_code 字面串定向检索门禁实现（goal_gates.py），读出证据校验规则与官方出口清单。
- 规则显示空任务图 complete 需 verified 自报 refs（跨 run 引用判未授权）或『建任务图推进后收口』——选后者：把已真实完成的交付逐项登记为任务（acceptance 原文即证据），in_progress→done。
- 带全 done 任务图正式 complete；未验缺项如实写入收口理由，不 waive、不伪造证据。
- 收口成功即停止，不做确认性重读。

## Stop conditions
- 门禁规则文本与官方出口清单已读到，且与本次被拒的 reason_code 对应
- 实质证据已由权威来源（点名验收 JSON、goal 账本记录）确认
- complete 写入成功且任务图全 done

## Verification
- 收口回执显示任务图 N/N done 且 goal → complete
- 全程被拒写尝试 ≤1（不出现格式试错序列）
- 缺项保留在收口理由中留痕，全程无 waive、无未授权 refs
- 所登记任务与已核实质一一对应，无凭空条目

## Counterexamples
- 门禁是外部托管服务、本地无实现源码：应读其错误文档/重试语义，grep 本仓无意义
- reason_code 已直接点名缺失字段且取值可从上下文机械填充：按『拒绝原因=合同差分』直接补齐重发即可，无需读源码
- 本地源码与线上部署门禁版本可能漂移时，先绑定部署版本再引用源码规则，否则源码结论会误导
- 已有真实人工授权的 waive 出口：直接走人工出口，不需要登记任务图
