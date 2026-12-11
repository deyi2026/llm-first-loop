---
method_id: trust-state-verified-static-facts-reread-drift-only-031b3994f015
name: trust-state-verified-static-facts-reread-drift-only
description: 从落盘状态/checkpoint 水合并继续执行受管变更时，把状态中标注'已核实（工具回执）'的事实按有效域分两类：同一运行码下不变的静态定义面（schema 字段、路由路径、CAS/写入语义）与会漂移的当前值（文件 sha、config_version、进程/端口、env 键）。'不沿用旧结论'只落在漂移面与状态空白处：重验用定点动作各一次；静态定义面默认沿用，仅当执行回执与记录冲突或运行码锚定失效时才回源码。把指令过度泛化成'全部重验'会触发定义面全量枚举。
aliases: 恢复上次状态后哪些事实要重新核, 续跑前要不要重新读源码, 旧结论哪些可以直接信, 重开会话后核当前事实的范围, 文件没改之前的核实还算数吗, 同版本下旧验证结果复用
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8242:f64dd854cb6a28b88354
evidence_refs: learning:learn:d32ed8d10bb8
created_at: 2026-12-08T16:02:24.032291+08:00
updated_at: 2026-12-08T16:02:24.032291+08:00
---
## Trigger
已从 task-state/checkpoint 恢复出含'已核实事实（工具回执）'与运行码锚定的状态，准备继续执行受管写入/配置变更，且指令要求先核当前事实、不沿用旧结论。

## Discriminator
状态锚定的运行码目录仍存在（回执确认 .releases/<run 码> 在）→ 同一运行码下路由/schema/CAS 语义是静态的，上一轮工具回执仍有效；会漂移的只有当前值，且首轮 shell 回执已给出 expected_version=生效源文件 sha256。状态未覆盖的空白（如脚本直连 loopback 的鉴权/CSRF 行为）才是需要现场核的新未知量；对已记录面的路由枚举与正文直读无增量。

## Short path
- 水合状态后把已核实事实分栏：静态定义面 vs 漂移当前值 vs 空白
- 一次 shell 只核漂移值：生效源文件 sha256、env 关键键、监听端口/进程 → 得到 expected_version
- 一步确认状态锚定的运行码目录存在 → 静态事实有效域成立
- 只对状态空白做定点读：认证判定函数与 mutating 请求的 Origin 处理，约 1-2 步
- 按状态记录构造 PATCH（expected_version+目标字段）→ reload → 核 after sha==config_version 后停止

## Stop conditions
- 漂移值与状态空白均已核毕 → 立即执行变更，不再枚举路由/schema/中间件等定义面
- 任何执行回执与状态记录的静态事实冲突（字段校验错误、语义不符）→ 停止沿用，定点回读对应定义面并把差异写回状态
- 状态锚定的运行码目录不存在或 run 标识不一致 → 静态沿用全部作废，按未知量重核

## Verification
- 每个被跳过的静态面读取都能指认状态中对应的'工具回执已核实'条目
- 执行回执与记录的字段约束逐项一致（取值范围、None 语义、CAS 版本键）
- after 文件 sha256 == 返回的 config_version，语义 diff 仅含目标字段

## Counterexamples
- 运行码与状态记录不一致（新 release 或目录缺失）→ 定义面事实失效，必须重读定义面
- 状态条目来源是口头断言/旧记忆而非工具回执 → 无回执背书，按未知量处理
- 状态显式标'未验证/待核'的条目不在沿用范围
- 状态空白处的语义细节仍需定点补核，不能一并跳过：本集正是定点读 schema 才发现 chars_per_token 的 None 是'未提供'而非清空、PATCH 无法回滚，须 PUT 全量替换
