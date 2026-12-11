---
method_id: preamble-platform-table-gated-probes-with-payload-verified-receipts-2f84a98ff087
name: preamble-platform-table-gated-probes-with-payload-verified-receipts
description: 受管沙箱会话里，开局回执已声明平台与降级/替代命令表（如 macOS 的 ps/launchctl 陷阱与指定替代）。用表外工具（GNU timeout 类）给慢命令限时必然缺席；而 `;`/`||` 复合链的退出码只反映尾段，会产生 exit 0 但预期数据段为空的假成功，极易被误读为“清单为空/不存在”。方法：组合探针前先对照该表剔除缺席工具，限时/限输出交给 grep/head 管道或 git 原生有界子命令；回执判成败以“预期数据段非空 + stderr 无新增错误”为准，不单看退出码；确认缺席后去掉包装器、保留过滤管道同形状重发一次即停，不得升级为更宽搜索。反面：把 exit 0 当整链成功并据空数据段下否定结论；已声明平台后仍引用表外包装器。
aliases: macOS 下限时命令用什么替代, 命令回执说成功了却没数据, 一串命令只有最后一段决定成败, 工具60秒被掐后怎么改下一条, 空输出别当成不存在
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:2262:d3fc4503b327fb137c4d
evidence_refs: learning:learn:1fcb6de03195
created_at: 2026-12-04T22:43:48.428856+08:00
updated_at: 2026-12-04T22:43:48.428856+08:00
---
## Trigger
刚发生工具级超时（如 60s）需要重新获取同一未知量，或一条复合 shell 探针回执 exit 0 但 stdout 缺预期数据段、stderr 出现缺席工具类错误；且开局沙箱 preamble 已声明平台与降级/替代命令表。

## Discriminator
三个调用前/回执内即可观察的事实：① preamble 的平台/降级/替代表，直接判定哪些工具在该环境缺席、替代是什么；② shell 复合链退出码只由尾段决定的语义，exit 0 不担保前段成功；③ 回执 stdout 是否含预期数据段、stderr 是否新增缺席/权限错误。三者齐备即可判定真实成败，无需重跑探针。

## Short path
- 组合探针前对照 preamble 替代表：剔除平台缺席工具，限时/限输出改由 grep/head 管道或 git 原生有界子命令承担
- 命令内用固定 echo 标记分隔预期数据段
- 回执判定：预期段非空且 stderr 过滤已知降级清单后为空才算成功，否则定位真实失败段
- 若属缺席工具：去掉包装器、保留过滤管道重发一次；目标绑定/清单取得即停
- 同一次未知量上禁止从缺席失败升级为全树重搜或换宽工具重试

## Stop conditions
- 预期数据段非空、stderr 无新增错误，目标信息已取得
- 复发一次仍失败且确属平台级缺失 → 改用 preamble 指定的替代命令或如实报告阻塞，不再重试

## Verification
- stdout 含预期 echo 标记及其后的真实数据行
- stderr 逐条对照 preamble 已知降级清单，确认无新增缺席/权限错误
- 任何否定性结论（清单为空/不存在）必须由非空 payload 支撑，不得由 exit 0 加空段推出

## Counterexamples
- Linux 等平台或目标工具真实存在且任务确需墙钟上限（网络探测、潜在死锁等待）——包装器是正确工具，不应预排除
- 各命令独立下发、无 `;`/`&&` 链时，退出码即该命令真实结果码，只需常规检查，不必升级为本方法
- stderr 噪声属于 preamble 已声明的已知降级（如 setuid ps EPERM），不构成失败信号
- 目标信息不在任何清单/registry 中而是全新未跟踪产物——应做目录级列取，而非过滤已有清单
