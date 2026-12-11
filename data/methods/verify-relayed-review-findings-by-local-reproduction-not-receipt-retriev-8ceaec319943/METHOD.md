---
method_id: verify-relayed-review-findings-by-local-reproduction-not-receipt-retriev-8ceaec319943
name: verify-relayed-review-findings-by-local-reproduction-not-receipt-retrieval
description: Owner 指令转述另一会话产出的审查结论（独审条目、类型/lint 错误计数与文件分布），而原始回执带跨会话句柄（subagent_*/job-*），直读在协作会话拓扑下失败。当发现对象是本地工作树内的代码、且指令已内联完整清单（逐字条目+精确计数）时，主验证路线不是追取原件，而是本地机械复现：对点名文件跑检查器并与转述逐条对账；对审查条目读点名函数确认缺口在源码可见。复现成功同时完成'发现为真'与'精确定位'；仅复现不匹配才需向 Owner/协作会话取原件。只修清单内条目，清单外既有诊断仅记录上报不扩范围。
aliases: 审查原文读不到，先本地跑类型检查对条数, 整改清单在另一个会话，怎么核实错误是真的, Owner 转述的条目，先本地跑检查器比对, 审查结论在协作会话，代码在我手里, 回执读不了，先复现错误再动手修
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:2670:3104b377fa51ce75972c
evidence_refs: learning:learn:7681db6eccfc
created_at: 2026-12-07T22:02:00.354348+08:00
updated_at: 2026-12-07T22:02:00.354348+08:00
---
## Trigger
指令转述另一会话的审查/R9 结论（含计数、逐字条目、目标文件名），但原始回执带跨会话句柄（subagent_*/job-*）；发现对象是本地 worktree 代码，且本地 head 与指令给出的锚点 revision 一致。

## Discriminator
当时已知两事实：(1) 指令文本已完整内联发现——三项逐字 P1 与 'v13_shadow_authorization 7, coordinator_ci 3' 精确计数，无需原件即可形成工作清单；(2) 指令自身声明独审/R9 及其回执属现有协作会话、后续轮次也从那里接续，即直读对象是跨会话句柄。二者共同把'如何取得权威发现清单'缩为'本地跑检查器/读源码对账转述'。

## Short path
- 先结算身份字段：git status/log 对照指令锚点 head，确认本地树正是被审 revision——否则复现不具对账资格。
- 把转述发现解析为编号清单（N 条审查项 + 按文件错误计数），作为唯一工作规格。
- 机械类发现（类型/lint）：对点名文件跑一次复现器，输出与转述的计数、文件分布逐条比对；吻合即同时完成验证与行级定位。
- 语义类发现（审查条目）：在点名文件 grep 点名函数，通读相关实现段，确认声称缺口在源码可观察（如 prior 绑定未核、幂等分支不核 owner、崩溃窗口顺序）。
- 范围内修复后用同一口径工具收敛（pyright 0 errors / 测试绿 / ruff 干净），受管提交并修正 lane 登记。
- 仅当复现不匹配（计数不符、定位对不上）才向 Owner/协作会话请求原件或完整清单；不得换措辞重试跨会话句柄。

## Stop conditions
- 本地复现器计数与转述精确吻合、每条发现均获 file:line 定位——发现阶段结束，进入修复。
- 范围内修复全部复验通过：目标文件 pyright 0 errors、全量测试绿、ruff 干净、树干净，提交 SHA 与 lane 版本演进已入回执。
- 转述清单外的既有诊断不动，仅记录并上报 Owner 裁决（不扩范围）。
- 跨会话回执读取一次带命名原因失败（如仅直接 parent 可读）后，不再换句柄/换措辞重试，直接切本地复现路线。

## Verification
- 复现输出与转述逐条对账：总计数、按文件分布、错误码/位置一致。
- 修复后同口径回执：pyright 0 errors（点名文件）、pytest/ruff 绿、git status 干净。
- 最终回执含提交 SHA、old/new head 对照、lane 版本演进，以及清单外未动诊断的明示列表。

## Counterexamples
- 发现对象不是本地静态代码（如审查线上部署行为、另一会话的运行时状态或日志），本地无复现器——必须取得原件或重放证据，不适用本方法。
- 转述被转写/截断，缺精确计数、文件名或逐字 reason code——复现无从对账，不能作为验证依据，先向 Owner 要完整清单。
- 本地 head 与被审锚点 revision 不一致——先对齐 revision 再复现，否则 mismatch 属 revision 问题而非发现问题，误判会推翻正确审查。
- 回执与当前会话同链且可直接读（直接父子 subagent），且转述缺细节——此时直读原件更便宜，不应强行本地复现。
