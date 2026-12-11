---
method_id: form-guard-rejection-restructure-or-externalize-script-b1a00eb8ce1b
name: form-guard-rejection-restructure-or-externalize-script
description: 受管静态守卫按命令『形态』保守拒绝（回执明示触发构造：命令替换$()、反引号、进程替换<()/>()，且声明只表示形态无法判定、不代表含真实commit/push）时，回执本身就是修复差分：下一次命令必须不含任何具名构造。两条正规改法——①把替换先单独求值为字面值/临时文件再代入（如先sort落盘、再纯comm）；②多步只读逻辑一次性外化为工作区.tmp脚本，用无替换的最简命令执行。本集先同形态重试再被拒、继而超时，直到外化脚本才通过。硬边界：若命令确含写main意图，禁止用形态改写洗白，必须走lane登记+分支提交。
aliases: 命令替换触发哨兵被拒怎么办, main直写守卫误拦只读命令, 重发还被拒去掉进程替换, 复杂对账写成脚本一次跑, 保守哨兵只看形态不看内容
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3768:4ec88dd04c72c9ec6377
evidence_refs: learning:learn:72afa9356c10
created_at: 2026-12-06T08:48:49.722405+08:00
updated_at: 2026-12-06T08:48:49.722405+08:00
---
## Trigger
受管写入守卫拒绝命令且回执是『形态类』保守哨兵：明示触发构造（命令替换/反引号/进程替换）并声明不代表真实commit/push，需要重发同一只读逻辑时。

## Discriminator
首次拒绝回执已逐字给出触发构造清单与触发片段，并明示哨兵仅针对命令形态而非内容——修复空间由此缩到『消除具名构造』二选一：预求值代入或外化为脚本；任何仍含具名构造的重发注定再次被拒。

## Short path
- 读拒绝回执，提取具名触发构造清单与触发片段；未知量：同一只读逻辑如何以不含这些构造的形态执行
- 单一替换片段：把$()/反引号/<()先单独求值落盘为字面值或临时文件，再发纯命令（如sort落盘后跑纯comm）
- 多步只读对账：整体写入工作区.tmp脚本一次，用最简形态执行（python3 script.py），一次覆盖全部比较逻辑
- 重发前机械自查命令串不含任何具名构造；执行并确认哨兵未再触发
- 若自查发现命令确含commit/push或写main动作：放弃形态改写，改走lane_open登记后在分支提交

## Stop conditions
- 哨兵未再触发且只读结果已完整取得
- 确认命令真实意图是写main——停止形态调整，转正规lane/分支流程
- 回执未具名触发构造或属非形态类失败（超时/瞬态/内容违规）——停止猜测形态，改读守卫契约或按对应方法处理

## Verification
- 重发前对命令文本做机械检查：不含回执具名的$()、反引号、<()、>()构造
- 执行后确认无lane_main_write_conflict且退出码/输出符合只读预期
- 外化脚本只落在允许写的工作区.tmp/，未触碰main、他人lane或受管审计目录

## Counterexamples
- 拒绝是内容级真实违规（命令确要commit/push main或未登记lane）：去形态等于绕过治理，必须lane_open后在分支提交
- 回执是accepted:false且reason为命名缺失字段的自描述错误码：那是字段差分，按『字段=取值』补齐即可，不是命令形态问题
- 失败是超时或瞬态错误且回执无具名触发构造：与形态无关，不应改写命令形态，而应换成有界定点查询
