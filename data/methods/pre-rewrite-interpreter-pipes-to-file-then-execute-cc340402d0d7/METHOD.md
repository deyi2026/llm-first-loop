---
method_id: pre-rewrite-interpreter-pipes-to-file-then-execute-cc340402d0d7
name: pre-rewrite-interpreter-pipes-to-file-then-execute
description: 在本受管沙箱环境里，shell 以管道/heredoc 直连解释器（python3/node 等）会被 E6 灾难级硬阻断。解析 lanes/goals 等 JSONL 账本或做文本聚合时：同一未知量若先前已用纯文本管道（grep/tail）成功解决，复查沿用同一模式即可；确需解释器逻辑时提交前预改写为环境自认的等价姿势——先重定向落盘脚本，再以 python3 -I 执行；载荷含受保护动作（git push/全量测试/进程派生）时拆出，单独走 review_admission。原生变更工具回执已含终态与新版本号时即停，不再对底层账本做解释器复算。
aliases: python3 -c 一行流被沙箱拦, 守卫硬阻断后的合规重试, jsonl账本末条解析写法, 把脚本写成文件再执行的解释器调用, 受保护动作单独送审批
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:63ac6c28-533d-4f7a-98f3-0b4e311f6fee:5:5a013b894e0511958225
evidence_refs: learning:learn:cb1d8b297995
created_at: 2026-11-29T19:29:11.372838+08:00
updated_at: 2026-11-29T19:29:11.372838+08:00
---
## Trigger
需要在受管沙箱 shell 中解析 JSONL/JSON 账本或做过滤/聚合/末条解析，本能写法是 `… | python3 -c '…'` 或 heredoc 直连解释器；或刚被 E6 硬阻断后在决定重试姿势

## Discriminator
命令形状本身可机械判别：解释器位于管道右侧或 heredoc 目标＝守卫明文的灾难级行为（FR-SAFE-01/RULE-AI-36，阻断回执自带等价姿势）；纯文本工具管道与落盘-执行两步不触发。且本 episode 已证明同一账本用 `grep <id> ledger.jsonl` 一跳即可取回 status/version/last_activity，复查根本无需解释器。

## Short path
- 先判目标事实能否用纯文本一跳取得：本会话早前 grep lane 记录已成功取回全部 CAS 字段，复查沿用同款只读模式
- 确需解释器逻辑时，提交前改写为两步：载荷重定向落盘为脚本文件，再以 python3 -I 执行该文件
- 载荷含 git push/全量测试/进程派生/敏感读等受保护动作时拆分：受保护部分单独走 review_admission 提权，其余留在脚本
- 已被 E6 拦截一次后不原样重发，直接按阻断回执打印的等价姿势改写重试一次

## Stop conditions
- 原生变更工具回执已含终态＋新版本号（如『已收敛 … version=N』）即停，不再解析底层账本复算
- 纯文本管道已给出目标事实，不追加任何解释器步骤
- 改写后第二步守卫仍拦且动作确属必要 → 停止改写循环，走 escalation_request 人工审批

## Verification
- 提交前扫描命令文本：不含 `| python3`、`| node`、heredoc 直连解释器等模式
- 落盘脚本文件先于解释器调用创建且位于可写路径
- 受保护动作未藏在脚本载荷内，已单独路由审批

## Counterexamples
- 纯只读文本管道（grep/tail/sort/wc 串联）不触发该规则，无需任何改写
- jq 等专用二进制单命令处理 JSON 不属于管道直连解释器
- 已持一次性提权令牌的场景按审批通道原样重发，不得以改写形态替代审批
- 目标环境无该沙箱守卫（普通 CI/本机）时直接管道即可，不必落盘改写
