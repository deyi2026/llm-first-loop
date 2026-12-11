---
method_id: reproduce-gate-red-on-own-invocation-then-minimal-behavior-preserving-ex-922aad80c48b
name: reproduce-gate-red-on-own-invocation-then-minimal-behavior-preserving-extraction
description: 受审 delta 触发静态诊断门禁红（如『Code is too complex to analyze』指向被本次改大的函数）且治理禁止 type ignore/降 ratchet 时，按门禁自身口径修复：先复刻门禁脚本声明的调用方式与作用域复现 RED 并定位唯一红项；在基线（main）跑同一检查归因（基线 0 红→红属本 delta），不修历史债；再沿诊断自述方向与同文件既有抽取先例，把本次新增的内聚分支做零行为变化外提（保持 await/取消/yield/异常/副作用与返回次序逐行一致，补丁两阶段唯一命中校验），最后同口径验证归零＋全树 ratchet new=0＋ruff＋受影响真实回归。遇权限/环境阻断不绕过，冻结指纹移交精确授权对象。
aliases: 函数太复杂没法分析怎么拆, 新红先归因是不是自己改出来的, 定向复跑同一检查验绿, 巨函数瘦身但零行为变化, 类型检查报代码太复杂, 门禁卡复杂度上限
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4378:10dc74891387edd60f28
evidence_refs: learning:learn:b9c00d2586d0
created_at: 2026-12-06T14:42:29.415849+08:00
updated_at: 2026-12-06T14:42:29.415849+08:00
---
## Trigger
受管候选/在审 delta 上出现静态诊断门禁红（如『Code is too complex to analyze』指向单个被 delta 增大的函数），要求最小修复且治理约束排除豁免手段（禁 type ignore、禁降 ratchet、不拆交付批次）。

## Discriminator
动手前当时已有三件事把修复空间收窄：(1) 诊断文本自述修法方向（『refactoring into subroutines』），排除类型修/豁免路线；(2) 同文件既有抽取先例的 docstring 记录了对同一函数、同一原因的历史外提与登记基线，证明被接受的模式是内聚块外提＋『逐行一致』；(3) 门禁脚本段落给出精确调用与 ratchet 语义（historical/current/new=0），定向 RED 必须复刻该调用与作用域，并可先用基线归因（main=0 红 → 红确系本 delta 引入）。

## Short path
- 用门禁脚本自身声明的调用方式只测被改文件，复现 RED 并定位唯一红项
- 在基线（main）上跑同一检查确认 0 红，把红归因到本 delta，不把历史债纳入修复范围
- 读函数边界与既有抽取先例 docstring，锁定本次 delta 新增的内聚分支为抽取对象
- 脚本化补丁＋两阶段唯一命中校验后外提；保持 await/取消/yield/异常/副作用与返回次序逐行一致，不加豁免
- 复跑同一检查到 0 红 → 全树 ratchet new=0 → ruff → 受影响真实回归
- 全绿后冻结指纹；遇权限/环境阻断不绕过，移交精确授权对象

## Stop conditions
- 目标检查在该门禁口径下归零，且全树 ratchet new=0、changed_file_diagnostics=0
- 基线归因失败（main 同样红）→ 属历史债而非本 delta，停止扩张修复范围
- 诊断为 timeout/advisory/UNKNOWN → 不得当作红修或宣称通过，先恢复完整诊断数据
- 复杂度来自与循环控制流（yield/await/取消）纠缠的路径，机械外提会改行为 → 转设计级修复

## Verification
- RED 与 GREEN 用同一调用方式/作用域/输出口径对比（如 1 error → 0 error）
- 基线归因回执在案（main 同检查 0 红）
- 全树 ratchet 汇总 new=0 且被改文件零红
- 外提块与原内联块逐行一致；受影响真实回归全绿
- 补丁脚本两阶段唯一命中＋全部 edits applied 校验

## Counterexamples
- 诊断是真实类型不匹配而非复杂度上限 → 外提无效，应修类型
- 该红在 main 基线同样存在（历史债，ratchet 不阻断）→ 不属本 lane 修复范围，不顺手扩 scope
- 治理明确允许 type ignore/降 ratchet 的场景 → 先用更便宜的被授权手段，不必外提
- 目标块无内聚边界或与 yield/await 状态纠缠，机械外提会改行为 → 需设计级重构
- 检查以 advisory/UNKNOWN 收场（如超时）→ 无红可归零，先修数据完整性而非改代码
