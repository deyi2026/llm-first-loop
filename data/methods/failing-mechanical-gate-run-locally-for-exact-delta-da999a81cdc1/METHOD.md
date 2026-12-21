---
method_id: failing-mechanical-gate-run-locally-for-exact-delta-da999a81cdc1
name: failing-mechanical-gate-run-locally-for-exact-delta
description: CI/门禁检查以机械标签失败（presence/coverage、格式、schema 等秒级快速失败）且该门禁是仓库内可直接执行的脚本时，第一步是在本地对失败状态复跑该门禁，拿它自述的精确错误清单（如 coverage: missing changed path X），再只按清单逐条机械修补目标工件（补条目时可复制同工件内已有合法条目作结构模板），复跑至 PASS 后才提交推送。不要分多段重叠阅读校验器源码去心算规则——可执行件会直接打印你想要的那张差分清单；也不要在拿到错误清单之前就先改工件、把验证拖到提交/CI 时才发生。
aliases: 门禁脚本先跑一遍再动手, 检查秒挂先本地复现报错, 照门禁报错清单逐条修, 覆盖检查挂了补提交清单, 别读校验器源码心算规则
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5afccd41-1e22-4c1c-94f1-f8d9a82f4927:177:0bbe5ced049fb0c0b57a
evidence_refs: learning:learn:631d1bb927a9
created_at: 2026-12-21T20:28:47.901382+08:00
updated_at: 2026-12-21T20:28:47.901382+08:00
---
## Trigger
某 PR/提交的检查项失败，检查名或日志已标明失败类别是机械性的（presence/coverage、lint、schema、格式等，且秒级快速失败），同时该门禁以仓库内已知路径的可执行脚本形式存在。

## Discriminator
动手前已存在的两条事实：(1) 检查名自述『机械 presence/coverage』且失败仅耗时数秒，说明判定是确定性函数而非语义评审；(2) 校验脚本就在本仓库可独立运行，其输出本身就是 required-vs-actual 的精确差分。这两条把『约数百行校验规则该怎么满足』缩成『跑一次命令、读一张待修清单』，无需先理解校验器实现。

## Short path
- 从失败检查名定位门禁脚本路径；用 --help 或空参运行一次拿到调用方式（base/head 或 staged），不读校验逻辑正文。
- 对失败提交状态本地复跑门禁，读取其自述错误清单（如 coverage: missing changed path / manifest path not changed）。
- 逐条机械映射到待改工件；补缺失条目时复制同工件内已有合法条目作 schema 模板，只替换路径与语义字段。
- 再次本地复跑门禁直至 PASS（回执应含 manifest/changed_paths/components 等计数）。
- 提交并推送，确认原失败检查在 CI 翻绿后停止。

## Stop conditions
- 本地门禁复跑零错误并 PASS，错误清单已逐条消费完毕。
- 门禁报出的错误无法机械修补、需语义裁决时，停止机械循环并转交相应语义流程。

## Verification
- 同一门禁命令在本地以 PASS 退出，且回执给出可核对计数（manifest、changed_paths、components）。
- 推送后原失败的那一项 CI 检查状态翻绿，其余检查未被连带破坏。

## Counterexamples
- 门禁依赖 CI 独有环境、凭据或 runner 状态，本地无法忠实复跑——此时读 CI 日志或校验器源码才是正确的缩窄动作。
- 检查是语义/评审类（例如声明明确写『只做机械校验、never judge semantic quality』之外的那部分人工评审），本地复跑无法判定，不适用。
- 门禁输出不自描述（只有裸退出码、无错误明细），错误含义必须读实现才能解释——此时读源码是必要一步而非绕远。
- 复跑本身有破坏性或代价高昂（部署、长测试套件、会写生产状态），应先读日志与源码而不是直接执行。
