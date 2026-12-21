---
method_id: logless-ci-job-failure-read-check-run-annotations-11fbe74407c4
name: logless-ci-job-failure-read-check-run-annotations
description: CI 作业整体已失败却拿不到任何执行证据——失败步骤 conclusion=null（仍 in_progress）、job 日志返回 log not found、if: always() 的日志/artifact 步骤无产物——这不是测试失败，而是 runner 在步骤运行中被平台终止；其权威原因是该 job 的 check-run annotations（如 hosted runner lost communication），平台不把这类原因写进 job log。命中签名后直接读注解，再用『该 job 无 timeout-minutes 配置』排除超时替代解释，把回执 reason 为 need_not_success:* 的依赖 job 归为级联；处置是 rerun --failed 而非改代码。与『日志可取时先读日志』互补，本卡只管日志不可取的分支。
aliases: 门禁红了但日志拿不到怎么查, GitHub Actions job 无日志定位失败原因, 步骤卡在 in_progress 任务却已结束, 托管 runner 失联 基础设施事件, job 被平台终止而非测试失败
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1708:c6e29a768b1f237fac88
evidence_refs: learning:learn:bd2c965bc6b5
created_at: 2026-12-18T20:17:21.741482+08:00
updated_at: 2026-12-18T20:17:21.741482+08:00
---
## Trigger
一个 CI/门禁 job 状态 completed 且 conclusion=failure，但其失败步骤 conclusion=null（status 停在 in_progress、completed_at=null），--log-failed 返回 log not found，且 if: always() 的上传步骤没有产物——即『红了的 job 没有任何可回放的执行证据』。

## Discriminator
正常测试/检查失败必然留下非空的步骤 conclusion 和可回放日志；『job 已完成而失败步骤 conclusion=null＋日志与 always() 产物同时缺失』在机械上只能由 runner 进程在步骤运行中被终止（失联/资源饥饿/被杀）产生。超时是不同签名（步骤会标记 failure、配置了 timeout-minutes）。此类平台侧终止原因 GitHub 记录在 check-run annotations 而非 job log——注解是该失败类的权威事实源，应在形成假设后直接读取，而不是先逐个枚举 steps 计时、artifacts、run status 等旁证查询。

## Short path
- 对失败 job 做一次廉价试取：jobs API 读 steps ＋ 一次 --log-failed。失败步骤 conclusion=null 且日志缺失即命中签名；签名成立后不要再逐个枚举旁证查询。
- 直接查该 job id 的 check-run annotations API，取平台写下的终止原因原文（如 hosted runner lost communication with the server）。
- 做一次 workflow 配置核对：该 job 是否配置 timeout-minutes。未配置→排除超时路径，注解即根因；已配置且时长吻合→改走超时处置。
- 对连带失败 job：读其回执 reason（如 need_not_success:*），归为级联失败，不单独诊断、不改代码。
- 处置＝rerun --failed 只重跑失败 job；若要评估复发风险，把注解列出的成因（如 CPU/内存饥饿）与近期资源配置改动关联为待证假设上报用户，不自行改发布内容。

## Stop conditions
- annotations 给出平台侧终止原因，且与签名（null 步骤）、缺失的 always() 产物、job 时长互相一致——根因已定，停止诊断进入处置
- 签名不成立：失败步骤有非空 conclusion 或日志可取——退回读日志路径，不套用本卡
- rerun 后同一签名复现——按注解成因排序嫌疑并升级给用户定夺，不无限重跑

## Verification
- 交叉核对三件事同向：job 结束时间晚于失败步骤 started_at 但该步骤无 completed_at；同 run 中其他 artifact 正常存在而 always() 日志产物缺失；该 job 无 timeout-minutes 配置
- 依赖 job 的失败 reason 形如 need_not_success:<check> 才可归类为级联失败

## Counterexamples
- 失败步骤 conclusion=failure 且日志可取：普通测试/静态检查失败，走先读日志的既有路径，annotations 与本签名无关
- job 撞上 timeout-minutes：签名不同（步骤标记失败、日志含超时消息、配置存在超时），处置是调预算或拆 job，不是 rerun
- run conclusion=cancelled：人为或审批流取消，不是基础设施事件
- 日志存在但被截断（complete:false）：仍属日志内证据，先按范围过滤读取，不得据此推断 runner 失联
