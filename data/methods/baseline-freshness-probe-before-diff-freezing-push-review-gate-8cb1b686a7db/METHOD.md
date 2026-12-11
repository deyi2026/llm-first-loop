---
method_id: baseline-freshness-probe-before-diff-freezing-push-review-gate-8cb1b686a7db
name: baseline-freshness-probe-before-diff-freezing-push-review-gate
description: 向把送审 diff 冻结到远端默认分支（first-push 锚类）的审查/推送准入闸发起申请前，本地基线只是提交时刻快照：先用零成本只读探针（git fetch origin <默认分支> + git merge-base --is-ancestor origin/<默认分支> HEAD）核对基线是否仍是主干祖先；落后则先看主干新增提交与本地改动文件集的交集预测冲突，干净则 rebase 对齐，并核验改动面（文件集+hunk）与过闸快照逐文件一致后，以新树重发审查。若闸以自述原因拒绝，reason 点名的锚 SHA 与指令就是权威差分，按它对齐，不再猜测。省掉注定失败的准入调用与返工轮次。
aliases: 推送前对齐远端主干, 审查准入报基线落后, 送审被拦说先 rebase, 分支落后主干先同步再送审, 改基后确认改动面没变, 独审前核对基线新鲜度
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:8d6f6156-5148-4102-ab7a-116d9cea7d4a:287:335a5267998ef2013743
evidence_refs: learning:learn:5f15f2ce1e8f
created_at: 2026-11-28T21:30:25.803646+08:00
updated_at: 2026-11-28T21:30:25.803646+08:00
---
## Trigger
即将对『diff 冻结在远端默认分支（first-push 锚）』的审查/推送准入闸发起申请，而本地分支基线是提交时刻的快照、远端为多人共享主线；或该类闸已返回 accepted:false 且 reason 自述基线落后须先对齐（*_rebase_first 类错误码）。

## Discriminator
当时可见事实：① 闸合同把送审 diff 锚定远端默认分支，而 git log 回执已显示本地基线=提交时刻的父提交（本集 1bea6c377），距提交已流逝时间且其他 goal 在并行走 PR——基线是否仍为主干祖先未知，但 fetch 只读零成本、可先探明；② 拒绝一旦发生，reason 点名的锚 SHA（本集 ccde315ce225）加『先 fetch+rebase』即权威差分，无需再定位或猜测对齐目标。

## Short path
- 发起审查前：git fetch origin <默认分支> && git merge-base --is-ancestor origin/<默认分支> HEAD，一次只读判定基线新鲜度
- 探针为假：先读 fetched log，比对新增提交与本地改动文件集的交集，预测 rebase 冲突风险
- 无交集→git rebase origin/<默认分支>，记录新 HEAD；有交集→先出冲突方案再动
- 核验改动面等价：git diff origin/<默认分支>...HEAD 的文件清单与过闸快照逐文件一致（本集 6 文件不变）
- 以对齐后的树重新发起审查→push→PR；此后每次消费闸回执前核对 HEAD==回执绑定值

## Stop conditions
- 探针显示 origin/<默认分支> 仍是 HEAD 祖先：直接发起审查，不做任何 rebase
- rebase 后改动面与过闸快照不一致：停止重发，先重走内容门禁或重审
- 主干新增提交与本地改动文件集相交：不盲 rebase，先冲突解决或上报
- 已取得 accepted 的审查回执且其绑定树==当前 HEAD：进入 push，停止对齐动作

## Verification
- merge-base --is-ancestor 返回真，或 rebase exit=0 且新 HEAD 已记录在案
- diff 面逐文件比对：文件数与清单和门禁通过时完全一致（本集 6 文件不变）
- 最终审查/推送回执 accepted:true 且绑定的 commit SHA==当前 HEAD

## Counterexamples
- 探针通过（基线已是主干祖先）：直接送审；此时 rebase 反而徒增 SHA 变更，使旧门禁/审查绑定失效
- 闸不按远端默认分支冻结 diff（显式 path 集或本地树 scope）：基线新鲜度与该闸无关，不套用
- 主干新增提交与改动文件相交或同文件异 hunk：需要冲突裁决流程，不套用『干净 rebase』预期
- 分支已推送或受保护、禁止改写历史：用 merge 而非 rebase 对齐基线
