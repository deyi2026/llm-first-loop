---
method_id: self-diagnosing-failure-receipt-narrow-probe-before-broad-discovery-262189dc9c8d
name: self-diagnosing-failure-receipt-narrow-probe-before-broad-discovery
description: 工具回执失败但自带诊断时——点名失败探针命令、缺失配置/工件（如仓库根未配置）与修复方向（"检查仓库路径/Git 后重试"）——该回执就是下一跳的规格：用被点名探针所属工具族里最窄的命令、以已知上下文（当前 cwd、既有回执）为种子一次性解析缺失事实，而不是切换到 search_files/find 式全盘枚举。定位系统自有 store/账本时同样先消费回执已点名的实现面（在已确认的实现树内做一次具名符号 grep），不做全仓枚举。探针 unknown 不得当作 false，须用权威工具重建后再决策；仅当具名修复失败或回执本身无诊断时才扩大发现范围。
aliases: 报错回执里已经写了怎么修, 工具失败先按诊断单点修而不是全盘搜, 找不到主仓库先用git定位再查账本, 探针unknown不能当false, 全盘搜索超时就换定点命令
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:7159:3917414474c64aaa5b07
evidence_refs: learning:learn:c8878c1899d9
created_at: 2026-12-11T14:13:14.390073+08:00
updated_at: 2026-12-11T14:13:14.390073+08:00
---
## Trigger
一次工具调用失败，且回执自带完整诊断：具名失败探针命令、指名缺失的配置/环境工件、明示修复方向或重试指引；后续受管核验依赖该工件就位。回执还显式警告探针 unknown 不得当作 false。

## Discriminator
失败回执内同时出现三要素：①失败探针的具名命令与原因（stderr/reason 指名缺失配置项）②明示修复类别③unknown≠false 警告。三者齐备即说明下一未知量已被回执规格化为"按该工具族单点解析缺失工件"，且问题属定位型（仓库/路径/身份），一条 shell+git 命令即可作答、cwd 是零成本首候选；此时任何全盘枚举都不缩小候选空间，只增加超时与噪声面。

## Short path
- 从失败回执提取规格三要素：失败探针命令、缺失配置/工件、修复类别；把 unknown 记录为未知而非否定结论。
- 用该探针所属工具族的最窄定位命令、以 cwd 为种子一次解析：pwd && git rev-parse --show-toplevel（连同 rev-parse main / worktree list）。
- 若还需系统自有 store/账本位置，把发现限定到已确认的实现树，做一次具名符号的 scoped grep（定位账本声明处），不做全仓 find/search_files。
- 直读定位到的账本并按目标 ID 过滤，与任务给定身份（SHA/分支/路径）逐字交叉核对。
- 后续探测保持纯命令形态（无命令替换等歧义载荷）避免守卫误拦；全部目标事实经权威面一致后停止核验。

## Stop conditions
- 缺失事实已由回执点名工具族内的权威命令解析，仓库根/main/分支 head 与既有回执及任务给定身份一致。
- 目标记录已在权威 store 取得，其字段与 git 实测（head、worktree clean、base 祖先关系）一致。
- 仅当具名修复执行后仍失败、或回执不含具名诊断时，才切换到更宽的发现手段。

## Verification
- 新解析的仓库根/main head/分支名与回执及任务给定身份逐字一致；unknown 探针一律重建或保持 unknown，不得当 false 消费。
- 账本记录（head_sha/branch/worktree/status）与 git 实测双向一致：head==账本、worktree clean、base 是否 main 祖先。
- 后续命令回执不再出现守卫形态误拦；全盘枚举类调用数为 0。

## Counterexamples
- 回执失败但无具名原因（纯 timeout、stderr 为空、网络抖动）：没有可消费的诊断，应重试或换手段，本方法不适用。
- 具名修复执行后仍失败（如 git rev-parse 在 cwd 也报 not a repository）：按该失败升级处理，而非继续同一探针或直接转入全盘枚举。
- 目标工件明确不在当前环境（外部系统/跨机资源）：cwd 种子无效，应按其自身权威面寻址。
- unknown 探针不影响主线安全（如队列空仅作旁证）：可记录 unknown 继续主线，不必强行重建每一个探针事实。
