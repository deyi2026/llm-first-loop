---
method_id: resolve-branch-position-claims-from-named-refs-not-checkout-head-859e2652e12f
name: resolve-branch-position-claims-from-named-refs-not-checkout-head
description: 多 worktree/多检出仓库中，凡要下『main 是否前进、包含什么、是否触及本 lane 登记路径』的基线或冲突面结论，必须对命名引用求解：git rev-parse refs/heads/main，与 lane base 做 merge-base/is-ancestor，diff --name-only 后与登记路径求交集。当前检出区的 HEAD 不是任何分支位置的证据——它可能是 detached、他分支或过期；abbrev-ref HEAD 打印字面 HEAD 即分离信号，该哈希不得当作 main 的 tip，更不得据此断言冲突。每个分支位置结论都须携带 refs 指针值与 diff 文件清单作证。
aliases: 分离头指针被当成 main 最新位置, 怎么判断主线有没有前进, 根检出区到底是哪个分支, 误以为 main 动了我登记的文件, 多 worktree 基线冲突怎么算
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:3164:86c1f5ad99d94bf46361
evidence_refs: learning:learn:63c55a9b06b7
created_at: 2026-12-05T18:33:50.614820+08:00
updated_at: 2026-12-05T18:33:50.614820+08:00
---
## Trigger
仓库含多个 worktree/检出区，任务要求评估基线或冲突面（main 是否前进、是否触及本 lane 登记路径、能否安全合并），而手头关于 main 的信息只有当前检出区的 HEAD/分支输出。

## Discriminator
git rev-parse --abbrev-ref HEAD（或 symbolic-ref --short HEAD）输出的是字面 `HEAD` 而非分支名：当前检出处于 detached 状态，其哈希不属于任何分支。本集该输出在误判发生前就已在回执中可见——标签写着 main，值却是一个游离哈希，而非分支名加 main 指针。

## Short path
- 要下分支位置/冲突结论前，先解析符号引用：abbrev-ref HEAD；打印字面 HEAD ⇒ 分离检出，弃用该哈希做任何分支断言
- git rev-parse refs/heads/main 取主线权威 tip（需与远端比较时另取已钉定的 refs/remotes/<远端>/main）
- 对 lane base 跑 merge-base --is-ancestor 与 git diff --name-only <base>..refs/heads/main
- 变更文件与本 lane 登记路径求交集得到冲突面；交集为空即报告『main 未前进/零冲突』，基线核验到此为止
- 随后再按 id 直读具名制品（各 pending help JSON），逐条回复/关闭

## Stop conditions
- refs/heads/main 等于 lane base（或 is-ancestor 为真）且 diff∩登记路径为空 ⇒ 无冲突面，基线问题终结
- 一旦看到分离信号，不再从任何检出哈希推断分支位置，后续全部改走命名引用查询
- 凡『main 前进/触及文件』的断言，必须先拿到 refs 指针回执与 diff 文件名；缺任一即不下结论

## Verification
- 报告中的 main 哈希与 git rev-parse refs/heads/main 回执逐字一致，而非任何检出区 HEAD
- detached 判定与 abbrev-ref/symbolic-ref 原始输出一致（字面 HEAD）
- 冲突面结论附 diff --name-only 具体文件清单及与登记路径的交集结果（零重叠也要显式声明）

## Counterexamples
- 当前检出区就在 main 分支上（abbrev-ref 打印 `main`）：其 HEAD 合法等于 main tip，直接使用即可，本卡退化为普通读指针
- 问题是『远端是否已更新/要不要 push』：权威是钉定的远端引用而非本地 refs/heads/main，应走远端钉定流程，不套本卡的检出区侧
- 问题是『运行中服务加载哪一版/某能力是否生效』：需要执行者/加载绑定的实测三角验证，refs 解析回答不了运行时绑定
- 只浏览某检出区自身内容、不发表分支位置断言：用它的 HEAD 完全正常，无需绕 refs
