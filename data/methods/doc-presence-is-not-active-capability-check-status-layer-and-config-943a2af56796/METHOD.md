---
method_id: doc-presence-is-not-active-capability-check-status-layer-and-config-943a2af56796
name: doc-presence-is-not-active-capability-check-status-layer-and-config
description: 在『某环境/项目是否具备能力 X』的判断或对比任务中，仓库里的 DESIGN/提案/governance 文档命中只能证明『被设计过』，不能证明能力存在或生效。按证据成熟度分层裁决：状态头（DRAFT/NO ENFORCEMENT/尚未实现）定 designed；已实现但配置取值为空/关 → shipped-but-off；活体回执 → active。先读状态头再核配置值，两处一致才把维度计入对比结论；命中数与篇幅不是任何层的证据。外部侧同理：营销文章 < 官方 README/仓库 API，逐条纠偏。残余不可核主张单独标注。
aliases: 有文档不等于已上线, 设计稿算不算能力, 查功能是不是真的开着, 配置空着就是没启用, 别把规划当现状对比, DRAFT 文档怎么采信
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:909cd474-8f3f-4edb-8094-009d0d8ebb8f:8:08534d627cbb08a4c137
evidence_refs: learning:learn:7e362aaaa56a
created_at: 2026-12-04T07:50:17.963956+08:00
updated_at: 2026-12-04T07:50:17.963956+08:00
---
## Trigger
任务要求判断或对比某环境/项目『是否具备能力 X』（配额闸、审查门、调度、持久化等），文档检索返回大量 DESIGN/RESULT/governance/提案类命中，命中数量与篇幅看似已回答『有没有』。

## Discriminator
候选证据自带成熟度分层，读正文前即可定位：① 文档状态头（如 DRAFT / NO ENFORCEMENT AUTHORIZATION、『尚未实现』）；② 激活条款语义（『未配置时完全 OFF』）；③ 运行时配置实际取值（如 task_budget_canary_config 为空字符串）。①+③ 共同决定该能力处于 designed / shipped-but-off / active 哪一层；命中数量与文档篇幅不是任何一层的证据。

## Short path
- 先一次性取环境侧骨架事实：规则/能力 SoT 一份 + 一份运行态能力回执（architecture_status/config），建立对比维度清单
- 对每个能力维度做一次定向文档检索；把命中数记为『待分类』而非『存在』
- 读最相关文档的状态头/状态字段（前几十行即可），回答『设计还是已实现』
- 再核运行时配置/开关实际取值，回答『已实现是否已启用』；空值按文档声明的语义判 OFF
- 外部侧同法分层：二手文章 < 官方 README/仓库 API，逐条纠偏后再进对照表
- 每个维度归层后即成稿，不可核项单独列『仅来源声称/未核清单』，停止

## Stop conditions
- 每个被比较的能力维度都已归入 designed / shipped-but-off / active 之一，且有状态头与配置值两处证据支撑
- 文档状态与运行时配置相互印证（或分歧已显式记录）后不再追加读取
- 不可核实主张已降级为『仅来源声称』，不再为其扩大检索范围

## Verification
- 对任何『已生效/未生效』断言，核对文档状态头与运行时配置取值两处证据是否一致，一致才定稿
- 自报数字/案例（性能、用户量）与已核实事实分列，不混入对照结论

## Counterexamples
- 未知量本身就是『项目对 X 的设计意图/规划』：DRAFT 文档正是答案，把它降级为『未生效』会答错问题——先确认问的是现状还是意图
- 无状态文档文化的小项目/外部库：README 一句声明就是最高证据层，机械要求 DESIGN→RESULT→governance 链会过度索取
- 文档称已启用但运行回执可能陈旧（进程未重载）：单读配置文件不足以证明活态，需按加载链端点另验，本卡不覆盖活体验证
- 能力在本回合回执中已被直接观察生效（如强制模式实际拦截了行为）：活体回执即最高层，无需再走文档分层
