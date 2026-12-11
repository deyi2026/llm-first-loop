---
method_id: replicate-gate-verdict-chain-for-same-criteria-diagnostics-ff6c65c105e9
name: replicate-gate-verdict-chain-for-same-criteria-diagnostics
description: 门禁阻断类修复任务要求『精确同口径』诊断时，判定口径的权威面是门禁判定链本体（gate 脚本 → analyzer 脚本），不是环境默认工具。先用一次定点 grep 暴露该链，读 analyzer 源码机械抄录解释器解析、argv、env 与 severity 计数规则；若环境默认解释器与项目 pin 即刻不符，先换用门禁自己的解释器解析，再跑任何重命令。之后用同款解释器+同 argv 定向到被点名文件集拿精确 file:line，在生产侧修类型而非消费侧 cast，复跑同一命令验证清零。把『怎么跑才算与门禁一致』从试错（错解释器、超时、猜错误位置）缩成一次源码抄录。
aliases: 本地类型检查和CI结果对不上, 跑静态检查前先看哪个脚本, 用错Python版本检查超时, 报错定位到具体行号再修, 别急着全量重跑静态检查
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1329:dec032a648fbd8725ae8
evidence_refs: learning:learn:fbbb1133b381
created_at: 2026-12-05T13:01:59.623072+08:00
updated_at: 2026-12-05T13:01:59.623072+08:00
---
## Trigger
指令要求修复某静态检查门禁的阻断，并在『精确同口径』下取得该工具的定向诊断、只修真实诊断项；手中尚无该 run 的完整日志或精确 file:line，或即将运行一个重分析命令但尚未核对其解释器/argv 是否与门禁一致。

## Discriminator
进入重活前两个当时已可见的事实：①一次门禁脚本 grep 已直接暴露判定链入口——gate 脚本的该工具段指向一个 analyzer 脚本，说明完整判定契约（解释器解析、argv、env、severity 过滤）就躺在 analyzer 源码里可机械抄录；②环境默认解释器与项目 pin 即刻不符（pyproject 声明 py3.13 而裸 `--version` 报系统 Python 3.9.6），说明 ambient 调用必然不同口径，重命令先跑必错或超时。

## Short path
- 解决未知量『门禁用什么口径判定』：一次 grep 门禁脚本的该工具段，拿到 analyzer 脚本路径与其解释器解析规则（如从根目录 venv 解析 PY）。
- 读 analyzer 的 argv/env/超时/severity 过滤段，机械抄录同款命令与环境变量，不凭记忆复刻。
- 解决未知量『真实诊断在哪』：用门禁同款解释器把同一 argv 定向到被点名文件集，先于任何全树或 ambient 重跑，得到精确 file:line 与唯一错误清单。
- 按 file:line 精确读码，在生产侧修类型（给已构造字面量的容器补结构化标注），不用 cast/type: ignore，保持运行时行为不变。
- 复跑步骤 3 的同一命令验证 errorCount=0，跑被点名文件的定向单元回归，冻结增量 SHA 出回执；全树口径计数留给正式 gate run。

## Stop conditions
- 同解释器+同 argv 的定向复跑 rc=0/errorCount=0，定向回归 exit 0，字节级 delta 只含预期 hunk——取证与修复即停止。
- 判定链断裂（analyzer 不存在或参数无法机械复刻）→ 停止复刻，转用用户已提供的完整日志取证。

## Verification
- 修后用与门禁完全同解释器、同 argv 的命令复跑被点名文件集，rc=0 且 errorCount=0。
- 被点名文件的单元测试定向回归 exit 0。
- 还原比对/SHA 矩阵确认 delta 仅限预期文件与 hunk，其余路径逐字节不变。

## Counterexamples
- 用户已给出可直接读取的门禁完整日志或 job 产物 → 直接读日志取证，不必复刻 invocation。
- 无『同口径』约束的临时本地检查 → 任一可用解释器直接跑即可，不做口径考古。
- ambient 解释器与项目 pin 一致且工具秒级完成 → 直接跑，无需先读门禁判定链。
- 任务要的是全树口径计数（如正式汇总轮）→ 定向文件集结果只能作修前定位与修后预检，不能替代全树 run。
