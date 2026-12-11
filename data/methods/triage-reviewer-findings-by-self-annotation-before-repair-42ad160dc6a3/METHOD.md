---
method_id: triage-reviewer-findings-by-self-annotation-before-repair-42ad160dc6a3
name: triage-reviewer-findings-by-self-annotation-before-repair
description: 独立审查的 REVISE（或 PASS 但 findings/p1 非空）判决中，finding 的 evidence 常自带未核实标记（跨批未核实、内容检索不可用、非已确认缺陷、non-blocking note）。这些标记把指控降级为『核查缺口』而非缺陷证明：先用回执点名的 child_id 取真实终态，再在冻结 head 上直读被点名行段，做兄弟实现/被调源码/测试清单对比逐条裁决，然后按裁决分诊处置——成立缺陷→最小修复+真实夹具 RED→GREEN；证据或测试缺口→补集成/接线证据；证伪→零生产 diff 的证据报告。禁止对 P1 清单盲改生产代码或无限重审；PASS-with-findings 按门禁契约仍不计有效 PASS，须正式重审而非私下认可。
aliases: 审查说跨批未核实的P1到底要不要修, reviewer自述检索不到就指控缺陷怎么核实, 判定过了但带着意见算不算数, REVISE意见逐条对源码再决定改不改, review意见里哪些是真缺陷哪些是误报, 门禁打回后最小修复还是补证据
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3405:ae1318aa106e70cbd282
evidence_refs: learning:learn:15ca60d2e83b
created_at: 2026-12-06T05:22:03.836676+08:00
updated_at: 2026-12-06T05:22:03.836676+08:00
---
## Trigger
独立审查/门禁返回 REVISE 或 PASS-with-findings，且 finding 的 evidence/附注含自述未核实标记（跨批未核实、内容检索不可用、非已确认缺陷、non-blocking），或任务政策明示『只修真实缺陷、勿为审查误报盲改』。

## Discriminator
finding 自带的自述标记类别（未核实缺口 vs 具体缺陷证据）＋冻结源码上当时即可观察的形状对比：同一巡检/循环内兄弟步骤的异常收敛范围、被调函数实际的迭代与取键形状、被称『缺失』的回归是否在测试清单/定义点真实存在、方法签名与全部调用点是否匹配。修复决策前这些事实已在手。

## Short path
- 用义务查询动作取 gate 义务态与点名 child_id；只读账本核过期单元终态，不做宽发现面枚举
- 按点名 child_id 逐个取真实 verdict 与 findings，逐字记录每条的自述标记
- 每条 finding 在冻结 head 直读被点名行段：catch 范围类断言做兄弟实现对比；『缺失/不存在』类先查测试清单与定义点；签名类核对全部调用点形状
- 分诊处置：成立→最小修复（对齐兄弟惯用形态）+ 真实夹具 RED→GREEN；缺口→补集成/接线证据测试；证伪→零生产 diff 的证据报告
- 主干既有、非本批 diff 的问题只报告不改；新 head 提交+CAS+manifest 增量；正式新 plan 独审且不复用旧 PASS
- 持续推进到唯一需要 Host 签发的节点才 HOLD

## Stop conditions
- 每条 finding 都有 file:line 级裁决记录；生产 diff 仅含存续缺陷的最小修复
- PASS-with-findings 的单元：不改代码，但按契约不计有效 PASS、走正式重审
- 全部单元真实 PASS 之前不请求 Host 签发；身份不匹配的旧 PASS 不复用为新依据

## Verification
- 修复项有修复前 RED 与修复后 GREEN 的真实回执（真实 fixture/事件存储，非 mock 或口头声称）
- 负例证据：失败步骤的 held 日志可见、异常会话零副作用、后续兄弟步骤真实推进
- 证伪项的报告附冻结源码行段引用；新 head 与 lane CAS、manifest 增量三方一致

## Counterexamples
- finding 已附可复现的具体证据（确定性红测试/traceback）且无自述未核实标记：这是已证缺陷，直接最小修复即可，不必再走逐条裁决回合
- 断言只对真实运行行为成立、而静态源码可能与运行版本漂移（schema/runtime 差异）：不能只凭冻结源码静态裁决，须查真实运行面
- 问题定义在本批 diff 之外的主干既有代码：即使成立也不进本轮修复 diff，只报告，避免冻结 head 无谓漂移
- 无门禁契约的本地探索/讨论任务：不需要此分诊仪式；裁决自有历史断言应走既有定义面对照方法而非本卡
