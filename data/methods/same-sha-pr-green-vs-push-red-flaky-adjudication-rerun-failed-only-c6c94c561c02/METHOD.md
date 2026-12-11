---
method_id: same-sha-pr-green-vs-push-red-flaky-adjudication-rerun-failed-only-c6c94c561c02
name: same-sha-pr-green-vs-push-red-flaky-adjudication-rerun-failed-only
description: 合并后 push/main CI 首跑红、但同一 merge SHA 在 PR run 上几分钟前刚通过同名门禁时，第一未知量不是'哪行代码坏了'，而是'flaky 还是真回归'。三重判别全中才走 flaky：①红跑与绿跑 commit SHA 相同且中间无新提交；②失败集中在测试断言且带竞态签名（时间戳比较差值毫秒级、状态机竞态断言）；③同一 workflow/job 名此前确为 success。判定后 rerun --failed 只重跑红 job，不改代码、不重跑全矩阵；轮询只按 jq 过滤该命名 gate，conclusion=null 视为 in_progress 继续等而非失败。绿后收口但必须登记 flaky followup——rerun 绿只证明本次 push 无责，不证明测试健全；同测试一次重跑再红即升级为真实缺陷调查，不再重跑。
aliases: CI红了但PR当时是绿的, flaky测试判定后只重跑失败job, merge后main挂了先看是不是时序抖动, 同提交一绿一红怎么判, rerun failed别全量重跑
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:5604:c3e4c596d663fcd00a93
evidence_refs: learning:learn:ea77221f20e3
created_at: 2026-11-26T22:37:27.993609+08:00
updated_at: 2026-11-26T22:37:27.993609+08:00
---
## Trigger
PR 合并后的 push/main CI（或任何 post-merge run）门禁失败，且会话内已有回执显示同一 merge commit 在 PR run 上刚通过同名门禁。

## Discriminator
同时满足才判 flaky：①失败 run 的 commit SHA == PR 绿跑的 SHA，两次运行间无新提交；②失败为测试断言且带竞态签名（毫秒级时间戳比较、状态机竞态断言）；③PR run 上同名 job 为 success（时长可作佐证）。任一不成立则不走 flaky 路径。

## Short path
- 只列 conclusion==failure 的 check-runs，拿到失败 job 明细与 URL，不枚举全矩阵
- 读失败 job 日志，仅提取 FAILED 测试名与断言行，识别竞态签名（如时间戳断言两侧差值仅毫秒、状态机竞态断言）
- 用已有 PR 回执核对：同 SHA、同名门禁此前 PASS，确立'同码一绿一红'事实
- 判定 flaky 后执行 rerun --failed 只重跑失败 job，不改代码、不发起全量重跑
- 轮询时只过滤该命名 gate；conclusion=null = in_progress，继续等待至终态
- 绿后落账：登记 flaky 测试清单为 followup，明确 rerun 通过≠测试健全

## Stop conditions
- rerun 后原失败 job 全部 success 且无新增失败 → 收口落账
- 同测试一次重跑仍红 → 停止重试，升级为真实缺陷调查
- 日志显示确定性失败（lint/type/同一断言稳定复现）或 SHA 不一致 → 不走 rerun，改走归因路径

## Verification
- 核对 rerun 命令针对的 run ID 与失败 job 集合一致（--failed 只重跑红 job）
- 在精确 SHA 上复查 check-runs，确认失败集合为空
- 逐字核对 PR 绿跑与 push 红跑的 workflow/job 名为同一道门禁

## Counterexamples
- 失败 SHA 无绿色先例（PR 自身门禁也红，或 PR 绿跑后 main 又进了新提交）→ 不是 flaky 判定场景，先做提交/diff 归因
- 失败为确定性错误（ruff/pyright/导入错误）→ rerun 无意义，直接修代码
- flaky 测试断言的是生产代码中真实存在的竞态行为 → rerun 绿仅证明本次 push 无责，竞态本身仍需修测试/代码，必须登记 followup，不得宣称质量收口
- 失败源于环境（依赖源、runner、配额超时）而非测试断言 → rerun 可能复现，改走环境归因
