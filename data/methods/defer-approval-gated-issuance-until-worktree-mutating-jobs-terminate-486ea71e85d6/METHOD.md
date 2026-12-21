---
method_id: defer-approval-gated-issuance-until-worktree-mutating-jobs-terminate-486ea71e85d6
name: defer-approval-gated-issuance-until-worktree-mutating-jobs-terminate
description: 需要人工批准的一次性门控签发由门合同以 fail-closed 前提（如分支无未提交/未跟踪文件）把关时，前提必须按『当前已终态为真』核验，不能按『马上会为真』发起：全量门禁/测试等改写型作业在同 worktree 运行期间会持续产生临时文件，重叠窗口内发起签发必被清洁性检查拒绝，已消耗的人工批准作废、需作废重发，人工成本不可回收。顺序：改写型作业跑到终态 → 清洁复核为空 → 再请求批准并发起签发。
aliases: 测试还在跑就让人批准, 批了却报分支脏签发失败, 作废重发白耗一次人工批准, 等门禁出结果再找人批, 批准和全量测试撞车
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:957:94815be8661bfd183566
evidence_refs: learning:learn:46136a88ca96
created_at: 2026-12-21T08:07:32.916310+08:00
updated_at: 2026-12-21T08:07:32.916310+08:00
---
## Trigger
要发起需人工批准且批准即消费的一次性门控签发，其门合同声明『分支干净、未跟踪文件先处置、禁止夹带』为 fail-closed 前提；此时同一 worktree 内仍有会写临时文件的全量门禁/测试作业在运行，或刚结束尚未复核清洁状态。

## Discriminator
当时已读到的门合同文本明示未提交/未跟踪文件必须先处置、禁止夹带（签发前置）；同时全量测试运行窗口内必然产生临时/未跟踪文件。两个已见事实叠加即判：签发与改写型作业时间重叠时，前提此刻必为假（回执失败码形如 lane_worktree_dirty），批准必被浪费。判断量＝改写型作业是否已达终态、且 git status --porcelain 此刻读数为空。

## Short path
- 读任务状态与 merge-review-gate 合同：未知量＝签发需要哪些前提 → 得到 lane 登记、独立审查、干净分支、落盘回执四项义务
- 提交分支产物（修复+提交清单+验证文档）并登记 lane（base/head 冻结）：未知量＝候选是否可指认
- spawn 独立审查子代理取得 PASS 回执：未知量＝审查资格凭证
- 运行全量门禁并等待终态 exit 0：未知量＝全量门禁是否通过
- 终态后复核 git status --porcelain 为空：未知量＝签发前提此刻是否为真
- 仅在前提为真时发起人工批准+签发，随后队列提交、ff 合并、落回执收口

## Stop conditions
- 全量门禁 exit 0 且清洁复核为空后即可发起签发，不再追加验证动作
- 签发仍报清洁性失败时，转查其他并发写入者并报告精确回执，不盲目重发批准请求

## Verification
- 发起批准请求前留痕 cleanliness 复核（porcelain 0 行）作为发起依据
- 核对签发回执不含清洁性失败码；若旧请求已作废，留痕作废与新请求的对应关系
- 全量门禁回执与 lane 冻结的 head 绑定一致，确认对当前候选有效

## Counterexamples
- 只读/计划型门禁动作（明示不签发、不改 lane 状态）与改写型作业并行无害，不必为此串行等待
- 门合同不以工作区清洁为前置（仅审已提交 diff 或凭证绑定）时，重叠运行不增加失败面，无需推迟签发
- 污染源在本会话控制之外且无法终止（他人 live lane、外部进程）时，等待无效，应按『确定性失配即 HOLD』报告精确缺口，而非单方面推迟本会话动作
