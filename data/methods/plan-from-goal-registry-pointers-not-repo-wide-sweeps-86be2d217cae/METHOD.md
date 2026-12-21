---
method_id: plan-from-goal-registry-pointers-not-repo-wide-sweeps-86be2d217cae
name: plan-from-goal-registry-pointers-not-repo-wide-sweeps
description: 需要产出『下一步安排/还剩什么』类状态+计划建议时，刚读到的权威状态记录（goal 记录、task frontier、checkpoint）若已逐字给出任务 ID、Owner 优先级与具名文档路径，这些指针就是发现面：按 ID 定向读任务与验收、按精确路径读 plan 文档、用一条定向命令核运行态（git/claim），即可组出计划。不要对全库做文件名/内容扫描——本集先扫出 60 条几乎全无关的文档命中，随后两次 search_files 各超时 60s，最后靠定向 ls 列目录才拿到事实。通用搜索类工具连续超时应立即换更窄的确定性列表命令，而非原样重试。
aliases: 下一步先做什么, 还剩哪些任务, 按 goal 记录排计划, 别全库搜文档, search_files 超时换 ls, frontier 读进度
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:2387:c0ccd7ae6c1a1a342ca7
evidence_refs: learning:learn:5bc03370e6a0
created_at: 2026-12-20T13:04:31.747213+08:00
updated_at: 2026-12-20T13:04:31.747213+08:00
---
## Trigger
『下一步安排/现状+建议』类请求，且最新权威状态回执（get_goal/frontier/checkpoint）已含任务 ID 清单、显式优先级，以及至少一个具名文档路径或已核验 checkpoint 事实。

## Discriminator
权威状态记录已逐字列出可寻址指针：具名 plan 文档精确路径、任务 ID、Owner 优先级、已核验 checkpoint（如『某缺口已入 main：PR #191 = commit 8c98…』）。此时剩余未知量全部可在任务/协调系统内按 ID 定向解决；全库文件扫描只会注入无关候选，因所需事实的存放位置已被这些指针覆盖。

## Short path
- 读一次 goal/frontier：摘出任务 ID、优先级、具名文档路径与近期 checkpoint 事实（解决『还剩什么/先做哪个』）
- 仅当需要计划原文时按精确路径直读具名 plan 文档；不扫全库文件名或内容
- 按优先级对 doing/ready 任务逐个定向读 acceptance，形成剩余项台账
- 运行态未知量（工作区 HEAD/脏文件、claim TTL/过期）各用一条定向命令核对，不做宽枚举
- 把计划逐项映射回具名 Task ID/已核验 checkpoint 后输出并停止

## Stop conditions
- 每项建议都能绑定到一个具名 Task ID、具名文档或已核验 checkpoint 事实
- 通用搜索类工具连续超时（如 2×60s）→ 立即换 ls/定向 shell 列目录，一次取子树清单，不再原样重试
- 具名指针读不到或不含所需事实时，才升级到目录级/搜索级 broad discovery

## Verification
- 计划中不存在无法回指到 frontier/具名文档/checkpoint 的条目
- 过程中未产生与目标无关的大候选清单（如几十条无关文档命中）
- 对同一权威记录的相同文本未重复读取超过一次（本集 get_goal 与 search_evidence 对同一 goal 文本多次重复）

## Counterexamples
- goal/记录只有散文描述、无 ID 无具名文档，目标事实只存在于仓库文件中 → broad discovery 是正路
- frontier/registry 回执缺失、明显截断或版本号不涨（可能过期）→ 需用另一面验证，不能只信指针
- 搜索面已被限定在具名目录内（如只在 docs/analysis/ 下取那一份 plan）→ 不属于本方法反对的扫库
- 用户问『某能力在哪实现』且 goal 文本无任何代码/文档锚点 → 需要先做发现再收敛
