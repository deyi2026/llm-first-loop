---
method_id: verify-producer-completion-before-mechanism-archaeology-03529fa8dbf4
name: verify-producer-completion-before-mechanism-archaeology
description: 闸门/校验回执报『产物缺失或不可读』且指名（或 next_step 就是）某条生产命令，而你记得该命令已跑过、产物仍缺时：第一未知量不是『机制哪里变了』，而是『那次运行是否真的跑完』。用生产命令自身的完成证据一步判别：调其 job 回执看完整输出与真实退出码，或原样重跑全量捕获。经管道尾部截断的回执报的是管道末段退出码，exit=0 不可信；输出中残留的堆栈与运行时版本尾行才是真信号（如 spawnSync tsc ENOENT——构建从未写产物）。崩溃→按报错修环境（如 fresh worktree 缺 gitignored 的 node_modules，复用主 checkout）重建后重试；确证成功且产物仍缺（用点文件感知检查验证存在）→ 才升级为跨版本 dist 对比、读校验器/构建脚本的机制考古。
aliases: 构建静默失败假绿排查, 重跑一遍看完整报错再定位, worktree 缺依赖前端构建崩, 隐藏的点文件导致误判产物缺失, 发布被拒先查上次构建成没成
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:3843:49ce126e416dd8416917
evidence_refs: learning:learn:e93319ec0fb9
created_at: 2026-12-10T15:49:24.746584+08:00
updated_at: 2026-12-10T15:49:24.746584+08:00
---
## Trigger
下游闸门拒绝，理由是某产物缺失/不可读（绑定 manifest、dist 产物、报告文件等），回执指名其生产命令或把『重建产物』列为 next_step，而你以为该命令已经执行过。

## Discriminator
『已执行过』≠『成功完成』：当时即可取的判别事实是生产命令自己的运行证据——管道截断回执的 exit=0 是尾段命令的退出码，输出里残留的堆栈跟踪/运行时版本尾行证明实际崩溃，即产物从未被写出；只有确证成功后『仍缺』才支持机制假设。

## Short path
- 从拒绝回执提取三元组：缺失产物、指名的生产命令、next_step。
- 取该命令最近一次运行的完整回执（输出不截断、退出码不被管道掩盖），或原样重跑并全量捕获；未知量：完成还是崩溃。
- 崩溃→按输出点名的缺口修环境（如 worktree 缺 node_modules 就安装或复用主 checkout），重建，用点文件感知检查（ls -a / test -f）确认产物落盘，再重试闸门。
- 确证成功且产物仍缺→才做机制考古：从产物文件名顺 producer edge（grep 名称→读校验器/构建脚本），或对比上一 release 的同类产物。
- 闸门 retry 放行即停。

## Stop conditions
- 生产命令完整输出已点名根因（依赖缺失/ENOENT/编译错误）→ 直接修环境重建，不进入机制枚举。
- 闸门 retry 放行 → 停止。
- 生产命令确证成功、产物经点文件感知检查确实在位 → 转为单跳排查『闸门读取的路径/版本是否一致』。

## Verification
- 回执含生产脚本自印的成功标志行（如 binding 哈希/构建完成行），且该退出码属于生产命令本身而非管道尾段。
- 产物存在性用 ls -a 或 test -f <精确路径> 复核（点开头文件默认 ls 不可见）。
- 重试的拒绝原因应消失或变化且可解释，不能沿用旧原因蒙混放行。

## Counterexamples
- 拒绝原因是自描述的命名缺字段 contract diff（缺参数/缺凭证）→ 不涉及命令运行成败，直接按字段补齐重发。
- 生产命令回执已有成功标志且产物 ls -a 可见、闸门仍拒 →『闸门读错路径/版本』成为首选假设，机制对比从第一步就该做。
- 缺失产物没有唯一指名的生产者（闸门只说 invalid，多来源都可能产出）→ 完成证据无法判别，需宽发现。
- 生产命令不可安全重跑（一次性/有副作用）时不能拿重跑当判别，只能考古其既有回执，但『输出优先于 exit 码』的读法仍适用。
