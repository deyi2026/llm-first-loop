---
method_id: map-self-description-surfaces-before-system-comparison-discovery-16befc4de759
name: map-self-description-surfaces-before-system-comparison-discovery
description: 对『本系统/本仓库某机制做得怎样、与外部方案差异、未来怎么走』类对比评析，动手前先做观测面规划：把本地未知量按答案类映射到系统自己的可枚举自述面——能力原语（registry/工具 schema）、权威运行态（状态口+账本统计）、设计裁决（RULE/DESIGN 按名直读）、实测样本（REPORT 按名直读）——每类一次定点读取。docs 采用 TYPE-日期-主题命名惯例时，一次主题 filename grep 即穷尽候选簇，拿到簇立即转精读；不换正则重列同一目录，不在定点读取之间插全根 ls/全量 config 等宽读。docs 内容检索 miss 后回执给的『最近参考』按时间序非主题序，主题不符不追。
aliases: 对比分析怎么收集本地证据, 写评析前先列必读文档清单, 按文件名把仓库材料一次搜齐, 别换着正则反复列同一目录, 现状数据一问便知别全盘翻仓
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:023387fb-6e46-4143-aa1f-ed846ebe41f9:13:d16160a017f52ef478f0
evidence_refs: learning:learn:51ccb25a981f
created_at: 2026-12-03T17:40:51.144452+08:00
updated_at: 2026-12-03T17:40:51.144452+08:00
---
## Trigger
用户要求对比/评析一个本机可达系统（自己所在仓库，可查其文档与运行态）的机制现状、与外部参照的差异及发展建议；外部参照系已在手，本地事实待观测。开局检索回执或仓库惯例已显示存在可枚举自述面（权威状态入口被点名、docs 按主题命名、工具 schema 可一次查询）。

## Discriminator
三个当时可见事实：①开局检索回执已明说权威状态入口可直查（回执原文『coordination_status 可直查』、账本为归属口径）；②docs/ 文件名遵循 TYPE-YYYYMMDD-主题惯例，主题词就在文件名里；③首轮主题 filename grep（68 行）已返回完整相关簇（dual-agent ADR/ANALYSIS、fleet-minimal-slice 等）。任一成立时『本地怎么观测』已缩成每类一次定点读，继续枚举只是重排已知候选。

## Short path
- 开局一次 store/docs 检索裁决后，先写观测面映射：能力原语→registry/schema 一次拉取；运行态健康→权威状态口与账本统计各一次；设计哲学/门禁→RULE/DESIGN 按名直读；实测样本→REPORT 按名直读
- docs 用一次主题词根并集 filename grep（如 parallel/lane/fleet/orchestr/peer/dual-agent 并集）拿候选簇，随即按名精读，不再改 pattern 重列同一目录
- 写进结论的关键断言逐条做定点定义面/回执核对（源码行号、状态查询回执原文），每条一次
- 综合外部参照系与本地观测成文；文档自述与运行态可能漂移的条目显式标未核或升级为实测

## Stop conditions
- 四类自述面各完成一次定点读取，每个本地未知量都有回执出处
- 候选 doc 簇全部按名精读或明确排除，无剩余未知量

## Verification
- 结论中每个实测数字/行号可指回具体回执；引用处区分『文档自述』与『本轮实测』两类出处
- 复核无同一目录第二轮枚举、无全根/全量宽读插入在定点读取之间

## Counterexamples
- 完全陌生仓库、无命名惯例、开局回执未点名任何权威入口：先宽枚举定位自述面本身是必要动作
- 未知量是存在性/归属类（资源是否在、被谁占用）：走逐路径点名探测与权威登记入口，不做主题读面式分析
- 外部参照系尚未在手（对比文章还没读）：先取外框架，本地自述面回答不了对比的外侧
- 文档自述与运行态已知漂移（文档头是旧快照或明示未实施）：该断言必须实测或读当前源码，不能引文档孤证
