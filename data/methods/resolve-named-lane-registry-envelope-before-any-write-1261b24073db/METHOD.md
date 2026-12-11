---
method_id: resolve-named-lane-registry-envelope-before-any-write-1261b24073db
name: resolve-named-lane-registry-envelope-before-any-write
description: 任务点名接续某个已登记 lane/worktree 等受管对象时，先读该对象在登记面的记录，取得权威 worktree 绝对路径、分支与 base SHA；此后所有路径敏感操作与提交都封闭在这个 envelope 内：cd 到精确路径、提交只落 lane 分支。不从环境 cwd 或『恰好出现相似 staged 文件』的 checkout 推断操作树，也不在他人 live lane 存在时直写 main。
aliases: 并行会话下该在哪个分支提交, main 直写被闸拒绝怎么办, 两个 checkout 目录分不清用哪个工作树, 接续既有任务先读登记拿 worktree 路径, 唯一 writer 的原工作树怎么定位
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:861:bb16942a70a40ff5d412
evidence_refs: learning:learn:6ce2e8b1130f
created_at: 2026-11-30T21:41:18.830741+08:00
updated_at: 2026-11-30T21:41:18.830741+08:00
---
## Trigger
指令点名接续既有 lane/worktree（唯一 writer），环境可能存在多个 checkout 副本或并行 live lane，且后续要做写入/提交类路径敏感操作。

## Discriminator
被点名对象自身的登记记录已直接给出精确 worktree 绝对路径、分支名、base SHA 与 status——一次记录读取即把『在哪个树/哪个分支操作』从多个候选缩成一个；首条 main 直写拒绝回执（列出他人 live lane）也证明该登记面是写路径的唯一裁决权威。这两点在首个动作之前就已存在：任务文本点名了 lane，登记面必然可查。

## Short path
- 读被点名 lane 的登记记录；未知量：权威 worktree 路径/分支/base 是什么 → 直接得到精确绝对路径与分支名
- cd 到记录给出的绝对路径，核对 pwd 与当前分支与记录逐字一致；未知量：当前 shell 是否已在权威树内
- 全部编辑/staging/守卫/回归在该树内执行，提交只落记录分支；未知量：提交会不会触碰 main 或他人 lane → 用分支名机械排除
- 坐标确认后停止一切路径探测，不再 pwd/ls 逐个 checkout 试探

## Stop conditions
- pwd==记录 worktree 且分支==记录分支：坐标未知量已消除，进入实际修复
- 记录路径不存在、worktree 已 clean 被自动回收或 status 非 open：停止按记录盲写，转重开/向权威方求证

## Verification
- pwd 与 git 分支和登记记录逐字比对一致
- commit 目标分支==记录分支，绝不指向 main（尤其并行 live lane 存在时）
- staged 清单与记录 paths 及本树 HEAD 相符，确认未误入其他 checkout

## Counterexamples
- 任务要求新建 lane（无既有记录可读）：先 lane_open 登记，本卡不适用
- 登记记录已被证伪（worktree 目录不存在、依 clean_worktree 自动回收、status 已 closed）：先复核/重开，不得沿旧路径盲写
- 纯只读操作且各 checkout 内容已证实一致：可跳过 envelope 解析以省调用
