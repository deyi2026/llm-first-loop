---
method_id: resolve-alert-against-its-own-counting-registry-bd35a6c27421
name: resolve-alert-against-its-own-counting-registry
description: 系统控制面/巡检告警若自带统计口径（如'仅统计持锁登记的 CLI'）并携带记录字段（pid、代次、产物哈希）与逐字机器原因码，告警本身就是指向其数据源的 provenance 边：先用原因码正文检索定位产出方源码，读计数逻辑取得权威登记面路径与活性判据（持 flock=存活，残留文件不算），再按告警 pid 直读对应记录；OS 侧 ps/lsof 仅用于对单个 pid 的补充核验（TTY、网络 fd、在途租约），不作为发现路径。受管服务已全部收敛且 pid 不在服务列表，即说明告警属于另一登记面。
aliases: 巡检告警点名的进程怎么定位, 待升级进程从哪来的, 沙箱里ps被拒怎么查进程, 旧代次命令行进程清理, 告警自带统计口径在哪看, 拿告警字段对账登记文件
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:de84fdac-23cb-4afb-a1e3-383fe903cc08:0:98996788d0d6fe8f7540
evidence_refs: learning:learn:c6a5a56bb7e3
created_at: 2026-11-28T16:27:35.611228+08:00
updated_at: 2026-11-28T16:27:35.611228+08:00
---
## Trigger
状态核对显示受管服务面全部在期望代次、告警 pid 不在其中，且告警正文自述计数口径并给出精确记录字段与逐字机器原因码（可在代码内检索）时的进程类告警处置。

## Discriminator
告警自述'仅统计持有进程锁的登记进程'并携带 pid/gen/哈希——说明存在一份代码可定位的持久登记文件，告警字段即其记录键；当时的正确下一跳是沿这条边读登记记录，而不是从 OS 层重新枚举进程身份或全仓扫 *.lock 文件。

## Short path
- 先核对状态回执：受管服务是否全部 matches_desired、告警 pid 是否在服务列表——区分服务面与 CLI/登记面
- 把告警中的逐字机器原因码作为 content 检索词定位产出方源码（命中 runtime 源码即计数逻辑）
- 读产出方源码，提取登记面根路径与活性判据（进程自持 flock=存活）
- 按告警 pid 直读登记记录，核对 generation/产物哈希与告警逐字一致
- 只对这一个 pid 做 lsof 等补充核验：TTY/网络 fd/在途租约，决定可否安全处置
- 执行最小处置（如 TERM），再从权威视角复核：登记记录已清除、服务面不变

## Stop conditions
- 告警所计数的登记记录已定位并处置完毕（记录消失或进程升到期望代次）
- 原因码在代码内找不到产出方，或口径指向外部工具——转宽发现并向用户明示覆盖边界（如只能证明登记面已清空）

## Verification
- 登记记录字段（pid/generation/artifact）与告警正文逐字一致，排除拿错记录
- 处置后权威视角复核：登记目录为空 / 官方 view=not_running / uncertain=0
- 服务面 pid 与代次处置前后不变，证明处置未伤及服务

## Counterexamples
- 告警无机器原因码、无自述口径（外部监控泛化告警）——代码内无 provenance 边，应直接查系统指标/日志
- 告警明示覆盖超出登记面（如要求清点未登记进程）——登记面不再权威，OS 侧枚举升级为主证据
- 原因码是常见词、正文检索命中大量无关文件——需换更特异的代码 token 或限定 src/runtime 目录
- 登记记录缺失但进程确在运行（登记失职）——以 lsof/进程启动时间等 OS 证据为准
