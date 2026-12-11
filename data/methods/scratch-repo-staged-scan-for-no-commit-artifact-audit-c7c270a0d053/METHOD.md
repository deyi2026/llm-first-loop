---
method_id: scratch-repo-staged-scan-for-no-commit-artifact-audit-c7c270a0d053
name: scratch-repo-staged-scan-for-no-commit-artifact-audit
description: 任务要求对禁止入库/禁止改动的未跟踪制品出权威安全扫描结论，而仓库扫描器的运行契约依赖 git 暂存区（--staged/pre-commit 语义）时，不在共享树上 add、也不自写规则复刻：先读保全 manifest 取 source_path+sha256，shasum 钉死原件与仓外副本逐字节一致；在 cache 建最小 scratch 仓（仅 cp 该制品、git init、只 stage 它），用 sha 与两工作树同字节比对绑定未修改的权威扫描器后实跑；补定点 grep 覆盖扫描器不管的适宜性/归属字段；结论逐字引用工具输出并绑定哈希，原件保持未跟踪未改动。
aliases: 未跟踪回执安全核验, 不能提交的文件怎么过安全扫描, 缓存目录临时仓库跑 pre-commit 扫描器, 仓外保全副本比对哈希后实跑闸扫描, 未授权文件隔离副本审计
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:1032:cf6b33ae33080ff3326e
evidence_refs: learning:learn:0e3ff990b86c
created_at: 2026-12-06T14:30:37.661726+08:00
updated_at: 2026-12-06T14:30:37.661726+08:00
---
## Trigger
需对未跟踪/未授权制品交付『必要安全扫描+公开适宜性+归属』结论，但边界禁止入库/push/改动共享树，权威扫描器按 --staged 暂存语义运行，且已有带 sha256 的仓外保全副本。

## Discriminator
当时已可见两条事实：①保全 manifest 已记录 source_path+source_sha256，审计对象身份一条 shasum 即可钉死；②扫描器头注释声明 --staged 即 pre-commit 闸口径，而任务禁止入库→正确运行位置是『含暂存语义的隔离副本』，既非共享树也非自写规则的即席 grep。

## Short path
- 读保全 manifest：未知量=副本是否忠实原件（取 source_path+sha256）
- shasum 原件与副本：同 sha 即钉死对象身份，不再怀疑
- 读制品本身与定义『必要扫描』的契约文档（目录 README/规则头注释），再考虑任何目录枚举
- cache 建最小 scratch：mkdir+cp 制品（保持相对路径）→ git init → 只 add 该制品
- sha 比对扫描器在 root/lane 两工作树同字节后，用未修改扫描器 --staged 实跑并记 exit
- 补定点 grep（UUID/本地路径/内网 IP/secret 词）与归属核验（manifest owner_session+事件流时间吻合）
- 汇总 sha/扫描原文结论/适宜性/归属/是否可单独入批建议；stat 复核原件仍未跟踪未改动

## Stop conditions
- 原件与保全副本 sha 不一致，或扫描器两树 sha 不一致：停止扫描，先报告身份/口径问题
- 扫描 exit=1：如实引用命中项报告，不现场改规则或加豁免
- sha、扫描结论、适宜性、归属、入批建议五项交付物均获回执支撑：立即停止，不追加宽枚举或重复扫描

## Verification
- 逐字节 sha256：原件==副本==报告所引值
- 扫描结论逐字引用工具输出与 exit 码，不转述弱化
- 扫描后 stat/sha 复核原件仍未跟踪、birth/mtime 未变
- scratch 内 git 状态恰为 1 个 staged 文件，证明未触碰任何共享工作树

## Counterexamples
- 任务本就授权在真实分支暂存（正常 pre-commit 流程）：直接用真仓，不必建 scratch
- 扫描模式需要全树上下文（--tree/--range/跨文件一致性）：单文件 scratch 会给假阴性，须按模式真实输入集确定复制范围
- 制品元数据本身是证据（权限/属主/birth time）：副本扫描不能替代对原件的 stat 探针
- 无权威扫描器、只有临时启发式：不得声明『按闸口径通过』，须降级为启发式检查并如实标注
