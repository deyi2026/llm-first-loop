---
method_id: cross-tree-check-enoent-means-path-anchor-error-not-content-mismatch-08b18e39dc32
name: cross-tree-check-enoent-means-path-anchor-error-not-content-mismatch
description: 把位于一棵树（如主仓 deliverables）的冻结工件对另一棵树（登记 worktree/子目录）做校验时，复合 shell 命令的块级判定标签会把子步的文件打开失败误标成内容校验 FAIL。先按失败模式判别，再只重跑失败子步：工件用绝对路径、cwd 固定在被校验树；以重跑退出码作为该验证项权威结论。不触发重验哈希、重读补丁或『候选不匹配』升级链，也不把一次 ENOENT 当成工件或候选内容的任何证据。
aliases: 补丁校验报找不到文件怎么办, 报 FAIL 其实是路径写错, 换目录后相对路径失效应重跑, 找不到 patch 先别当内容不符, 校验失败先看是不是文件没打开
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:285:33af86af17f8c89c94cf
evidence_refs: learning:learn:3d4c737f3d74
created_at: 2026-12-03T04:41:18.195465+08:00
updated_at: 2026-12-03T04:41:18.195465+08:00
---
## Trigger
需要把 A 树中的冻结工件（补丁/文件）对 B 树（worktree/子目录）做存在性或可逆应用校验，命令需在两个目录间换算相对路径，某子步报 FAIL 且 stderr 显示打开该工件路径失败（No such file）。

## Discriminator
同一命令块或紧邻回执刚在另一 cwd、另一相对路径上成功证实了同一工件的存在/指纹（如 sha256 成功打印），而失败子步的 stderr 是 open/No such file（寻址失败），文件从未被打开——失败模式是 ENOENT 而非 patch 冲突或哈希不符；块级 *_FAIL 标签是复合脚本对整个块的粗粒度判定，不指向具体失败子步。

## Short path
- 读失败子步 stderr 的失败模式定未知量：ENOENT→寻址问题；文件已打开但 apply 冲突/哈希不符→真实内容问题
- ENOENT 且同块已在别的路径/cwd 证实工件存在→判定为 cwd 与相对路径换算错误，未知量收敛为『正确锚点』
- 只重跑失败的那一个子步：cd 到被校验树、工件写绝对路径，其余校验不重复、不重推导内容
- 以重跑的退出码/哈希作为该验证项的权威结论，PASS 即恢复原任务书流程；最终回执将该次失败明确定性为仅路径错误

## Stop conditions
- 重锚定重跑 PASS：路径问题结案，按原任务继续，不再复查该工件内容
- 绝对路径仍打不开：升级为『工件在权威位置缺失』假设并向用户报告，而不是继续换路径盲试

## Verification
- 重跑命令的 cwd 与被校验树一致，工件路径为绝对路径或相对该 cwd 正确可解析
- 结论只引用重跑那一步的退出码/stderr，未把块级 FAIL 标签或 ENOENT 当作内容不符的证据

## Counterexamples
- 文件能正常打开但 apply --check 报冲突或与声明哈希不符：这是真实内容不一致，必须走候选身份/重出补丁流程，不得按路径错误重跑了事
- 工件在其权威位置确实不存在（如 deliverables 已被清理）：这是工件缺失问题，升级上报而非换路径重试
- 整条命令始终在单一 cwd 内、相对路径无需换算即可解析：按常规执行，不必强制绝对路径
