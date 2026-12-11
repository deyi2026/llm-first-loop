---
method_id: screen-bounds-check-before-click-failure-attribution-d288c8554708
name: screen-bounds-check-before-click-failure-attribution
description: 一次桌面/连接器自动化点击在 UI 上无任何可观测效果且归因未知时，第一未知量不是布局、覆盖层或后端，而是『这次点击是否物理落在屏幕内』。用同一 run 已回执的 desktop_perceive status（bounds_pt/scale/显示器数）与历史记录里的原始点击坐标做一次算术对照：点(pt)单位下出界 ⇒ 点击未落地，布局挤压/覆盖层拦截/事件未绑定/产品 bug 等整条 UI 归因链被证伪；在屏内 ⇒ 才需点击时刻截图或连接器命中回执进入 UI 层归因。本集单屏 1512×982pt 对照 x=2090/2248 直接证明点击不可能命中，『Network 无 POST/GET』因此不构成产品 bug 证据。
aliases: 点击没反应先查坐标, 按钮点了没网络请求, 坐标超出屏幕宽度, 点击到底落没落在屏上, 桌面自动化点击落空归因
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2495:015009d7d7c73dbec6cb
evidence_refs: learning:learn:70753f69755d
created_at: 2026-12-06T05:47:33.773367+08:00
updated_at: 2026-12-06T05:47:33.773367+08:00
---
## Trigger
经由连接器/桌面自动化触发的 GUI 点击没有产生任何可观测效果（如无网络请求、无状态变化），失败原因未知，且历史记录或任务状态里留有该次点击的原始坐标数值。

## Discriminator
本 run 已回执的显示器几何（desktop_perceive status 的 bounds_pt、scale、显示器数量）与被记录点击坐标之间的算术关系：按点(pt)解释时坐标是否超出屏幕边界。该判定只依赖当时已到达的几何回执与已有坐标记录，不需要读页面 DOM、事件日志或后端。

## Short path
- 从任务状态/回执中取出失败点击的原始坐标（未知量：点击是否落在目标页面内）
- 一次 desktop_perceive status 取显示器 bounds_pt/scale 与显示器数（未知量：坐标空间的边界与单位）
- 按点(pt)解释做算术对照：出界 ⇒ 点击未落地，布局/覆盖层/事件绑定/后端/产品 bug 等候选全部不必逐一排查
- 在屏内或像素单位 ⇒ 几何闸不排除 UI 原因，升级为要点击时刻截图或连接器命中回执再归因
- 结论一旦完整解释原始失败观察（如无网络请求）即停止，不进入布局修复或后端排查

## Stop conditions
- 坐标-边界对照已判定『不可能落地』且该判定足以解释原始失败观察（如无网络请求）
- 连接器回执或点击时刻截图已直接给出命中目标与否，几何推断不再需要

## Verification
- 用 status 回执自身字段语义（bounds_pt、scale、显示器数）确认单位与边界，不凭记忆假设坐标单位
- 结论按单位二分支表述（点 vs 像素），出界结论限定在点单位解释下，不把未证实的单位断言当定论

## Counterexamples
- 坐标在屏内或在多显示器联合覆盖范围内：几何闸无法排除布局/覆盖层/事件原因，仍需点击回执或截图
- 连接器回执已明确报告命中元素或附点击时刻截图：直接以回执为准，跳过几何推断
- 无头浏览器或虚拟显示环境，自动化坐标空间与物理屏幕无关：该几何闸不适用
- 失败观察不是『点击无效果』而是点击生效后响应错误：几何从未受质疑，不套用本方法
