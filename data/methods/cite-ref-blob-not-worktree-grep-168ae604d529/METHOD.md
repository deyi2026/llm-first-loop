---
method_id: cite-ref-blob-not-worktree-grep-168ae604d529
name: cite-ref-blob-not-worktree-grep
description: 当引用对象是某个 git ref（main、发布 SHA、部署版本）上的文件内容时，权威面是该 ref 的 blob，而不是任何物理工作树：仓库根工作树常 checkout 在其他分支且带他人未提交改动，fetch/merge 只推进 ref、不 checkout 其他工作树。对工作树 grep 得到的行号不能充当目标 ref 内容的引用——两套行号口径并存时，先钉住 ref SHA，再以 git show <sha>:<path> 产出权威文本，在其输出上定位行号；引用处同注 ref 口径，审查复核用同一口径裁决。
aliases: 行号引用被审查打回, grep 行号和 main 对不上, 按 commit 版本读文件内容, 工作树不在目标分支别当引用源, fetch 只推进 ref 不动工作树
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:8679:1088298e0614f0106a50
evidence_refs: learning:learn:6e50ceb19fb4
created_at: 2026-12-11T20:52:14.282490+08:00
updated_at: 2026-12-11T20:52:14.282490+08:00
---
## Trigger
需要在文档/审查/回执中对『main 或指定 ref/发布 SHA 上的某文件』给出行号或逐字引用，而仓库存在多个 checkout（root + worktrees），根工作树的分支与脏状态未知、或不等于目标 ref。

## Discriminator
引用目标定义在 ref 上而非工作树上：git worktree list / rev-parse --abbrev-ref HEAD / status 显示根工作树分支≠目标 ref 且含未提交改动——该事实在写引用前即可观测，足以排除『工作树 grep 行号 = 目标 ref 行号』这一来源，把权威内容源缩到 git show <ref>:<path> 一个。

## Short path
- 固定目标 ref 的 SHA（owner 指令或状态回执已给出）——未知量：引用以哪个版本为准。
- 核引用来源权威性：查根工作树当前分支与脏文件状态；分支≠目标 ref 或树不干净 → 判定工作树不可作引用源。
- git show <ref-sha>:<path>（或 git cat-file -p）输出权威内容，对该输出 grep/定位行号——未知量：行号是多少。
- 引用处同注 ref SHA 与行号，使审查方可复算。
- 审查/复核以同一 ref 口径核对一致 → 停止，不再换源重查。

## Stop conditions
- 行号与逐字引用已从目标 ref 的 blob 产出，可用 git show <sha>:<path> 逐行复算
- 审查/复核以同一 ref 口径通过，无需再对比其他 checkout 的行号

## Verification
- 执行 git show <ref-sha>:<path> | sed -n '<行号>p' 能逐字复现所引原文
- 引用处记录了 ref 口径；若同一文件在多个工作树行号不同，以 ref 口径为唯一裁决

## Counterexamples
- 根工作树恰好 checkout 在目标 ref 且树干净：直接读文件与 git show 等价，不必绕道 ref 读取
- 任务对象本身就是工作树的未提交状态（在途改动保全/salvage）：此时物理工作树才是权威面，ref 反而不是
- 只需判断某实体/文件是否存在、不需要行号或逐字引用：任意口径粗读即可，无需严格 ref 化
