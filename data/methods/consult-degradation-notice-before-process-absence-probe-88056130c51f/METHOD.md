---
method_id: consult-degradation-notice-before-process-absence-probe-88056130c51f
name: consult-degradation-notice-before-process-absence-probe
description: 受限执行面（沙箱）的启动回执会逐字声明已知降级命令（如 ps 在沙箱内 exec 即拒 EPERM，并给出 lsof/sysctl/launchctl print 等替代）。做『没有同类任务在跑』这类否定性确认前先读该声明：被点名命令的任何产物——包括复合命令里 || echo 的兜底串与管道整体退出码 0——都不是证据；一旦误用且回执出现 denial stderr，整体作废并换用 rc 语义明确的探针重验一次。既避免把降级回执误读成『已确认无运行』而放行重型一次性授权动作，也避免拿到明确否定 rc 后继续叠加多种探查。
aliases: 跑重活前先确认没有同类任务在运行, 环境提示哪些命令不能用, lsof查进程归属, 管道整体成功掩盖内层命令失败, 防止把『没证据』当『已确认没有』
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:a25db5e4-c10c-45aa-a9d0-736441c2742d:0:4dddedd58173b169333d
evidence_refs: learning:learn:f790c7131503
created_at: 2026-11-29T12:15:42.521140+08:00
updated_at: 2026-11-29T12:15:42.521140+08:00
---
## Trigger
沙箱/受限执行面（启动回执已声明部分命令为已知降级）中，启动重型、一次性授权动作前需要否定性确认『当前没有同类任务/进程在运行』。

## Discriminator
首条工具回执 banner 中逐字列出的已知降级清单：被点名命令（ps）的输出不作数，含 || echo 兜底串与管道整体退出码 0；清单同时已给出可用替代通道（lsof、sysctl、launchctl print），且 pgrep 这类 rc 语义直接回答存在性的探针不在降级清单内。

## Short path
- 读首条工具回执携带的执行面声明，记下被点名的降级命令与推荐替代
- 对『是否有同类在跑』直接选不在降级清单内、rc 语义明确的探针（如 pgrep -f 精确模式）
- 若已误用被点名命令且回执含 denial stderr：整体作废该回执，不把兜底 echo 或退出码 0 当确认，换探针重验一次
- 取得明确否定 rc 后即执行授权动作；报告时注明哪份回执有效、哪份作废

## Stop conditions
- 探针自身无 denial 且返回明确 rc（如 pgrep rc=1 = 无匹配）→ 否定结论成立，进入下一步
- 替代探针也被拒 → 不得下『不存在』结论，如实报告无法确认，改依赖其他证据（如互斥 phase 成功取得）或停在该未知量交用户裁决

## Verification
- 结论引用的回执中，探查命令自身无 EPERM/denial 类 stderr
- 复合命令/管道的整体退出码不作为内部探针成功与否的证据
- 否定结论仅由 rc 语义直接回答存在性的命令支撑，报告需区分有效回执与作废回执

## Counterexamples
- banner 未声明降级或非沙箱环境：ps 正常可用，直接用 ps，不必绕行替代探针
- 待决事实是阳性归因（找 PID 并定位其归属目录）而非否定存在：仍需选可用探针，但『兜底串作废』规则不针对此场景
- 全部进程探查通道均被拒：本方法只禁止伪造否定结论，不要求无限枚举替代，应如实报告无法确认
- 对长文档做分段读取判断某记录是否存在（coverage 标 source_partial）：由 gate-negative-existence-claims-on-partial-coverage 覆盖，不套用本卡
