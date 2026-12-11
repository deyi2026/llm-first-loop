---
method_id: verify-import-root-resolves-to-candidate-tree-before-borrowed-venv-tests-113c8b27aaf4
name: verify-import-root-resolves-to-candidate-tree-before-borrowed-venv-tests
description: 用从另一份 checkout 借来的解释器（候选工作树缺自己的 venv）跑测试时，cwd 只决定测试文件收集，不决定生产代码导入根：venv 往往随其主仓的可编辑安装或 .releases 固定快照解析模块。动手跑测试前先做一次导入探针（打印目标模块 __file__），确认解析根前缀等于候选树根；不等就显式钉根（如 PYTHONPATH=src）再跑，否则会静默验证错误版本的代码（本集首次误跑即 60s 超时）。采信的退出码必须来自真实测试进程，而非脚本里自拼的 EXIT 回显。
aliases: 借来的Python跑错了代码版本, 测试一直测的是旧快照, 缓存工作副本里环境跑不起来, 模块来源指向别的仓库, 跑测试前先确认导入的是这份代码
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4622:4aa00907da4b3853024b
evidence_refs: learning:learn:4093701ee1d8
created_at: 2026-12-06T15:48:06.098940+08:00
updated_at: 2026-12-06T15:48:06.098940+08:00
---
## Trigger
候选/冻结工作树内 `.venv/bin/python` 报 No such file or directory，随后改用位于另一份 checkout（主仓）的解释器来执行该工作树的 pytest 或测试入口

## Discriminator
解释器路径本身归属另一份 checkout（其 site-packages/可编辑安装指向该仓自己的 src 或固定 sha 的 .releases 快照），而候选树是不同 HEAD 的独立目录：两者不是同一棵树，借用解释器的导入解析根大概率落在归属仓内。这个错树风险在当时即可从『解释器归属仓 ≠ 候选树』推出，不必等跑完或超时才发现

## Short path
- 未知量1 候选差异面：一次 git rev-parse + diff 计数取齐 main/HEAD/staged 事实
- 未知量2 可用解释器：本地 .venv 缺失后，一次定位主仓权威 venv 路径
- 未知量3 导入根指向哪棵树：跑一次 `PY -c "import <目标包>; print(<目标包>.__file__)"` 探针
- 探针前缀 ≠ 候选树根 → 显式钉根（PYTHONPATH 指向候选树 src）后重跑同一探针确认
- 导入根确认落在候选树内，才执行 pytest；以 pytest 进程真实退出码为准
- 目标测试通过即停止环境类动作，进入结果分析

## Stop conditions
- 导入探针显示目标模块 __file__ 前缀等于候选工作树根，且目标测试已用真实退出码跑完
- 钉根后借用解释器仍无法解析到候选树 → 作废全部测试结论，作为环境阻塞上报，不沿用旧树/快照的通过结果

## Verification
- 同轮输出可引用导入根路径，其前缀等于候选工作树根而非主仓 src、.releases 或其它 checkout
- pytest 收集数与候选树预期一致；退出码取自 pytest 进程本身（本集出现解释器缺失却回显 EXIT=0 的假成功，勿信脚本自拼回显）
- 导入根一旦出现旧 sha 快照路径即判错树，该轮结果作废并重跑

## Counterexamples
- 候选树自带可用的 `.venv`（解释器在树内）→ 直接用它，导入解析天然指向自身，无需探针
- 被测对象不经过包导入解析（shell 脚本、按绝对路径调用的 CLI/子进程）→ __file__ 探针无意义
- 运行器已显式绑定导入根到候选树且绑定可从命令行直接看出（harness 预设 PYTHONPATH、-I -S、独立构建环境）→ 绑定在先，直接跑
- 解释器与被测树同属一份 checkout（只是环境变量/依赖层面问题）→ 属『先定位权威运行环境』的既有场景，不套本卡
