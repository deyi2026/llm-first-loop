---
method_id: env-banner-capability-contract-portable-syntax-sweep-after-first-failure-94063a68544f
name: env-banner-capability-contract-portable-syntax-sweep-after-first-failure
description: 壳命令回执里的沙箱/平台 banner 是本会话的环境能力契约：它声明平台家族（如 macOS sandbox-exec）并列出已知降级工具与替代（ps→lsof、launchctl print 等）。当某条命令以语法/存在性类错误失败（invalid argument、command not found）时，这类失败在同一平台家族的同族专用语法/二进制上必然复现，不是偶发。应在第一次此类失败后立即按 banner 清扫本会话剩余计划命令，一次性替换为可移植等价（date +FORMAT 代替 GNU -Is 组合；perl alarm 或后台+kill 代替 timeout），而不是等下一条命令再次踩坑。语义级失败（依赖缺失、脚本逻辑）不适用本方法。
aliases: macOS 下 timeout 用不了怎么办, date -Is 报 invalid argument 换格式, 沙箱 banner 已知降级清单直接照做, BSD 没有 GNU 命令找等价写法, command not found 跨平台可移植替换
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:2034:57f813b8339401f41ae8
evidence_refs: learning:learn:52f252f8ca4f
created_at: 2026-12-21T11:28:06.600453+08:00
updated_at: 2026-12-21T11:28:06.600453+08:00
---
## Trigger
会话内还要继续执行 shell 命令，且回执 banner 已声明平台/沙箱环境（含已知降级清单），同时刚发生一条语法/存在性类命令失败（invalid argument / command not found）；或 banner 在场时对计划中的命令做预防性清扫。

## Discriminator
错误串指认的是语法或二进制存在性问题（如 date: invalid argument 's' for -I；timeout: command not found），而非数据/逻辑错误，且 banner 已明示平台家族——据此判定同族专用语法在本机必然失败，可在调用前剔除，无需再次试错。

## Short path
- 读失败回执的错误串与 banner，判定失败类别=语法/存在性而非语义（未知量：这条失败是平台语法问题还是脚本问题）
- 按 banner 的平台声明与已知降级清单过滤本会话剩余计划命令，列出同族非可移植语法/二进制（未知量：还有哪些命令会踩同一坑）
- 一次性替换为可移植等价（date +FORMAT；perl alarm 或后台+kill 代替 timeout；按清单 ps→lsof），每条保留输出校验（未知量：等价写法是否产出预期字段）
- 执行替换后的命令，成功即停；不对同族逐条试错

## Stop conditions
- 替换后的命令退出码 0 且输出含预期字段（如正确格式时间戳、目标脚本结果）
- 失败被新证据证明为语义级（依赖缺失、脚本逻辑、数据形态），转用对应方法而非本方法

## Verification
- 每条替换命令回执退出码 0，且输出含预期字段（如 ISO 时间戳格式正确、脚本 JSON 可解析）
- 本会话后续不再出现同族 command not found / invalid argument 类错误（可用 action/audit trace 复核）

## Counterexamples
- banner 未声明 macOS、宿主为 Linux/GNU 环境：GNU 语法是原生能力，替换反而多余
- 失败是瞬时/资源类（工具 60s 超时、网络超时）或 banner 已列明的降级（setuid ps EPERM）：不指向语法族，按既有降级清单处理即可
- 失败发生在可移植命令内部（ModuleNotFoundError、脚本断言失败）：属依赖/语义域，走 locate-project-env 类方法
