---
method_id: reads-bind-to-receipt-anchored-ref-copy-not-stale-inherited-paths-ceed0b153e63
name: reads-bind-to-receipt-anchored-ref-copy-not-stale-inherited-paths
description: 续跑多会话共享仓库的修复任务时，上一轮分析虽给出具体文件路径，但当前上下文没有它的任何工具回执；同轮 git grep 回执已把目标位点锚定到权威 ref（如 main:file:line）。此时实现细节必须从与回执 provenance 一致的副本读取：git show ref:path、与该 ref 一致的主工作区文件，或先建好隔离 worktree 再在其中读改；不对继承路径发读请求，同一目录首次『文件不存在』即熔断改向，不枚举其余兄弟路径。位点存在性用对 ref 的 git grep 回答，不做全工作区搜索。
aliases: 旧会话留下的目录读不到了, worktree被清理后代码去哪读, 行号都确认了直接去main上读, 交接笔记里的文件路径别直接用, 路径失效时改读哪份副本
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1795:82fd7522b35313c96125
evidence_refs: learning:learn:32e193101e2a
created_at: 2026-12-18T21:13:59.396104+08:00
updated_at: 2026-12-18T21:13:59.396104+08:00
---
## Trigger
上一轮分析/交接派生的修复任务在共享仓库续跑：继承的具体文件路径在当前上下文无工具回执支撑，而本轮 git grep/log/status 回执已把缺陷位点锚定到某个权威 ref 的具体行。

## Discriminator
两类 provenance 并排可见——本轮 grep 回执给出 main:src/...:319（已证实存在于权威 ref），而待读路径仅出自无回执的上一轮分析；git status 还显示共享树旧改动已不在。锚点在 ref 就绑定 ref 的副本；无回执路径视为不存在，直到出现本轮的创建/挂载回执。

## Short path
- 照常先用 git grep -n 对权威 ref 锚定每个缺陷位点的 file:line，并 git status/log 确认共享树现状——存在性问题到此为止，不全工作区搜索
- 对继承路径做 provenance 过滤：当前上下文无 success 回执（且 status 显示旧改动已清）→ 不对其发 read 请求
- 实现细节从锚定副本取：git show main:path 提取相关行段（或确认 HEAD==main 后读主工作区文件）；未知量是缺陷在当前版本的真实形态
- 要写代码时先建隔离 worktree（base=已验证的 main）并登记 lane，用创建回执给出的路径做后续读改
- 逐位点修复+双向实测；任何继承路径一旦返回文件不存在，立即改向锚定副本，不重试同目录其余文件

## Stop conditions
- 目标位点内容已从与回执一致的副本取得，进入修复
- 继承路径首次『文件不存在』→ 熔断改向锚定副本，同目录不再发第二次读
- worktree 创建回执给出可用路径后，后续读改全部限定在该路径内

## Verification
- 每个被读取路径都能追溯到一条本轮 success 回执：grep 命中行、worktree 创建输出、git show 输出或 git worktree list
- detached HEAD 时不得默认主工作区文件等于 ref 内容——用 git show ref:path 或先核对 HEAD==main
- 提交前核对各位点行内容与新副本中读取/修改的内容一致

## Counterexamples
- 继承路径有当前上下文回执支撑（本轮 S0/挂载/worktree list 回执仍列出该目录且未显示清理）→ 可直接读，不必绕道
- 目标不是读实现而是核实上一轮改动是否仍在 → 用 git log/diff 查 ref 与历史，文件系统旧目录本来就不该读
- 只有打包归档而无 checkout（权威副本未落地）→ 用 git show/解包取内容，而不是猜文件系统路径
- 主工作区正被并发会话改写、其内容与目标 ref 不一致 → 仍以 ref 副本（git show 或专属 worktree）为准，不读共享树现场
