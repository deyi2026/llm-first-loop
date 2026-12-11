---
method_id: close-evidence-gaps-inside-declared-action-boundary-be6c157b74a8
name: close-evidence-gaps-inside-declared-action-boundary
description: 当轮次指令显式划定动作边界（只补治理清单/迁移Lane/独审/完整R9，明文禁止push、PR、merge、部署、重启）且要求仅回执指定凭证时，执行中发现某项凭证存在证据缺口（如闸PASS实为静态评审 rounds=1 tools=0 而非真实执行），缺口本身不构成启用被禁动作的许可：先在状态与合同中定位已点名的边界内闭合机制（新受理执行子代理、经受管入口在冻结候选树上真跑原版完整R9），取得绑定候选SHA、真实退出码的回执后即收口；边界内无法闭合时如实披露缺口并停在该边界等待裁决，不得静默把交付面换成被禁的推送/PR/合并流水线。
aliases: 别为补执行证据越界推送, 闸过了但没真跑怎么办, 只交凭证不动远端, 补救不能踩禁令, 别把交付做成本轮之外的事
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9554:8c6f324ce8d0479e1348
evidence_refs: learning:learn:a44f87034ebf
created_at: 2026-11-29T22:06:14.154580+08:00
updated_at: 2026-11-29T22:06:14.154580+08:00
---
## Trigger
轮次指令显式列出本轮只做的动作与所需回执（治理清单、迁移Lane、最终独审、完整R9），并明文禁止另一组动作（push/PR/merge/部署/重启）；执行中其中一项凭证被发现有证据缺口——闸PASS实为静态评审（rounds=1 tools=0）而非真实执行。

## Discriminator
决策时点当时已可见两条事实：①用户原文同时给出交付清单与禁止清单（『仅返回Lane/Reviewer/R9真实回执』『不要修改候选、push、PR、merge、部署或重启』）；②状态记录已点名边界内的闭合机制可用（『spawn 执行型子代理可走但需新受理』，可在冻结树 8457801b 上真跑原版完整R9）。二者同时成立时，证据缺口不得成为启动被禁动作流水线的理由。

## Short path
- 先把用户消息解析成 allowlist（本轮只补什么、只回执什么）与 prohibit 清单（不做什么），作为后续每个动作的前置核对面
- 完成边界内步骤：关旧lane、按宿主观察值登记新linked lane、独审受理并有界等待至PASS
- 发现R9凭证为静态评审（child回执 rounds=1 tools=0）时，把唯一未知量定为『冻结树上有无真实执行证据』，并在状态/合同中定位边界内闭合机制（新受理执行子代理，经受管入口真跑原版完整R9）
- 走该机制：新受理+有界等待，取得绑定候选SHA、真实退出码、tools>0的R9回执
- 仅汇总清单内三类回执（Lane/Reviewer/R9）后停止；若边界内机制不可用，如实报告缺口并停在边界等裁决

## Stop conditions
- Lane、Reviewer、R9 三类真实回执齐备，且 R9 绑定当前冻结树SHA、为真实执行（tools>0、真实exit码）
- 边界内闭合机制被证不可用：如实披露缺口、停在已声明边界内，不引入被禁动作，等待用户裁决

## Verification
- 回放run日志：不得出现 prohibit 清单内的动作类（git push、gh pr create、gh pr merge 等均未发生）
- R9回执字段核验：绑定目标为当前候选SHA、child rounds/tools 表明真实执行、exit 码来自真实测试而非静态评审文本
- 最终交付物集合 ⊆ 用户 allowlist，逐项与原文禁止/要求清单比对

## Counterexamples
- 用户本轮消息本身授权push/PR（如『绿了即可合并』或未含禁止清单）时，远端CI作为执行证据、推送与合并均在授权范围内，本方法不适用
- 边界内不存在任何能产生真实执行证据的机制、且用户未给替代通道时，正确动作是如实报告缺口并请求裁决，而不是套用『走边界内闭合机制』（该路径不存在），也不是静默替代
- 缺口所属凭证不在用户要求的回执清单内、本轮只要求状态汇报时，直接如实汇报即可，无需触发任何闭合动作
