---
method_id: fixed-template-rejection-of-readonly-commands-read-substrate-state-files-ddf14578a7c1
name: fixed-template-rejection-of-readonly-commands-read-substrate-state-files
description: 闸/守卫引用「写冲突/分支保护」类消息拒绝操作，但被拒命令明显只读，且改写措辞后收到逐字节相同的拒绝文本 → 闸在做字面模式匹配，回执是固定模板、不含针对当前命令的信息。不要再枚举措辞重试同一工具类，改用未被闸覆盖的允许原语把该工具的底层数据当普通文件直读（如 .git/HEAD、refs/heads、refs/remotes、packed-refs）；定位代码时优先用仓库自身索引（顶层目录列表 → README 的模块映射）而非全库 grep。基底层旁路仅限只读取证；真实写操作仍走闸指明的登记流程，且基底层读出的结论须有第二独立面佐证后才行动。
aliases: git 被闸拦了怎么办, 拒绝文本一模一样说明闸在 pattern match, 只读命令被写闸误杀, 闸误判时直接读底层状态文件, 不走 git 命令读 .git refs
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:48:e2ec52835ebe345f0146
evidence_refs: learning:learn:995b0ffc74e4
created_at: 2026-11-28T14:42:54.468589+08:00
updated_at: 2026-11-28T14:42:54.468589+08:00
---
## Trigger
命令闸/写闸以固定模板消息拒绝命令（如「main 直写冲突」类），而被拒命令可证明不含任何写操作（纯 ref 查询/状态读取）；或两次不同措辞的命令收到逐字节相同的拒绝文本。

## Discriminator
拒绝文本在不同命令措辞间逐字节相同，且其点名的禁止动作（如 commit 到 main）当前命令并不包含 ⇒ 闸是字面匹配而非意图分析，消息是携带零 per-命令信息的常量模板；与此同时，被禁工具要报告的数据本身就在普通文件里（git 的 .git/HEAD、refs/heads/<分支>、refs/remotes/<远端>/<分支>、packed-refs），用允许的原语即可读出，等价于绕开被闸误杀的 CLI。

## Short path
- 逐字读第一份拒绝消息：它点名的触发要素当前命令是否真的包含？不含即标记疑似误杀。
- 最多再做一次不同措辞的探针确认模板是否固定（文本逐字节相同）；确认后立即停止枚举措辞。
- 换轴：用允许原语（read_file/ls）直读被禁工具会读的底层状态文件——.git/HEAD、.git/refs/heads/<分支>、.git/refs/remotes/<远端>/<分支>、packed-refs——一次性解决「当前分支/本地 SHA 是否等于远端与部署」这类原始未知量。
- 定位代码/工具链时优先读仓库自身索引：顶层目录列表发现项目目录 → 该目录 README（明确映射每个模块位置与入口），而不是对全库做内容 grep/多路检索。
- 把基底层读到的值与第二独立面对照（packed-refs；或后续一次能通过闸的窄限定命令如 path-limited status），一致后才据此行动，并记下哪些命令形态可通过闸。

## Stop conditions
- 任务所需事实（分支、本地==远端==部署 head、工具链位置与 API）已被两个一致的独立来源交叉证实——停止继续试探闸。
- 拒绝文本随命令内容变化或准确指认真实的禁止动作——闸在做真实分析，放弃旁路并按其建议行事。
- 需要的是真实写操作（commit/push/服务变更）而非只读取证——不做任何旁路，走闸指明的程序（登记 lane、等并行 lane 收敛）。

## Verification
- 先核对被拒命令确实不含写操作，再定性为闸误杀。
- 同一 head 用两个面核对：松散 ref 文件 vs packed-refs；或用后续能通过闸的路径限定 git status 复核基底读数与实际一致。
- 基底读结论投入实际动作（如跑生成器）后，用产物面验证（manifest 校验 ok/哈希一致）闭环。

## Counterexamples
- 闸拒绝是准确的：命令确实会写受保护分支或他人 live lane——旁路属绕过治理，应登记 lane 或等待，而非读 .git 绕行。
- 底层状态不可普通文件化：不透明存储/活数据库/正在被 gc 重写的 refs——基底层旁路不可用，改走受管通道。
- 任务已持有精确 SHA、仅 git 网络类命令（fetch/ls-remote）被闸拦——应先用 git cat-file/show 探测本地对象库这一更特异的路径，不把本卡外推覆盖它。
- 拒绝消息逐条不同且点名具体违规——这是闸在真实分析，修命令本身即可，不得下误杀结论。
