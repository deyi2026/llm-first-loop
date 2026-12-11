---
method_id: named-target-toolself-verdict-before-manual-sweep-cc123c33830a
name: named-target-toolself-verdict-before-manual-sweep
description: 当待决未知量是『某项优化/调优/开关对这台机器上这个具名已安装目标是否适用』，且拥有该目标的 CLI 在 usage 中自证存在只读、可按名字指向目标的 verdict/plan/dry-run 子命令时：先对具名目标跑这个探针，用一行目标专属回执裁决适用性；回执声明被专属 runtime 接管的支线直接关闭，不再去通用手册里求证。手册阅读随之从全量缩到只覆盖回执未管的开关；只读性先用 help 确认，防止把探针跑成有副作用的扫描。
aliases: 先问工具自己, 工具自检代替翻手册, 一句话裁决要不要调, 把模型名喂给 CLI 先拿结论, 别先啃大部头文档, 调优适不适用直接试
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:17e1fee1-016d-4add-84cd-7e9c8a8568c8:188:c5f487ba7d4de78ec120
evidence_refs: learning:learn:22294fb05d9a
created_at: 2026-11-27T18:08:21.407044+08:00
updated_at: 2026-11-27T18:08:21.407044+08:00
---
## Trigger
问题形如『如何让 X 发挥更好/X 要不要调优/哪些开关适用』，X 是本机具名且已安装的目标（模型、服务、配置档案），且其所属 CLI 的 help/usage 已可见带目标参数的只读裁决类子命令。

## Discriminator
工具自身回执已展示的子命令描述（如『show exactly what a sweep would search, and why not』）与 target 语义（接受已安装名的唯一片段）＝适用性问题可在目标上一句话内裁决；而通用手册的基准表针对其他 family/硬件，对本目标只有背景价值。该判别物在进入宽文档阅读之前就已出现在 help 回执中。

## Short path
- 从上下文锁定唯一目标名（本机正在跑的那个实例），未知量=适用开关与调优路径
- 读一次该 CLI 的 help/usage，确认存在只读目标化探针并核实其无副作用语义
- 立即把具名目标喂给探针，取一行目标专属裁决；被声明接管的支线当场关闭
- 对裁决未覆盖的开关，按参数表做一次定向读取后逐条实测（on/off 对照、固定 token 数与次数）
- 剩余差距用机器状态指标归因，显式区分实测与推断；问题已答即停

## Stop conditions
- 探针回执点名目标并给出适用性裁决→该支线关闭，不再为适用性翻通用文档
- verdict 未覆盖的开关已逐条实测且可交付结论
- 探针缺失、目标名歧义或探针有副作用→才退回文档排查与通用手册路径

## Verification
- 回执必须包含目标名或其唯一片段，证明探针解析到了目标而非泛化输出
- 性能数字附测量条件（token 数、次数、GPU 独占性），推断性归因标注未对照
- 被关闭的支线引用回执原文佐证，不靠记忆转述

## Counterexamples
- CLI 没有只读探针，或该子命令实际是长时间扫描且会保存 preset——help 未明示只读时先小步验证，不行就不跑
- 问题超出 verdict 覆盖面（按工作负载选开关、资源挤占归因）——文档与实测仍不可省，『无需调优』不等于『没有提速空间』
- 目标未安装或名称不唯一，探针可能静默解析到别的目标
- 工具 verdict 与手册/当前版本不一致（陈旧缓存）——以当前版本实测为准，verdict 只作分支参考
