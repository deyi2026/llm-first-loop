---
method_id: reanchor-pinned-verify-anchors-to-own-receipt-before-self-terminating-ac-49d8c548b2fd
name: reanchor-pinned-verify-anchors-to-own-receipt-before-self-terminating-action
description: 会终止当前进程的受管动作（publish→restart 类）由新进程按交接状态执行事后核验时，交接状态里钉死的核验期望值（具体 git_head/期望代数）可能已因共享基准被并发推进而过期。执行前把这些锚当作『写作时刻断言』逐一与当前权威面（HEAD、service status）比对：基准前进→先 merge-base --is-ancestor 确认已合入能力保留，再把核验锚改绑为『本动作自身回执产出的值』并重写交接状态；基准未动→原样执行。防止新进程拿历史 SHA 硬比新代 head 造成误判失败与无谓考古重验。
aliases: 重启后 git head 对不上就误判失败, 别人推了 main 之后交接文档过期, 续跑计划里的旧提交号还作数吗, 发布重启前先刷新 head 期望值, 新进程按老回执核验报错
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:987:01ae2dc93579bf0abaf6
evidence_refs: learning:learn:89a52991ac7d
created_at: 2026-12-09T13:00:46.716193+08:00
updated_at: 2026-12-09T13:00:46.716193+08:00
---
## Trigger
接续/发布场景中，交接状态或既定计划把『动作后核验』钉在具体历史值（如重启后核实 git_head=某个合并提交、期望代数），而下一步动作（publish→restart）会终止当前进程、由新进程按该交接状态执行核验；同时本会话权威面输出已显示共享基准被并发推进（HEAD 出现钉死值之后的新提交）。

## Discriminator
交接状态里的核验锚是历史 SHA/历史代数，而当前已可见『基准已前进』的直接事实（HEAD 列表出现钉死值之后的新提交、status 显示运行代不符）——此时按旧锚核验必然失配；且一次 merge-base --is-ancestor 即可判定钉死的已合入能力是否仍保留（保留→只需重锚，不重做）。

## Short path
- 执行终止性动作前，从交接状态抽出全部动作后核验期望值（head、代数、凭证锚）
- 逐项与当前权威面比对：当前 HEAD 是否仍等于钉死值、期望代数是否仍为现行值
- 发现基准前进时，先做一次 merge-base --is-ancestor 判定已合入能力是否保留；保留则不重做、只重锚
- 把核验锚从写死的历史值改绑为『本动作自身回执将产出的值』（如 publish 回执的 git_head），并在执行动作前重写交接状态
- 执行动作；新进程按新锚核验，与回执一致即通过并停止

## Stop conditions
- 交接状态期望值与当前权威面一致（基准未前进）→ 按原交接状态执行，不重写
- 动作回执已产出且新锚（回执 git_head）核验一致 → 续接完成
- 祖先核验失败（钉死值不再是 HEAD 祖先）→ 退出本方法，转入能力丢失的重验/重做裁决

## Verification
- 重写后的交接状态中，核验锚来源是动作自身回执而非任何历史 SHA；重启后 service status 的 git_head 与 publish 回执一致才判 PASS
- merge-base --is-ancestor 输出确认旧合并提交仍为 HEAD 祖先（能力保留）
- 重锚须在终止性动作执行前完成，交接状态新旧版本可审计

## Counterexamples
- 基准未前进：HEAD 仍是钉死值或钉死值正是预期发布物 → 原交接状态仍有效，重写纯属浪费动作
- 钉死值是动作输入的当前事实而非历史推测（如 expected_generation=刚查到的现行代数）→ 不是过期锚，不改
- 动作不终止进程、无交接语义 → 过期锚当场修正即可，无需重写交接文档
- 钉死的旧提交已不是 HEAD 祖先（被 revert/覆盖）→ 不是重锚问题而是能力丢失，需另行裁决，不得只改锚掩盖
