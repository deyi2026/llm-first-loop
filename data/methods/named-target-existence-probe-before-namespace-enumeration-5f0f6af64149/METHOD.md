---
method_id: named-target-existence-probe-before-namespace-enumeration-5f0f6af64149
name: named-target-existence-probe-before-namespace-enumeration
description: 任务书已点名确切目标资源（要新建的验收工作树路径/分支名）并要求创建前确认『不存在/无他人 Lane』时，存在性未知量用逐路径点名探测一次回答；『是否有他人占用』这类归属未知量由权威登记入口作答（lane 登记回执自动列出在途 lanes 与路径重叠告警、coordination_status 可直查）。目录全量枚举既不能证明归属（目录名≠lane 归属）也不是存在性判据，对两个未知量都零证据力。探测 absent 后直接进入创建/登记；仅当任务给的是模式/前缀而非确切名时才需要枚举。
aliases: 先确认路径不存在再动手建工作树, 别一上来就 ls 整个 worktrees 目录, lane 重叠看登记回执别猜目录名, 验收工作树重名与占用检查, 查重名别全目录翻一遍
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3234:520d4b5ed5594f5b2395
evidence_refs: learning:learn:3473f7b75e0e
created_at: 2026-12-01T08:32:04.009741+08:00
updated_at: 2026-12-01T08:32:04.009741+08:00
---
## Trigger
任务文本点名确切目标资源（如两条工作树路径与分支名），并要求『先确认不存在/无他人 Lane，再走正规入口创建/登记』。

## Discriminator
brief 给出的是确切名而非模式：每条路径的存在性是可直接探测的布尔值；同时目录条目无法证明 lane 归属，全量枚举（本次 248 行）对『无他人 Lane』零证据力——该未知量的权威来源是登记回执/coordination_status，两者在摩擦点之前均已可用。

## Short path
- 从 brief 提取确切目标路径/分支名清单
- 一条合并命令逐路径探测存在性，同批顺带取基线 SHA、资源负载等必要标量
- 全部 ABSENT 后立即 git worktree add 并走正规 lane 登记入口
- 登记回执自动列出在途 lanes 与路径重叠告警，据此判定是否与他人重复
- 仅当探测失败或目标只是模式匹配时，才做窄化枚举而非全目录 dump

## Stop conditions
- 每个点名路径都有 ABSENT/PRESENT 的实测回执
- 归属/重叠未知量已由登记回执或 coordination_status 权威回答
- 创建与登记完成，回执与探测结果一致

## Verification
- 创建回执可追溯到创建前的逐路径探测结果（本次两条均实测 ABSENT）
- 登记回执中的路径重叠告警与在途 lanes 一致
- 存在性已判定后不应再出现同路径的全目录枚举类调用

## Counterexamples
- brief 只给前缀/模式（如『查有没有 accept-* 残留』）→ 必须枚举/glob，逐点探测不可用
- 登记入口本身是被审计对象、其自报不可信 → 归属判断需独立扫描，不能只看登记回执
- 点名路径的父目录不存在或探测工具无法 stat → 先确认目录布局再探
- 未知量是内容级状态（worktree 是否有未提交工作）→ 用 git status 定点检查，目录枚举同样无证据力
