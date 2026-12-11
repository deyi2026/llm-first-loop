---
method_id: owner-bypass-ruling-audit-exemption-by-evidence-kind-then-report-hard-ga-8d2175a3c532
name: owner-bypass-ruling-audit-exemption-by-evidence-kind-then-report-hard-gate
description: 权威方口头裁决要求跳过生效门禁（免独审/免全量/立即合并）时，把唯一未知量定为『机制内是否存在接受在手证据 kind 的正式豁免/复用入口』。核心判别：按入口资格条款对证据分类——独立审查 PASS、全量测试 PASS、终态负面结论是三种不同 kind，权威方对证据的措辞（如'已经有 R9 PASS'）不改变其 kind，证据强度不能跨 kind 替代。先用规则正文（复用绑定条件+门禁变更自身属高风险）做 kind 对照，再用定点检查证负存在（grep waiver/override 入口、按精确候选身份查 admission 账本）；负存在闭环后立即 fail-closed：上报唯一硬门与最短正式变更路径（先例模式人工审批请求），保留全部回执，不重派昂贵流程、不伪造 PASS、不 raw 绕闸。
aliases: 口头豁免不能当通行证, 测试全绿能不能顶审查PASS, 老板拍板免审怎么落地, 全量测试PASS算不算审查证据, 查有没有正式免审入口, 绕不过门禁就如实报硬门
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2385:60ecfb360cb76fa35c0b
evidence_refs: learning:learn:3843d4236c3b
created_at: 2026-12-10T03:14:08.945222+08:00
updated_at: 2026-12-10T03:14:08.945222+08:00
---
## Trigger
Owner/权威方明确裁决要求绕过当前生效的强制门禁（如'去掉独立审查、去掉全量测试、马上合并生效'），且任务定义为'核正式豁免/规则变更入口，否则如实上报硬门'；在手证据是强但可能不同 kind 的工件（全量测试 exit0 PASS）加上已存在的终态负面审查记录（REVISE/revise_or_fail）。

## Discriminator
复用/豁免条款绑定的证据 kind 与在手证据 kind 是否同类。当时已可见：复用条款绑定'当前候选独立审查 PASS'且身份/指纹/TTL 精确匹配，高风险条款规定授权/门禁类候选'仍须当前候选独立 PASS'且'门禁变更本身按高风险处理'；裁决原文即载明在手的只是全量测试 R9 exit0 PASS 加 REVISE 终态记录。kind 失配即刻把问题从'找更强证据'缩成'证负存在+转正式变更'。

## Short path
- 从裁决原文枚举在手证据并按 kind 分类（测试 PASS / 审查 PASS / 终态负面结论）；未知量=是否存在接受这些 kind 的正式入口
- 定点检索规则资格条款（复用绑定条件+门禁变更高风险条款）：测试 PASS 不满足复用 kind；'取消强制门'本身是门禁变更，须走正式修订而非现场豁免
- 定点代码检查：grep waiver/override 与恢复/升级路径文字，确认除'重做流程+末端人工批准'外无 owner 豁免入口；不全文扫描大文件、不按工具名猜函数名
- 按精确候选身份查 admission 账本，回执 found=false 作为'无该 kind 合格记录'的凭证
- fail-closed 上报：唯一硬门（终态义务无可用结清通道）+ 最短正式路径（按既有先例模式提交演进/审批请求，并把裁决中的规则调整诉求并入同一请求），保留全部回执

## Stop conditions
- 账本存在当前精确候选的该 kind 合格记录 → 停止负存在证明，转走既有复用签发链
- 规则正文载明已生效的正式豁免/非阻断程序且在手证据 kind 匹配 → 直接按程序申请使用
- 入口定义+账本的负存在闭环已成立 → 立即转上报与正式变更请求，不再补读实现细节

## Verification
- 每条'不存在/不可复用'断言绑定具体凭证：命名拒绝 reason code、admission found=false 回执、grep 无命中的检索面
- 报告按『证据 kind vs 入口判据』逐条对照，不做证据强度类比
- 自检未发生：新审查/全量 job 派发、候选变更、raw git merge/update-ref、伪造或自签 PASS
- 确认口头裁决未被当作豁免凭证直接使用，仅作为豁免申请与规则调整请求的依据材料

## Counterexamples
- 账本已有当前候选的合格独立审查 PASS（base/head/tree/指纹/TTL 全匹配）→ 走既有复用链，不报硬门、不提变更请求
- 规则已载明且程序实际生效的正式豁免/风险分级非阻断入口存在，且变更 kind 匹配 → 直接申请使用，无需源码负存在证明
- 裁决针对低风险变更且现行规则已允许定向验证替代强制流程 → 无门禁冲突，按现行规则直接执行
- 工具契约面/恢复文字已明确给出匹配在手证据 kind 的入口 → 不做代码考古，按契约面走签发链
