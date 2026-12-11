---
method_id: resolve-handoff-ref-claim-basis-before-ancestry-verdict-b661c4ce64c8
name: resolve-handoff-ref-claim-basis-before-ancestry-verdict
description: 交接/合同断言某 ref 基准值（如『已快进最新 main X』）而交付白名单只含核候选→lane CAS→预检→送审、不含任何 ref 变更时，断言的待证命题是『权威上游 ref 是否=X』而非『本地 main 是否=X』。用一条只读 rev-parse 同时取上游与本地 ref（需方向结论时补一次 merge-base）；本地 main 落后是合并进上游后的常态，写成口径差异披露，不顺手快进未被授权的本地 ref；祖先判定的 exit-1 只表示『不是该 ref 的祖先』，不构成断言证伪。基准核实后才在已证值上做 CAS，并直接解析账本读回核对。
aliases: 本地main和交接说的最新main对不上, 祖先检查退出码1别当结论, lane基准改指远端提交怎么核, 本地落后远端该不该顺手快进, ref基准不明先探origin
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:697:4417c24b712eba6a24b6
evidence_refs: learning:learn:1fcd004d6729
created_at: 2026-11-30T20:07:37.590511+08:00
updated_at: 2026-11-30T20:07:37.590511+08:00
---
## Trigger
任务文本断言某 ref 基准状态（『已快进最新 main <sha>』、『base 应为 X』），且动作清单（核候选、lane CAS、预检、送审）未授权任何 ref 变更；执行中本地观察到的 main 与断言值不一致。

## Discriminator
进入争议命令前已可见三件事：断言文本自称『已快进的最新 main』（语义上指上游合并面）；工作树 HEAD 回执显示候选本就基于该提交；动作白名单不含移动本地 main。三者把未知量从『X 在不在 main、要不要动本地 ref』收窄为单一命题『origin/main 是否=X』——一条只读探针即可回答，本地差异只是披露项。

## Short path
- 只读复算冻结候选身份（HEAD/write-tree/patch sha/暂存面），与交接值逐项对账，不变。
- 对 ref 断言只发一条只读命令：rev-parse 同时取权威上游 ref 与本地 ref；需要写『快进方向』结论时补一次 merge-base，一次回执拿齐基准与关系。
- 上游 ref=断言值 → 基准解决；本地 main 滞后只写进报告的『口径差异』段，不改 ref（白名单未授权）。
- 在已核实的值上执行 lane CAS；随后直接解析账本读回 version/base/逐路径核对。
- 继续预检实跑（跑后复核树与 patch 未漂移）→送审；按 waiting_protocol 有界等待，pending 时挂终态事件续跑并先返回回执。

## Stop conditions
- 上游 ref 探针命中断言值：基准已解，立即进入 CAS，不再枚举提交历史。
- 上游 ref 与断言值也不符：断言未获证，停下回报（fetch/上报），禁止在未证值上做 CAS。
- 任一后续步骤需要白名单外变更（快进本地 main、push、部署）：只披露缺口，不动手。

## Verification
- CAS 后不信任工具自述，直接解析 lanes.jsonl 读回 version/base_main_sha/paths_count 及逐路径清单。
- 报告中任何『快进方向/祖先关系』结论必须有 merge-base 回执支撑，不得由单独一条命令的 exit 码推断正反。
- 预检等可能写树的实跑之后，复核 write-tree/patch sha 与暂存面计数未漂移，才允许启动送审。

## Counterexamples
- 合同明文授权快进本地 main：基准解决后应执行该授权变更，『不动 ref』分支不适用。
- 权威上游 ref 与断言值也不一致（fetch 过期或 SHA 报错）：这不是披露口径差异而是断言证伪，应先 fetch/上报，不得继续在断言值上 CAS。
- 无上游或本地 ref 即权威（纯本地分支、无 remote 流程）：origin 探针无意义，本地 ref 就是基准，直接比对即可。
