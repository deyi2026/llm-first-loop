---
method_id: probe-fresh-process-before-blaming-production-for-inprocess-launch-test--73982afd9d74
name: probe-fresh-process-before-blaming-production-for-inprocess-launch-test-failures
description: 一组『模拟真实服务启动』的测试（进程边界被打桩，如 runpy/subprocess 被 mock）集中失败，且失败签名点名由已导入模块在 import 时冻结的派生态（模块级默认参数绑定路径、sys.modules 派生视图）时：先在一个全新进程里按真实启动顺序走到被测闸前，逐检查点断言嫌疑模块是否已加载；未加载则生产无缺陷，再用『显式预加载该模块』精确复现全部失败 nodeid 以定性为测试进程污染；修复只限 scope 内模拟启动 fixture 的冷启动还原（仅对真实已加载模块 delitem，保留显式注入的冻结事实桩），绝不改生产启动顺序或闸本身。
aliases: 测试进程污染还是生产缺陷, 模拟启动用例集中失败归因, 新进程探针定分锅, import 残留污染启动闸, 预加载复现红再修 fixture
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:5183:40eec04a3373eb4259fa
evidence_refs: learning:learn:87061737a4c2
created_at: 2026-12-06T20:03:10.366906+08:00
updated_at: 2026-12-06T20:03:10.366906+08:00
---
## Trigger
多个模拟真实服务/进程启动的测试用例集中失败，失败签名指向 import 时冻结的模块级状态（默认参数、路径绑定、sys.modules 派生视图），而测试本身在进程内 mock 进程边界；需裁决缺陷属于真实冷启动还是测试进程残留。

## Discriminator
失败回执自证状态来源：错误标签点名『materialized 派生视图 + 源码行 import 时冻结的默认参数』；同仓库已有 fixture 用 delitem(sys.modules, key) 表达『已加载即污染、冷启动需剥离』的既有契约。这两点在动手前即可把假设空间缩成两支——真实冷启动加载 vs 仅测试进程残留——由一次新进程探针机械裁决。

## Short path
- 先钉导入根：一次探针确认解释器解析到候选树 src，不等则显式钉根，避免在发布快照上做裁决
- 全新进程按真实启动顺序走到闸前，逐检查点打印嫌疑模块 in sys.modules 与 materialized 视图；未知量：真实冷启动是否加载该模块
- 分支裁决：未加载 → 生产无缺陷；再用显式预加载该模块重跑失败用例集，若 nodeid 与签名精确复现 → 定性为测试进程污染
- 只改 scope 内『模拟新进程启动』的 fixture：对真实已加载模块做 delitem 还原冷启动，显式注入的冻结事实桩（SimpleNamespace 等）一律保留
- 同一预加载条件下 RED→GREEN 对比；真实已物化错根拒启正反例必须仍通过；生产代码零改动
- scope 外红项按正规流程先扩 scope 再同修；不为冻结仍含已知红的候选而提交

## Stop conditions
- 新进程在闸前已加载嫌疑模块 → 假设反转为真实启动顺序缺陷，停止修测试，转修生产顺序
- 显式预加载无法复现失败面 → 污染假设证伪，回到常规调试
- 归因成立、scope 内全绿、真实负例完整 → 停止；scope 外红项走扩 scope 流程，不提交含已知红的候选

## Verification
- RED 与 GREEN 在同一『显式预加载嫌疑模块』条件下运行，失败/通过 nodeid 集合逐条可精确比对
- 真实已物化错根拒启的正反例在修复后仍全部通过，证明冷启动 fixture 未削弱真实覆盖
- git diff 仅 fixture 增量，生产代码零改动
- 新进程探针输出每个检查点的模块加载状态与派生视图，作为归因证据留痕

## Counterexamples
- 新进程探针显示真实启动路径在闸前已加载该模块——这是生产启动顺序缺陷，必须修生产，禁止用本方法把缺陷洗成测试问题
- 失败签名与 import 冻结态无关（纯逻辑错误、环境缺失、普通断言失败）——探针无信息量，直接常规调试
- 测试通过真实子进程启动，进程边界真实存在——进程内模块残留机制不可能成立，另行归因
- 模块虽已加载但被测闸不读其派生视图——污染无法影响裁决，本方法不适用
