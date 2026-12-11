---
method_id: resolve-def-surface-and-production-call-site-before-scripting-preflight-835bfc1513be
name: resolve-def-surface-and-production-call-site-before-scripting-preflight
description: 任务指令或交接文本以散文点名内部 API/闸门，并要求对某个已 pin 的 release 源码编写只读预检/验证脚本时，散文里的符号名只是假设而非契约。写第一条脚本前，先对该 commit 的相关模块做 1–2 条只读枚举：def/class 签名清单，以及生产入口对目标闸的真实调用点上下文；随后只用已见定义的符号组装脚本，并逐参数照抄生产调用形状（kwargs 名、env/env_file 喂法、配置投影路径），不自造参数。本集把“脚本报错→补读源码→改参数”循环（3 次失败脚本、约 5 次补读）压缩为“枚举 1–2 条 + 脚本一次跑通”；预检仍须保留负例对照。
aliases: 别照抄任务书里点名的接口, 动手前先把函数定义摸一遍, 真实入口怎么调就照着怎么写, 改参数不如先看定义, 少跑几轮报错改码的写码顺序
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:6551:61d5c2dcb28f7ed82d0c
evidence_refs: learning:learn:9c018ff75183
created_at: 2026-12-11T11:50:04.544365+08:00
updated_at: 2026-12-11T11:50:04.544365+08:00
---
## Trigger
指令/交接散文点名内部 API 或闸门（如“某解析器的快照函数”“某隔离校验（含某设置项）”），要求在 pinned release 源码上做只读预检或验证，而脚本将调用你尚未在该源码里读到定义的符号——即待调用符号与已读定义面之间存在未核验差集。

## Discriminator
在写第一条脚本的时刻：散文点名的每个符号能否在已 pin commit 的 def 面中指认到定义，尚未被检查——而当时已在手 commit 号、git show 通道与配置字段映射表，距完整 def 面只差一条“git show <commit>:<module> | grep 签名/调用点”。随后出现的“模块无此属性”与“函数不收该关键字参数”两类报错，正是未核定义面直接导致的可预见失败。

## Short path
- 确认 pinned commit 与目标模块路径，直接复用指令已给出的标识，不另开发现分支。
- 写脚本前先发 1–2 条只读命令枚举 def 面：各相关模块的 def/class 签名，加生产入口对目标闸的调用点及其上下文。
- 只用 def 面中实际存在的符号组装脚本；调用形状逐参数照抄生产调用点（含 env/env_file、配置投影的喂法），不自造 kwarg。
- 预检一次运行；若 ok=False，按回执 reasons 点名的缺项做一条定点跟进，不改脚本重猜参数。
- 目标闸通过且负例（无授权环境仍拒绝）成立即停止预检，转入指令的正式后续步骤。

## Stop conditions
- 预检以与生产同形的调用取得目标闸 ok=True，且负例对照仍被拒绝：预检闭环，停止一切源码枚举。
- def 面显示散文点名符号不存在：改用实际存在的最近似定义并在回执中注明差异，不再尝试散文原名或拼写变体。

## Verification
- 脚本内每个被调用符号都能在 def 面枚举输出中指认到对应 def/class 行号。
- 预检调用参数形状与生产入口调用点一致，或每处差异都有可解释依据（如显式补传设置中的数据根）。
- 回执含负例对照：无授权环境下闸仍拒绝，证明预检不是靠放宽条件通过。

## Counterexamples
- 散文点名的 API 是有版本文档的稳定公开契约（SDK/外部接口），目标源码 def 面不可得或不属本仓库：按契约直接调用，无需源码核验。
- 目标源码尚未 pin 或不可读（纯规划/设计阶段）：无法枚举 def 面，只能写防御式探测脚本，本方法前提不成立。
- 一次性单行探针、试错代价≈一次 grep：前置枚举不划算，直接试错即可；本方法面向多调用、需落盘回执的预检脚本。
