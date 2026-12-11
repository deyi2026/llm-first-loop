---
method_id: snapshot-guard-inventory-diff-after-edits-on-failclosed-code-07ea6d94ae8d
name: snapshot-guard-inventory-diff-after-edits-on-failclosed-code
description: 批量编辑 fail-closed 守卫代码时，一次 edit 可能静默删掉相邻的守卫/raise 行，把 fail-closed 变成 fail-open，且往往要拖到整批测试甚至收口汇报才暴露。利用编辑前已持有的整文件 sha 快照，加上修复清单中逐项列出的必须存在的 reason_code，做机械化清单比对：每处编辑后 grep 应存在的拒绝码，未声明的缺失即对照快照恢复该段并复核 sha；有意增删守卫须先在清单中声明。把静默回归的发现点从终测前移到单次编辑后。
aliases: 误删校验抛出行怎么及时发现, 批量修复后少了一个拒绝分支, 改坏安全检查从哪查起, 对照快照找回被删的检查, 改动把拒绝逻辑删没了怎么发现
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:89:126ff112fa1fc700d5be
evidence_refs: learning:learn:4e836bb61943
created_at: 2026-12-06T22:12:35.517937+08:00
updated_at: 2026-12-06T22:12:35.517937+08:00
---
## Trigger
在授权/租约等 fail-closed 守卫代码上做多缺陷批量修复，每次 edit 都可能波及相邻的 raise/guard 行（本集实发：一次 edit 误删 expand_scope 的 lease_expired 抛出行，靠快照纪律即时发现并恢复）。凡编辑对象是'漏检查=静默放权'的代码，且修复点密集、一次改动可能碰到多行守卫时适用。

## Discriminator
编辑前已持有带 sha256 的整文件快照，且修复设计清单已逐项点名编辑后必须存在的拒绝码（如 lease_expired、worktree_mismatch、lane_cas_stale 等）；任一未被声明删除的拒绝码在编辑后文件中 grep 不到 = 一次静默 fail-open 回归，无需等测试门。

## Short path
- 对每个将改动的文件先取整文件快照（sha256+内容），未知量：这次编辑可能破坏哪些现有守卫？
- 从修复清单提取编辑后必须存在的底线 reason_code/raise 集（保留+新增），未知量：哪些守卫是任何编辑都不可触碰的底线？
- 每处编辑完成后机械 grep 编辑文件中全部底线拒绝码，未知量：这一编辑是否误删了相邻守卫？
- 发现未声明缺失→从快照恢复对应片段并复核 sha/内容一致，未知量：恢复是否精确无损？
- 有意增删守卫先在底线清单中声明，缺失检查只对未声明项报警，未知量：报警是否为真回归？
- 批次收尾运行该批 RED→GREEN probe，确认每个守卫都有测试锚兜底

## Stop conditions
- 未声明的缺失检查全绿（文件内容与底线清单一致）
- 恢复片段与快照 sha/内容一致
- 每个缺陷的 probe 正反例行为符合预期（修复前红、修复后绿）

## Verification
- 编辑后文件中出现的 reason_code 集合 ⊇ 底线清单，且全部差异可归因于已声明的有意变更
- 恢复后受损段与快照 sha/内容逐字一致
- 定向 probe 测试通过，且每条守卫都有独立负例锚定（删守卫必红）

## Counterexamples
- 守卫删除本身是本次修复的目的（用新守卫替换错误放行的旧守卫）：清单比对会误报，必须先在底线清单中声明预期增删，缺失报警只对未声明项生效
- 编辑非守卫类文件（文档、纯数据、与授权无关的代码）时没有 fail-open 风险，逐编辑清单比对是无效开销
- 采用严格逐编辑 TDD（每次编辑后立即运行对应 probe 正反例）已提供等同的即时检测时，清单比对降级为可选的廉价机械前置，不应取代测试锚
