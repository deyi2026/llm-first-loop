---
method_id: session-isolated-job-terminal-state-via-notify-to-interop-receipt-8581221dacbc
name: session-isolated-job-terminal-state-via-notify-to-interop-receipt
description: 跨 session/run 交付的后台任务，当活查询工具返回『任务不存在或无权访问』时，第一未知量不是『记录在哪个文件』，而是『终态通知被持久化在哪』。用精确 job id 对工作区事件日志做一次查询，命中 job-registry 发出的 notify 条目即得到 provenance edge——interop 消息 id/ref；沿边进入互通目录的 done 回执目录即可直读 status/exit。全程不重跑 job、不重复试活查询、不宽扫检索库/数据目录/event_logs。回执若不内嵌 commit/workdir 等身份字段，最终报告须如实说明绑定依据（任务指定+registry 身份），不虚构绑定。
aliases: 后台任务查询说不存在或无权访问, 给上个 run 的 job 找退出码, R9 回执核验, job 完成通知兜底查, interop done 目录
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:0420304a-f3e2-48c2-a5b4-e89d5a45c019:79:38c0c92a06195794ae2e
evidence_refs: learning:learn:a1984cb5a6d6
created_at: 2026-11-29T15:35:35.805972+08:00
updated_at: 2026-11-29T15:35:35.805972+08:00
---
## Trigger
异步后台任务的实时查询工具（job_output 类）返回『任务不存在或无权访问』，而任务书要求该 job（属先前 run/session）的终态 exit code，且明确禁止重跑。

## Discriminator
摩擦起点前已有两个可缩空间的事实：(1) 任务上下文已逐字给出精确 job id；(2) 活句柄的否定回执表明 job 注册表按会话隔离，exit code 不可能来自活查询，只存在于已持久化的完成通知工件中。因此最窄首跳是拿精确 job id 查事件日志；命中条目里 from=job-registry 及其 interop 消息 id/ref 是指向持久回执文件的 provenance edge。

## Short path
- 用精确 job id 对活句柄查询一次；收到否定回执即把未知量设为『终态通知持久化在哪个工件』，不原样重试
- 拿同一精确 job id 查工作区事件日志（event_stream）一次，找 from=job-registry 的 notify 条目，记下其 interop 消息 id/ref
- 按该 id/ref 定位互通交换目录下 done 回执文件（如 data/interop/lfl_to_dsh/done/<id>.json），定位用有界 ls/grep（加 timeout，避免长 grep 挂死）
- read_file 回执取 status/exit，并核对 ref/id 与 job id 逐字一致
- 回执缺 commit/workdir 身份字段时，在报告中如实声明绑定依据，不虚构绑定；随后按授权继续门禁后的受管动作

## Stop conditions
- 已从 ref/id 与 job id 精确一致的 done 回执读出 exit code → 停止取证，不继续全目录扫
- 事件日志查不到该 job id 的 notify 条目 → 判定终态不可核验并如实上报，不转全盘搜索、不重跑

## Verification
- 事件日志 notify 条目的 ref/id 与 job id 逐字一致，且 from=job-registry
- 回执文件名/路径可锚定到该 interop 消息 id 或 job id
- 过程未重跑该 job、未对活句柄重复发出已被否定的同一查询
- 回执→具体 tree/commit 的绑定依据已如实陈述（尤其回执不含身份字段时）

## Counterexamples
- job 属当前会话且 job_output 仍可见 → 用活句柄+有界等待轮询即可，不必去挖历史回执
- 任务已给出 job 的输出文件路径或回执本身内嵌 commit/workdir → 直读该权威来源，跳过事件日志一跳
- 事件日志有 notify 但 interop done 目录无匹配文件（被清理/迁移）→ 报告证据链断裂，不得以『存在通知』替代 exit=0 的实证
