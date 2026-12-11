---
method_id: worktree-green-needs-interpreter-provenance-and-unpiped-exitcode-64fb6f006b90
name: worktree-green-needs-interpreter-provenance-and-unpiped-exitcode
description: 在候选 worktree 或派生树中跑定向回归等验证命令拿到绿色后，先核两件事再采信：执行解释器是否钉到项目权威运行环境（worktree 常缺自带环境，会静默回退到别的解释器甚至空跑）；退出码是否未经管道直接落回执（管道只返回末端命令的码）。任一不成立即按不可采信处理：不写入证据链，改用权威解释器、无管道重跑取真值。绿色判据=直接 exit code 0 + 非零且与受影响面一致的通过计数，而不是回执表面成功。
aliases: 测试过了但不算证据, 重跑一遍拿真值, 静默回退的解释器, 空收集也算过？, 命令绿了先看是谁跑的
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:1074:736838a588684bebc1cf
evidence_refs: learning:learn:c0116d517c93
created_at: 2026-12-04T01:02:31.941354+08:00
updated_at: 2026-12-04T01:02:31.941354+08:00
---
## Trigger
在隔离 worktree/候选冻结树中运行将作为证据的验证命令（定向回归、守卫、门禁脚本），回执显示成功/绿色，准备据此推进或上报时。

## Discriminator
采信绿色之前当时已知两事实：该树是纯候选冻结树，状态回执只列 staged 文件、未见其自带运行环境；命令输出经管道时 shell 只取管道末端退出码。『解释器出处未验 + 退出码路径经管道』的组合足以在信任绿色之前判定该绿色不可作证。

## Short path
- 发验证命令前先解唯一先决未知量：这次由哪个解释器执行——树自带环境还是显式指到主区权威解释器。
- 命令保持无管道，让被测进程真实 exit code 直接落在回执；要截断输出就事后从回执文件取，不在命令尾部接 tail/grep。
- 绿色判据=直接 exit code 0 + 回执中非零通过计数且与受影响测试面一致。
- 首跑绿色但解释器未钉或退出码走了管道：不采信、不写入证据链，立即用权威解释器无管道重跑取真值，再继续后续动作。

## Stop conditions
- 已取得解释器来源明确、无管道、exit=0 且带真实非零通过计数的回执。

## Verification
- 解释器路径可解析回项目权威运行环境，而非派生树缺环境后的静默回退。
- 回执退出码来自被测命令本身而非管道末端命令。
- 通过计数非零且与受影响面吻合（排除空收集的 0 项『通过』）。

## Counterexamples
- 回执本身已写明权威解释器与直接退出码（如沙箱直接 exec 原始命令的原始回执）——绿色直接采信，不重跑。
- 验证命令真实失败——进入失败归因流程，而不是怀疑成功证据。
- 非证据性的一次性冒烟/探索调用——结果不进证据链，无需满足本标准。
