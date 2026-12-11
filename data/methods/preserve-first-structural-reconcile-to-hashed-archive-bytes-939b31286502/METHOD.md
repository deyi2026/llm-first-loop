---
method_id: preserve-first-structural-reconcile-to-hashed-archive-bytes-939b31286502
name: preserve-first-structural-reconcile-to-hashed-archive-bytes
description: 以带逐行 sha256/bytes 清单的权威归档为唯一入库源、目标树存在同名字节冲突且内容敏感不得打印时，调和走固定安全序列：先自校验 manifest 与归档副本身份；用只输出结构事实（行数/差异 span 字符类/敏感类别计数）的只读脚本定位差异，绝不打印内容；把两种原字节保全到仓库外并记录行级哈希与来源；覆盖前逐份断言当前目标 sha 等于已保全副本（fail-closed）；原子替换为权威字节；最后以全树 porcelain sha 快照证明其它文件零变化、dry-run 复核 problems 为空后收口。把『不覆盖/不泄露/可回滚』从指令承诺变成可执行的机械序列。
aliases: 敏感文件先备份再覆盖, 按哈希清单调和文档冲突, 不打印内容的差异调和, 权威归档字节替换本地冲突文件, 先保全后覆盖流程
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:4679:3436178797aece955ea5
evidence_refs: learning:learn:132d59951fba
created_at: 2026-12-06T14:00:58.766985+08:00
updated_at: 2026-12-06T14:00:58.766985+08:00
---
## Trigger
任务指定哈希清单式权威归档为唯一入库源，目标树中存在同名文件字节冲突（NEVER overwrite 约束），且文件内容敏感、被明令禁止打印或展示，调和须由原 owner 在自己的隔离树内完成。

## Discriminator
三个可观察事实同时成立：(1) manifest 自带逐行 sha256/bytes 且 archived_as 副本可独立复核（权威源真实可用）；(2) 目标侧同名文件与归档字节不同（真冲突而非缺失）；(3) 差异可能含敏感字节（任务明令禁打印）。三者齐备时，『如何安全调和』不再是开放探索，行动空间直接收窄为保全→结构分析→校验替换→零侧效复核的固定序列。

## Short path
- 校验 manifest 自身哈希与每行 archived_as 文件的 sha/bytes 一致，确认权威源可用
- 一次只读脚本输出结构事实：逐行 sha/bytes、行数、差异 span 长度与字符类、敏感类别计数，不打印任何文件内容
- 把两种原字节（目标侧原件＋归档权威字节）保全到仓库外目录，preserve_manifest 记录行级哈希与来源，副本独立复核
- 覆盖前逐份断言『当前目标 sha == 已保全副本 sha』，不一致立即中止
- 原子替换（os.replace 保留 mode）为归档权威字节
- 收口：调和后全部行 == manifest；porcelain 全清单 sha 快照证明其它文件零变化且 staged=0；入库工具 dry-run exit 0

## Stop conditions
- manifest 或归档副本自校验失败：无可信权威源，停止一切写入并上报
- 覆盖前目标 sha 与已保全副本不一致：文件在保全后被外部改动，中止
- 差异形状超出已批准口径（多行、非预期类别、大幅差异）：停止，交裁决而非自动覆盖
- 逐行哈希全等＋零侧效＋dry-run 通过：任务完成，不提前推进共享分支/main

## Verification
- 调和后目标文件 sha256/bytes 与 manifest 逐条相等
- 保全副本与调和前实测 sha 逐条相等，且原件与权威字节确实不同（证明确为原件被保全）
- porcelain 快照比对：仅目标行文件变化，其它条目零字节变化、staged=0
- dry-run（无 apply）problems 为空且目标行 identical 全覆盖

## Counterexamples
- manifest 或 archived_as 副本哈希校验失败：权威源不可信，不得启动替换流程，直接上报
- 差异超出批准脱敏口径（如 UUID/git SHA 去留尚待裁决）：上报裁决，不自动覆盖
- 常规 git 合并冲突、任务未指定唯一权威源：走合并机制，不走字节级替换
- 内容非敏感且任务允许展示：直接正常 diff 即可，无需结构化间接分析的开销
- target 侧是更新的合法修订而归档字节过时：调和方向反转，须先裁决来源再动手
