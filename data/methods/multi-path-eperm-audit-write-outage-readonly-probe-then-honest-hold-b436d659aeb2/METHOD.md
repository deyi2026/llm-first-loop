---
method_id: multi-path-eperm-audit-write-outage-readonly-probe-then-honest-hold-b436d659aeb2
name: multi-path-eperm-audit-write-outage-readonly-probe-then-honest-hold
description: 同一 run 内持久化/审计写通道在多个不同路径反复 EPERM（如 lane 账本 .tmp 写失败多次，且早前子代理已因 audit 目录 EPERM 启动即死）时，第一未知量不是"清哪个残留文件"，而是"写表面是否通道级故障"。同一写调用失败 ≥2 次即停止盲目重试，先做一次只读诊断（stat/ls 目标与父目录、对照其他审计路径可写性）；只读证据确认多路径 EPERM 聚集即判定通道故障：不再发起破坏性清理（其审计写入依赖同一条坏通道，fail-closed 阻断可预判），也不在"阻断闸建议提权、提权闸又拒绝"的矛盾循环里继续枚举。改为只读验证已交付物真实落位，如实 HOLD 并给 Owner 单步可执行的解锁动作，绝不伪造完成。
aliases: 账本写不进去是不是沙盒坏了, 多处Operation not permitted怎么定位, 清理被硬阻断还要不要申请提权, 写通道坏了怎么如实交接, 权限拒绝反复出现先做哪步检查
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8529:457950274ff9857f0e3e
evidence_refs: learning:learn:783b07cd5229
created_at: 2026-11-29T07:32:58.647585+08:00
updated_at: 2026-11-29T07:32:58.647585+08:00
---
## Trigger
需要持久化登记的关键写动作（lane 更新/账本写入等）在同一通道连续 ≥2 次以 EPERM 失败，且本 run 早前已在其他审计路径观察到 EPERM（如子代理启动即 PermissionError、shell 回执持续警告审计账本未受写隔离）

## Discriminator
EPERM 已聚集在多个互不相关的审计/持久化路径 ⇒ 环境级写表面故障而非单文件残留锁；且破坏性清理命令自身的审计写入依赖同一条已证坏的通道，其 fail-closed 阻断在动手前即可由已有回执预测

## Short path
- 同一写调用第 2 次相同失败后停止重试，改做一次只读诊断：stat/ls 目标路径与 .tmp、父目录权限，对照其他审计路径是否同样不可写
- 只读证据确认多路径 EPERM 聚集 ⇒ 采信"通道级故障"假设，放弃残留文件清理路线
- 不发起破坏性清理，也不在阻断/提权两闸判定矛盾（一个让去提权、一个说无需提权）的循环里继续枚举解锁通道
- 只读验证已完成交付物真实落位（git show-ref 命中新 commit SHA / 成功回执 / gate receipt）
- 如实 HOLD 收口：已完成项逐条附证据，未完成项给出 Owner 单步可执行的解锁目标态（如一条 lane_update 的精确字段），明确声明未伪造任何完成

## Stop conditions
- 只读诊断显示仅单文件异常、其他审计路径可写 ⇒ 通道故障假设证伪，转定向清理/修复该文件
- 写探针成功（通道恢复）⇒ 立即回到原链路继续推进
- 已产出只读验证证据 + 精确交接目标态 ⇒ 立即收口，不再尝试任何解锁通道

## Verification
- 汇报中每项"已完成"都必须有本 run 成功回执或落位证据支撑（如分支 ref=新 commit SHA）
- HOLD 原因精确到通道+路径级别并附失败次数；交接动作是 Owner 单步可执行的
- 确认零伪造：未发生的合并/推进/触碰明确写"未发生"

## Counterexamples
- 仅单一文件 EPERM、其他审计写入正常 ⇒ 可能是残留 tmp/权限错配，定向清理合理，不适用本卡
- EPERM 间歇性且重试即成功 ⇒ 非通道故障，正常重试即可
- 守卫 HOLD 但存在等价授权机制可完成同一登记 ⇒ 走等价机制执行而非 HOLD
- 命令本身只读、仅附带写构造被 fail-closed 拦下 ⇒ 属剥离附带写构造场景，不是通道故障
