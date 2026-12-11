---
method_id: pipe-tail-success-marker-is-decorative-verify-artifact-and-stdout-298cb5a42865
name: pipe-tail-success-marker-is-decorative-verify-artifact-and-stdout
description: 当真实构建/发布命令经 tail/head 管道后再接 '&& echo 成功标记'，整链退出码只等于过滤器/echo 的退出码，标记无条件打印，工具回执的 exit=0 同样不含构建器成败信息。判定成败时不得引用标记或退出码：先扫描未被截断的 stdout 构建器行（rejected/Errno 等），再以输出目录中本轮工件的存在及其 provenance（source_commit、工件 SHA）与请求参数一致为准；失败行点名的缺失路径/字段即修复目标，机械改参重跑。
aliases: 回执显示成功但构建其实被拒, tail 管道掩盖真实退出码, echo 的 OK 标记不能当证据, 构建成功要看产物和 provenance, exit 0 却 rejected 怎么判, 后台任务报成功但产物缺失
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8592:a37598d8623306b932fe
evidence_refs: learning:learn:c6eb55f0c5b4
created_at: 2026-11-29T08:00:42.038192+08:00
updated_at: 2026-11-29T08:00:42.038192+08:00
---
## Trigger
组装或回读形如 '真实构建命令 … 2>&1 | tail -N && echo <成功标记>' 的 shell/后台任务，或回执仅提供 exit=0 加尾部成功标记，需要判断该构建/发布是否真成功时。

## Discriminator
命令结构本身在执行前已决定：管道使整链 exit=末段（tail/head、echo）的 exit，成功标记无条件打印——对构建器真实成败信息量为零；唯一可用证据是 stdout 中构建器自述失败/成功行，以及产出工件及其 provenance。

## Short path
- 组装命令时即把'真命令→管道 tail/head→&& echo 标记'结构识别为：标记与退出码对真实成败无信息量，仅作流程提示
- 让 tail 取输出尾部，确保 rejected/error 等构建器自述行不被截掉并进入可读输出
- 回执后先逐行扫描 stdout 是否含 rejected/Errno/error 行，再做成功判断
- 失败行点名的缺失路径/字段即修复目标：机械改参重跑（如把依赖显式指向主检出的实际路径）
- 成功判定以工件落地为准：ls 输出目录确认本轮工件存在，读 provenance 核对 source_commit 与工件 SHA 与本次请求一致后停止

## Stop conditions
- stdout 出现明确 rejected/error 行（无论 exit=0、成功标记是否已打印）→ 判定失败，转入修复，不得报告成功
- 工件已存在且 provenance 的 source_commit/SHA 与本次请求参数一致 → 判定成功，停止构建循环

## Verification
- 确认成功标记所在的 stdout 中无 rejected/error 行，且标记来自链尾 echo 结构而非构建器自身成功分支输出
- ls 输出目录核实工件为本轮产物（非同路径旧残留）
- grep provenance 核对 source_commit 与工件 sha256 与请求 ref 一致

## Counterexamples
- 无管道直连执行：exit=0 本身即有效成功证据，无需怀疑
- 命令用 '| head' 截断且构建器把失败行写在输出尾部 → 失败行被截掉，此时不能靠扫 stdout，应保留全量日志或直接验工件
- 输出目录存在同名旧工件 → 仅'存在'不充分，必须先核对 provenance/时间戳再判成败
- 成功标记是构建器自身在真正成功分支打印的（非链尾 '&& echo'）→ 该标记含真实信息，可信
