---
method_id: reconcile-interrupted-run-done-set-from-world-terminal-faces-before-repl-b63bf8ed8395
name: reconcile-interrupted-run-done-set-from-world-terminal-faces-before-replay
description: 『继续』接续一个被中断的受管交付 Run、账本快照仍停在中间态（lane=verifying）时，第一未知量不是『怎么执行剩余阶段』而是『被中断的 Run 实际已完成到哪』。受管流水线的合并/部署若已发生，必然在世界侧留下带 lane 身份的权威终态：主干 merge commit 消息自带 base/verify_ref/reviewer/full_test 形式链、部署回执 git_head=合并提交、账本当前行 status=merged。先用三次一跳定点读对账出『已完成集合』，只执行真实剩余项；勿按快照状态重放下一阶段（如重做审查子代理），也勿把主干前进默认解释为需要 rebase 的基线漂移。
aliases: 继续上次被中断的任务先对账完成到哪一步, 账本还是中间态但主干已经前进, main前进了要不要rebase, 接手没跑完的Run先查合并是否已落定, 别急着重做审查先读merge提交消息
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1106:087905f209011cf8bd48
evidence_refs: learning:learn:d32a642dbbde
created_at: 2026-12-03T12:12:58.688240+08:00
updated_at: 2026-12-03T12:12:58.688240+08:00
---
## Trigger
'继续'接续被中断的受管合并/交付 Run；恢复出的账本快照仍显示中间态（如 lane status=verifying），而主干 git、部署面等世界侧可能在快照落账之后已推进；且中断点证据显示流水线晚段已就绪（审查链 PASS、门禁全绿、受管提交已产生）。

## Discriminator
主干 head≠lane base 的事实加上一跳读主干最新提交：若其消息含本 lane 身份形式链（lane id、base、verify_ref、reviewer PASS）且为 merge commit，即合并腿已完成；部署回执的 git_head/generation/restart_required 对应部署腿；账本该 lane 当前行 status 给出落账终态。三者恢复时即可定点读取；账本快照的状态字段本身不能裁决世界进度（快照可能早于合并落账）。

## Short path
- 恢复状态与 checkpoint，先定位中断点在流水线哪一段之后（本集：受管提交已产生、审查链与 R9 全绿，剩合并+部署）——只读，不启动任何重放
- 一跳读主干 head 与其最新提交消息（git rev-parse main + git log -1 main），核对消息是否含本 lane 身份形式链——裁决'合并是否已落定'这个唯一未知量
- 若含：读账本该 lane 当前行终态与部署面各服务 git_head/restart_required，对账出已完成集合；不含：才进入基线漂移→rebase/复用裁决分支
- 只对真实缺口行动：个别服务落后→按部署回执 current generation 重试收敛；护栏复测→用项目权威解释器（.venv）在部署同一代码树上跑
- 汇报已完成集合+显式剩余项（真人验收类），在代码侧全部有终态回执后停止

## Stop conditions
- merge commit 形式链、账本当前行、部署回执三面对账完成，剩余项清单已显式列出且不含可代码侧执行的项
- 每个代码侧剩余项都取得绑定终态的回执（账本 status=merged、各服务 verify ok/restart_required=false、护栏复测 passed）

## Verification
- merge commit 双亲=[base, 候选 head]、tree 与候选 staged tree 逐字节一致、候选 head 为其祖先（ANCESTOR_OK）
- 账本该 lane 当前行 status=merged 且 stale=false，与 merge commit 的 queue 记账一致
- 部署回执各服务 live git_head=合并提交、verify ok、restart_required=false
- 护栏/验收复测运行在部署同一代码树（tree 身份一致）且用项目权威解释器，回执含 passed 计数

## Counterexamples
- 主干新 head 的 merge 消息不含本 lane 身份、或候选 head 不在其祖先中——这是真基线漂移，转入 rebase/复用裁决，不得宣称已合并
- 中断点在流水线早段（审查未完成、门禁未绿）——世界面无可对账的终态，直接从中断处继续流水线
- 被中断动作是无回执的外部副作用（push 远端、外发通知）——世界面查不到，必须向用户/系统 of record 询问，不可对账推断为已完成
- 账本快照与世界面一致且均为中间态——对账只是确认未完成，正常按流水线继续，方法不改变行动分支
