---
method_id: classify-gate-remediation-against-run-mandate-hold-or-reissue-4bc632a2d3db
name: classify-gate-remediation-against-run-mandate-hold-or-reissue
description: 受管门禁返回 accepted:false 且 reason 是确定性前置条件并点名补救动作（如基线锚非祖先要求先 rebase/merge 对齐）时，先把补救与本次授权边界对表再行动：补救可在本次调用内补齐（补字段/参数）→按合同差分补齐后重发一次；补救是任务书明令禁止的动作（如'不在此Run rebase/merge'）→不重发、不自行补救、不换措辞重复申请，改用最小只读探针核实拒绝所依据的事实（祖先关系/差异文件/路径重叠），然后 HOLD 原样上报：拒绝理由逐字引用+已核事实+未发生动作清单+带后果的选项菜单，交用户裁定。确定性拒绝重发同一调用不产生新信息。
aliases: 门禁要求先rebase但本次禁止改基线, 准入被拒后该重发还是上报HOLD, 推送审查因分支基线落后被拒, 拒绝原因点名的补救超出本次授权, 硬性拒绝不重复申请原样上报
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:a25db5e4-c10c-45aa-a9d0-736441c2742d:33:40ffbb63c90add7e43a9
evidence_refs: learning:learn:1fa2109c2ee8
created_at: 2026-11-29T15:17:29.130328+08:00
updated_at: 2026-11-29T15:17:29.130328+08:00
---
## Trigger
review_admission start 这类受管门禁发起调用返回 accepted:false，reason 为自描述的确定性前置错误码并给出具体补救指令（如 review_base_behind_main_rebase_first：先 fetch+rebase/merge 对齐基线再重发）

## Discriminator
拒绝回执点名的补救动作与任务书约束的关系，两份当时已知文本即可判定：调用内可补齐=重发分支；需执行本次被明令禁止的动作=HOLD 分支。辅证：拒绝声称的拓扑事实（origin/main 非 HEAD 祖先、远端分支不存在即 first push、原 base 8c0efb65）在先前的只读核验回执中已可见，可只读复核

## Short path
- 读拒绝 reason，机械提取错误码与其要求的具体补救动作
- 与任务书禁止清单/授权范围对表：该补救能否在本次调用内完成？
- 可补齐→按 reason 补齐后重发一次；需被禁动作→不重发、不执行、不重复申请
- 用一条只读命令复核拒绝依据的拓扑（rev-list --count 双向计数 + 三点 diff --name-only），顺带核实'路径无重叠'类断言是否成立但与门禁判据无关
- HOLD 原样上报：逐字拒绝理由、已核事实表、未发生动作清单、补救选项及各自后果（HEAD SHA 必变、ratchet delivery_base 变化、是否需重跑门禁），结束等待用户裁定

## Stop conditions
- 已取得真实 qualification PASS 且候选未变，进入执行腿
- 用户对补救路径（rebase 或 merge）作出授权，按其选择重新发起审查
- 只读复核完成且决策菜单已呈报——本 run 内不再有任何写入或重发动作

## Verification
- 拒绝理由逐字引用不转述；'未做清单'（未rebase/merge/fetch/push/未重跑门禁）与动作轨迹一致
- 只读探针数字与拒绝原因吻合：main 侧独有提交数、HEAD 侧独有提交数、三点差异文件、与本分支改动文件的交集——证明内容无重叠但门禁判的是拓扑祖先关系，两者不可互换
- 先验可程序化：对 first-push 的 git_push 门禁，start 前先跑 merge-base --is-ancestor <远端默认分支> HEAD；非祖先即可预测确定性拒绝，提前上报而非烧掉一次被拒调用

## Counterexamples
- 补救只是补字段/改参数/调整 scope（调用内可完成）→不适用本卡：按'拒绝原因即合同差分'补齐后直接重发
- 禁止清单只覆盖交付动作（如禁 push main、禁合并），而补救是本地分支对齐且未被点名禁止→先执行对齐再重发，此时 HOLD 属 premature
- 拒绝是瞬态/排队类（timeout、pending、容量）而非确定性前置→有界等待重试，不判终局不上报菜单
- 门禁 accepted:true 仅附警告→不是拒绝，继续走执行腿
- 用户约束只冻结 tree 内容且补救可证树内容不变、动作本身未被禁止→可执行补救后重发，不需要用户逐次裁定
