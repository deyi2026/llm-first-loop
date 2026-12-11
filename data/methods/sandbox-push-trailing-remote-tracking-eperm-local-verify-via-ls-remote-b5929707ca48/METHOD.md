---
method_id: sandbox-push-trailing-remote-tracking-eperm-local-verify-via-ls-remote-b5929707ca48
name: sandbox-push-trailing-remote-tracking-eperm-local-verify-via-ls-remote
description: 沙箱受管 git push 退出码 0 但输出尾部出现 refs/remotes 的 update_ref/EPERM error 时，不要读成推送失败、更不要重推：先看 stderr 是否已有 `To <url>` 加 `old..new 分支->分支` 的远端推进线（有即远端已接受更新），再把 error 按目标路径归因到本地主仓 .git 的 .lock 写入被沙盒拒（横幅只允许写工作区与缓存目录，主仓 .git 不在内）。随后用 git ls-remote 只读查询远端精确 SHA，与推送对象一致后报告成功并附注本地跟踪分支未更新。error 若属远端拒绝类（failed to push some refs / non-fast-forward）则完全不适用。
aliases: 推送末尾报 error 还算成功吗, 沙箱里 git push 后远程跟踪分支更新失败, 远端已推进但本地报 Operation not permitted, 推送后核验远端分支精确 SHA, 尾部报错要不要再推一次
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5182:a4d3cad19984a8eedfb0
evidence_refs: learning:learn:41cde9b0bad6
created_at: 2026-11-27T19:36:43.656694+08:00
updated_at: 2026-11-27T19:36:43.656694+08:00
---
## Trigger
沙箱环境内执行受管 `git push` 得到退出码 0，但输出尾部出现 `error: update_ref failed for ref 'refs/remotes/...' ... Operation not permitted` 之类的本地引用更新失败，需要判定这次推送是否真正成功时。

## Discriminator
同一输出的 stderr 在 error 之前已含 `To <remote-url>` 与 `old..new <branch> -> <branch>` 远端推进线（说明远端已接受更新），而 error 的目标路径是本地主仓 `.git/refs/remotes/*.lock` 且为 EPERM——失败仅限本地 remote-tracking ref 写入，与远端传输无关；且每条回执横幅已声明沙盒只允许写工作区与缓存目录。这些事实在判定时点已全部可见。

## Short path
- 分类读取 push 输出：退出码与 pre-push 扫描结果先确认传输是否启动成功
- 在 stderr 中找 `old..new` 远端推进线，回答未知量「远端是否已推进」
- 把尾部 error 按目标路径归因：本地 refs/remotes 的 .lock EPERM → 仅本地副作用，不影响远端（回答「error 是否影响远端」）
- 不重推；用 `git ls-remote origin <精确ref>` 只读查询权威远端 SHA（回答「远端精确值是什么」）
- 比对远端 SHA 与推送 src commit / worktree HEAD 精确一致后报告成功，附注本地跟踪分支未更新及其无影响

## Stop conditions
- ls-remote 返回的 SHA 与推送对象精确一致 → 推送确认成功，停止
- ls-remote 未含该 ref 或仍是旧 SHA → 推送未生效，按失败事实报告原因，不盲目重推

## Verification
- 权威远端源（ls-remote）返回的精确 SHA 与 push src commit、worktree HEAD 三方一致
- 报告中明确尾部 error 的归因（本地沙盒写拒、仅 remote-tracking ref）并确认未发生重试或绕过

## Counterexamples
- error 为远端拒绝类（failed to push some refs、non-fast-forward、protected branch）→ 推送确实失败，本方法不适用，绝不能宣布成功
- 输出中没有 `old..new` 远端推进线、只有本地 error → 远端是否接受未知，必须先 ls-remote 核验再下结论
- 非沙箱环境或横幅未声明写限制时出现 refs/remotes 锁失败 → 可能是并发写或真实权限问题，按异常归因处理，不当成已知无害噪音
