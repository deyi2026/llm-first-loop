---
method_id: gate-requirement-resolve-via-served-contract-not-source-sweep-64296828bdea
name: gate-requirement-resolve-via-served-contract-not-source-sweep
description: 受管合并/审批流程中，闸或 plan 回执抛出命名要求（required/test_scope/资格类字段）时，'谁消费它、如何满足'先从已在手的运行时契约面求解：runtime 下发的工具 schema 描述逐项列出闸的真实消费物（审查义务、Host 凭证、机检清单），回执自带 policy/mode 字段与任务指令的满足条款补充语义。契约面未列出的要求是待满足项，不是待考古的代码执行点——直接用已取得的凭证作满足材料，继续正式流程。仅当契约面缺失、矛盾或闸以该要求实际拒绝时才做代码发现，且必须锚定真实运行版本。
aliases: 门禁多了个检查项该不该去翻源码, plan里的required怎么算达标, 风控字段别为它做全库搜索, 工具文档没提的门禁条件, 合并前资格先对清单再补凭证
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6323:cb450f4f441e9ca20c58
evidence_refs: learning:learn:1b237067cf6b
created_at: 2026-12-06T18:03:57.597134+08:00
updated_at: 2026-12-06T18:03:57.597134+08:00
---
## Trigger
受管合并/审批任务中，闸工具或其 plan 回执输出命名要求字段，需要判定'该要求由什么消费、如何满足、是否阻塞下一步'；尤其当 runtime 已同时下发相关闸工具的 schema 时。

## Discriminator
进入搜索前已在手的契约面：①runtime 逐个下发的闸相关工具 schema 描述已完整枚举合并闸的实际消费物（独审义务生命周期、Host verify_receipt、S1 机检），且均不含该命名要求；②plan 回执自身带 policy/mode 字段（如 shadow/observation 语义）表明该字段属风险观察层；③任务指令已写明满足条款（可信资格核验/复用、不重复有效全量测试）。三者共同把'代码哪里执行'缩成'用在手凭证即满足'。

## Short path
- 把闸回执的每个命名要求对照已下发 schema 的消费清单逐项标注：已覆盖/未覆盖
- 已覆盖项直接绑定已在手凭证（审查 PASS/ref、机检 verdict、有效资格回执及其哈希绑定）作为满足材料
- 未覆盖且不阻塞下一步的项，记为报告性满足（引 policy/mode 字段与指令条款），继续下一步正式动作，不开代码考古
- 仅当契约面沉默、矛盾，或闸以该要求命名实际拒绝时，才做发现——且锚定到真实运行版本的代码，不是本地 checkout
- 契约面所列消费项全部有对应回执即停，不再为报告补充做源码级求证

## Stop conditions
- 契约面列出的全部闸消费项均有有效回执 → 立即进入下一步正式动作
- 出现以该要求命名的真实拒绝 reason_code → 切换为运行版本锚定的执行点诊断（这是换轨条件，不是继续宽搜索的理由）

## Verification
- 每个满足论证可指向可复读的在手工件：schema 描述原文、回执字段、资格回执与完整性哈希绑定，其他 session 可独立复查
- 全程未对'契约已回答的问题'发起内容搜索；任何代码 grep 须先证明契约面不足，且已锚定运行版本
- 闸最终放行回执（机检 verdict、verify_ref、merge receipt）与各满足材料一一对应，无悬空要求

## Counterexamples
- 闸真实拒绝且 reason_code 命名该要求：契约推断被证伪，必须检查运行版本的真实执行点，不得用 schema 沉默当'不消费'的证据
- runtime 未下发任何相关工具 schema/契约文本，而该要求阻塞下一步：契约优先无 substrate，直接做版本锚定的发现
- 未知量是'运行中服务实际加载哪版代码/能力是否已生效'：属运行时绑定问题，用进程/代码/能力绑定探针回答，契约阅读回答不了
- 交付物本身要求给出执行点的代码位置或审计级定位：定位代码就是任务本体，不适用跳过
