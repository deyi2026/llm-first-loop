---
method_id: literal-form-first-shell-under-write-isolation-sandbox-fd9d5edc2d5f
name: literal-form-first-shell-under-write-isolation-sandbox
description: 在回执横幅声明写隔离沙盒（task roots; write isolation only）且静态哨兵对无法判定的命令形态保守拦截的环境里，执行逐文件核对/diff 比较类任务时，把两条已知约束当作构造命令的第一输入：只把落盘限定在任务 worktree 内的固定字面路径（不碰 /tmp）、不用未展开变量/命令替换/进程替换；解释器直接用 worktree 内 .venv 的 python，绕开包管理器需写缓存锁的路径。被拦时按拒绝回执逐字点名的触发形态一次性重写为字面形式，不在同一形态类内反复换皮；落盘位置由横幅先验推定，而非靠试错发现。
aliases: 命令被安全拦截后怎么重写, tmp 目录写不进去的沙盒, uv 缓存锁报错测试跑不了, 逐文件 diff 对账移植结果, worktree 里落盘对比文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:689:645086f1235712857ede
evidence_refs: learning:learn:b7bb9595b900
created_at: 2026-12-07T00:31:09.597810+08:00
updated_at: 2026-12-07T00:31:09.597810+08:00
---
## Trigger
需要对一组具名文件做 diff/核对/清理类 shell 操作，当前环境回执横幅声明 task roots 写隔离（worktree 外路径不可写），且存在对变量展开、$(…)、<(…) 等形态保守拒绝的命令哨兵；任务本身只需读与比对，不需要真正的高危写。

## Discriminator
两条当时已可见的事实：①上一条成功回执的横幅已写明『write isolation only, task roots』⇒ 一切 worktree 外落盘（/tmp 临时文件）必然 Operation not permitted；②护栏拒绝回执会逐字列出被判为无法静态判定的形态（未展开变量、$(…)、反引号、<(…)/>(…)）。这两条把可行命令形态空间从『任意 shell』缩成『字面路径＋无替换形态＋worktree 内落盘』，足以在第一次就写出可执行命令。

## Short path
- 先写明唯一未知量（本集：移植内容逐文件与原 patch 是否字节一致）
- 据横幅+哨兵约束直接构造一条静态可判定命令：cd worktree；对每个具名文件 git diff HEAD -- <字面路径> 落盘到 worktree 内固定字面文件，与原 hunk 字面文件 diff 并 echo 各自 rc
- 一次执行收齐 rc 集（4×0、tools_task=1），不再发第二种形态的探测命令
- 仅对唯一 rc≠0 文件直读 diff 内容定性差异（本集=有意裁剪的 plan dispatch_binding 检查 2 行未带入，其余 hunk 一致）
- 跑定向测试直接用 worktree 内 .venv/bin/python -m pytest，不经 uv 等需写缓存锁的包管理器
- rc 与差异定性完成即停止核对，转入受管提交；临时文件按字面清单 rm 并回查 git status

## Stop conditions
- 每文件 rc 已收齐且唯一差异文件的内容差异已定性 → 核对阶段结束
- 拒绝回执已点名触发形态 → 按点名单次重写为字面形式，不再尝试同形态类变体（如换一种变量展开方式）
- 命令语义确需无法静态判定的动作（如变量范围删除）→ 改走 escalation_request 正规提权，不循环试形态

## Verification
- rc 集与具名文件清单一一对应，无遗漏文件
- 唯一 rc≠0 文件的 diff 与预期裁剪逐行吻合，其余部分 blob 级一致（用 git diff HEAD:<path> <blob>:<path> 形式复核，blob 哈希不能直接当 revision）
- 临时文件清理后 git status 恢复到仅保留指令明确要求保留的未跟踪项

## Counterexamples
- 无写隔离的普通开发机（/tmp 可写、无静态哨兵）：临时文件与进程替换本就是更简路径，不必扭曲成全字面形式
- 拒绝回执未点名形态、且命令确需动态值：先单独执行求值命令，把结果作为字面值代入下一条；求值本身也被拒才考虑提权
- 目标是真正删除变量路径等高危写操作：这是权限/提权问题，不是命令形态问题，本方法不适用
