---
method_id: registry-listing-closes-dedupe-named-entry-bounds-unknowns-f9c2b27eb82f
name: registry-listing-closes-dedupe-named-entry-bounds-unknowns
description: 任务文本已点名登记入口（如『创建一个 Goal』『lane_open』）并给出全部绑定参数时，接口名就是未知量边界：去重以注册表清单回执为权威面，清单里没有同名记录即不存在，不再做全库内容检索；同族状态回执自述的唯一缺口（命名缺失配置＋重试提示）按『补字段值=当前工作区→重试』机械关闭后直呼入口；工具的存储物理布局与实现源码位于合同之后，只有入口本身报非配置类故障时才成为正当未知量。本集在清单回执已关闭去重后仍逆向实现与存储层（rg 实现→find 数据文件→无关目录→config 内部），多耗约 8 次调用。
aliases: 查重别全库扫先看目标清单回执, 工具点名了就别翻它源码和数据文件, 缺哪个配置回执里写着呢补上就重试, 建goal和lane前先查有没有重复的, 存储位置不用知道调工具就行
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:372b9ccf-bce6-4d53-bbb2-473317632a4d:0:a3cdcc31a9bb0ff6b328
evidence_refs: learning:learn:e93bf935cbfc
created_at: 2026-12-21T12:52:49.027349+08:00
updated_at: 2026-12-21T12:52:49.027349+08:00
---
## Trigger
任务点名登记入口（goal/lane_open 类原生工具）并给出完整绑定参数（分支/工作树/base/paths/目标状态），且同族状态回执已提供记录清单或自述一个命名缺失配置字段。

## Discriminator
动手前已见两条事实：(1) 协调状态回执已列出窗口内全部 4 个目标及标题、其中无本补丁记录——存在性去重已被权威面关闭；(2) 同族状态回执自述唯一缺口为命名配置字段（repo_root 未配置，并提示检查仓库路径后重试），取值即 pwd 所示工作区。入口被点名 ⇒ 其存储布局与实现源码不在本次未知量集合内。

## Short path
- 调注册表清单回执回答去重；命中同名/同分支记录即停，回报既有 ID，不创建
- 一次定点物证核对（git worktree list 按分支词过滤）确认任务断言的 worktree/branch/base
- 把回执点名的唯一缺失配置字段补上（repo_root=当前镜像工作区路径），不追加任何发现动作
- 按任务文本给定参数直呼被点名的 goal/lane 登记入口，从原生回执读取 ID/版本/状态
- 回读清单确认新记录在册且 active，停止

## Stop conditions
- 清单回执已含同名/同分支记录：停止创建，回报既有 ID 与版本
- 原生登记回执给出真实 ID+版本+目标状态：用户所需事实已权威闭环
- 被点名入口报非配置类故障（数据损坏、权限拒绝、CAS 冲突）：才转入实现/存储层排查分支

## Verification
- ID/版本必须来自原生登记回执，不得以直接读存储文件替代
- 回读注册表清单可见新 Goal 且状态 active
- lane 回执中的 paths 与任务白名单逐项一致

## Counterexamples
- 注册表不可达、或需跨窗口/历史去重旧记录时——内容级检索才成为正当手段
- 点名入口报非配置类错误（store 损坏、权限拒绝），读实现与存储层即为下一步未知量
- 任务本身就是修存储布局或做离线数据分析——存储层是工作对象而非越界
- 任务未点名入口（只说『把 lane 登记一下』）：先从文档/历史回执发现工具合同才是第一未知量
