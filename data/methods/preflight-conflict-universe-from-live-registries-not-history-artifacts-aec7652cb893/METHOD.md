---
method_id: preflight-conflict-universe-from-live-registries-not-history-artifacts-aec7652cb893
name: preflight-conflict-universe-from-live-registries-not-history-artifacts
description: 任务要求在登记全局唯一受管资源（lane/branch/worktree/goal 等）前先做同范围查重/冲突预检时，把冲突论域限定为权威在途状态源：任务文本点名的注册表＋共享账本非终态条目＋受管队列 active 条目＋协调视图 active goals。每个源只做一次只读探针，按『精确标识占用＋声明 paths/范围重叠』两维判定。不枚举历史制品（远端 backup/archive 分支、未登记遗留 worktree、终态历史条目）——它们不构成在途 claim，不可能命中登记唯一性约束，只会产生大量噪声命中且不改判定。受管登记工具自身会对唯一性字段做占用回执、对声明 paths 做重叠检测，手工预检只需回答『同范围是否已有在途工作』，不需要重建系统闸门。
aliases: 登记前查重只看在途, 查冲突要不要翻 git 历史, 开新分支前怎么查重, paths 撞车查哪些
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:0:597fdb4e6b84431edf33
evidence_refs: learning:learn:b95e4faa64c7
created_at: 2026-12-03T02:26:12.115061+08:00
updated_at: 2026-12-03T02:26:12.115061+08:00
---
## Trigger
任务文本明确要求『先检查同范围活跃 Lane/Goal/Task，避免重复』之后再登记唯一受管资源，且环境中同时存在权威在途来源与大量历史制品（远端备份/归档分支、遗留 worktree、全量历史队列）。

## Discriminator
冲突判定的论域＝在途 claim 的权威载体：队列/账本中 status 非终态的条目与 active goals；远端 backup/archive/accept 前缀分支、未登记遗留 worktree、终态条目都不是在途 claim。且登记工具 schema 当时已声明对 branch/worktree/goal 占用冲突『如实返回已占用 lane_id』、对声明 paths 做『重叠检测』——这两条当时已可见的事实把『查所有 git 分支』缩成『只查在途注册表』。

## Short path
- 从任务文本提取冲突论域与唯一性字段（点名的注册表、branch/worktree/goal 标识、声明 paths）
- 对每个权威在途源各做一次只读探针：队列 active 条目、账本非终态行、协调视图 active goals；按精确标识占用＋paths/范围重叠两维判定
- 无占用且无同范围在途重叠 → 读取登记工具 schema 核必填后按受管入口登记
- 登记回执到手即整理交接信息（资源 id/version、owner、goal/task、base/head、paths、审批入口），停止

## Stop conditions
- 权威在途源全部显示无标识占用、无同范围重叠 → 直接登记，不再扩大检查面
- 任一权威源命中占用或同范围重叠 → HOLD 上报占用事实并停写，不扩搜历史来源找佐证

## Verification
- 登记回执无占用冲突错误，与预检结论一致
- 登记回执中的 branch/worktree/goal/paths/base 与任务声明逐字一致
- 每个在途源探针有可审计回执，『无冲突』结论可追溯到具体的非终态条目集合

## Counterexamples
- 任务本身是历史考古/归因（某范围以前谁做过、何时引入）→ 历史分支与全量历史恰是目标论域，本方法不适用
- 存在未登记但可证明仍活跃的本地 worktree（新鲜改动、对方会话正在写）→ 即使不在账本也是真实冲突，需协调而非凭『不在注册表』忽略
- 环境没有权威在途来源（无共享账本/队列），只能靠 git 状态推断冲突 → 此时分支枚举才是必要手段
