---
method_id: delete-merged-branch-anchor-merged-check-at-main-not-detached-head-6e9a874a41cf
name: delete-merged-branch-anchor-merged-check-at-main-not-detached-head
description: 多 worktree 共享仓库的合并后收尾中删除 lane 分支时，git branch -d 的『已合并』裁决锚点是当前 HEAD；主工作树 detached 在旧提交（HEAD≠refs/heads/main）时该裁决会系统性误报『未合并』。被拒时既不应把拒绝当事实接受，也不该跳过验证直接 -D：先 git merge-base --is-ancestor <branch> main 显式锚定 main 复核，exit 0 才可受控强删，非 0 即真未合并必须停。与合并场景共用『祖先分析须锚 refs/heads/main』这一 git 语义，但动作契约不同：这里是『验证后受控强删』，不是引用快进合并。
aliases: 删分支被告知没合并过, git 删旧分支退出码 1, 强删分支前确认已合入主干, 合并收尾的残留分支清理, 明明合并过却报未合并
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:1839:befc203134b5abac463b
evidence_refs: learning:learn:acc3b626f4d3
created_at: 2026-12-19T20:26:39.971810+08:00
updated_at: 2026-12-19T20:26:39.971810+08:00
---
## Trigger
多 worktree 共享仓库的合并后收尾：要删除一个会话回执/lane 终态已判定『已并入 main』的分支（或任何合并性尚需裁决的待删分支），而 git worktree list 已显示主工作树 detached 在旧提交上。

## Discriminator
branch -d 报『未合并』被拒的当下，两个事实已在手：①worktree list 显示主工作树 detached 于旧提交（HEAD 落后于 refs/heads/main）；②回执已断言该分支/lanes 已并入本地 main。二者冲突即把候选空间从『分支没合/删错对象/历史丢失』收窄到『-d 的合并裁决锚在过时 HEAD 上』——换 main 作锚复核即可裁决。

## Short path
- 从回执与已恢复证据确定待清理对象（worktree 路径、分支名），不重放已结算调用。
- 一次性前置验证：目标 worktree 干净 + git merge-base --is-ancestor <branch> refs/heads/main 显式锚 main 判合并性，不采信基于 HEAD 的内建裁决。
- 验证 exit 0 ⇒ git worktree remove 后 git branch -D；exit 非 0 ⇒ 分支真未合并，停止一切破坏性动作。
- 复核后收尾：worktree list 与 branch --list 不再含目标、main tip 未变、被删提交仍从 main 历史可达、lane/队列回执保持终态。

## Stop conditions
- main 锚定验证通过且删除后复核一致（对象消失、main 不动、终态回执不变）→ 收尾完成即停。
- merge-base --is-ancestor 非 0（真未合并）→ 禁止升级强删，转保留或人工裁决。
- 触及他人 in-flight lane 或需 push 等未授权动作 → 不执行，列为待授权项汇报。

## Verification
- -D 的回执之前必须存在 merge-base --is-ancestor <branch> refs/heads/main 退出码 0 的记录。
- 删除后 git worktree list / branch --list 均不含目标，rev-parse main 与删除前一致。
- 被删提交仍可从 main 历史到达（branch --contains 或 log 抽查），lane 终态回执保持 merged。

## Counterexamples
- 主工作树正常检出 main 且为最新：-d 的锚点并未过时，其『未合并』结论可信，按其提示处理即可，勿套本方法强行 -D。
- merge-base --is-ancestor 返回非 0：『误判』假设被证伪，分支确含未合并提交，任何强删都禁止。
- HEAD detached 但恰好指向 main 当前 tip：-d 与 main 锚定等价，判别条件不成立。
- 目标是他人 live lane 的分支或含未推送独有提交：不属于已合并收尾，fail-closed 不动。
