---
method_id: verify-named-job-claim-via-its-own-log-filter-not-evidence-store-874c950cbdf7
name: verify-named-job-claim-via-its-own-log-filter-not-evidence-store
description: 任务书或上游回执断言某已完成异步 job 的结果内容（测试计数、门禁关键行、跑在哪个候选树上），且精确 job id 已给、状态回执显示其输出可取（OUTPUT_LINES/输出预览）时：权威验证面是该 job 自己的完整日志——同一接口取回后按未知量定点过滤：树绑定行（ratchet HEAD、delivery_base base/head）＋被断言计数串，一次同时证明『跑在当前候选上』与『数字属实』（退出码证明不了树绑定）。不要转去 evidence 库换措辞找二手副本：该库镜像的是本会话工具回执，外部 job 的 stdout 结构上不在其中，miss 可预测。
aliases: 后台任务的测试数字怎么核实, 门禁日志验证跑在哪个提交, evidence库搜不到job输出怎么办, 异步job的结果算不算第一手证据, CI通过数字去哪核验
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:0420304a-f3e2-48c2-a5b4-e89d5a45c019:275:cf8c343776662b5b64df
evidence_refs: learning:learn:cabb95878626
created_at: 2026-11-29T16:27:26.432086+08:00
updated_at: 2026-11-29T16:27:26.432086+08:00
---
## Trigger
需要裁决某命名异步 job（任务书逐字给出精确 id）是否真的产生了被断言的结果内容（具体计数、关键输出行、所在提交），且其状态查询回执已显示终态与输出可取（OUTPUT_LINES=N、stdout 预览可见）。

## Discriminator
状态回执同时给出 OUTPUT_LINES ⇒ 完整日志挂在同一命名资源上，断言内容的权威验证面就是该 job 自身日志，一次定点过滤即可同时验证树绑定与数字；而本会话 evidence 库只镜像本 run 的工具回执，结构上不含外部 job 的 stdout，去库里找副本的 miss 可预测。本集在已拿到 OUTPUT_LINES=1265 后仍做了两次库内搜索（一次命中无关回执、一次明确 miss），最终答案引用的证据链只用了 job 日志过滤结果。

## Short path
- 用任务书逐字给出的 job_id 打该资源类的专用只读接口，确认 state/exit_code/durable 及输出可取（OUTPUT_LINES）
- 在同一接口取回完整输出，按当前未知量做定点正则过滤：树绑定行（ratchet HEAD=、delivery_base base/head）＋被断言的计数串与结尾行
- 逐条比对：HEAD 行=当前候选、base=权威 main、计数与断言一致 ⇒ 『跑在当前候选上』与『数字属实』同时证毕
- 证毕即转入受管动作；仅当关键行缺失、指向旧候选或计数不符时才扩大排查（同会话旧 job、跨 job 混淆）

## Stop conditions
- 过滤命中树绑定行且与当前候选 HEAD/远端 main 一致、计数逐字一致 ⇒ 内容验证完成，停止发现
- job 非终态或接口不回传输出 ⇒ fail-closed 停止，不用二手副本或推断代替

## Verification
- 树绑定行取自 job 日志原文而非任务书转述；记录过滤命中数/总行数（如 33/1265）便于复核
- 被断言的每个计数串都能在过滤命中中逐字找到；缺失任何一个即视为未证毕

## Counterexamples
- 接口不回传 stdout（输出已被跨进程回收）⇒ 只能凭退出码+fail-fast 语义判定，无从过滤日志，本方法不适用
- 断言只问『是否发生/是否终态』⇒ 专用接口状态查询即止，不需要也不应该过滤日志内容
- 本地证据库被明确设计为跨会话 job 档案索引且命中同 id 的完整记录 ⇒ 可直接用库内副本（仍以接口现值为准），此时库内搜索不是弯路
