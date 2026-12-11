---
method_id: exactly-once-launch-precheck-via-owner-declared-status-authority-4e5d5f69e43c
name: exactly-once-launch-precheck-via-owner-declared-status-authority
description: 对“先查同目标是否已有在途运行或有效终态，若无才启动一次”的受管长任务（ci gate/R9/审查 job），状态裁决的权威是生命周期拥有者自己声明的状态面：官方只读状态入口（以精确候选 SHA 查询、返回结构化 status/authority）、回执存储存在性、资源锁文件的 lsof 持有者、活进程表。审计日志/事件流/源码里对候选哈希或关键词的命中只是 provenance 噪声——任何记录过该候选的文件都会命中，提及≠状态。拥有者约定通常一次定点读即可取得：官方入口脚本与设计文档常已列在任务文本或 lane paths 中。全部核空才经受管入口原样启动一次，取一份快照即释放；任一命中活持有者或入口拒绝即停，如实回执。
aliases: 启动前先查是不是已经跑过一次, 重复启动预检, 审计日志搜到哈希不代表还在跑, 锁文件没人持有才能启动, 官方入口查有没有旧结果
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:609:c9f4f1a5d6fa7b34dfc1
evidence_refs: learning:learn:b258e9e2a9bb
created_at: 2026-11-30T20:00:32.106378+08:00
updated_at: 2026-11-30T20:00:32.106378+08:00
---
## Trigger
受管长任务/门禁（gate、R9、审查 job）任务书要求“先查同候选是否已有在途或有效终态，若无仅启动一次”，且拥有者脚本/设计文档可定点读到（任务文本或 lane paths 已点名其路径）。

## Discriminator
当时已可见：官方入口脚本与含状态约定的设计文档就在 lane paths / 任务文本中（如 ci_gate 脚本、r9_commit 脚本、review-batch-resume 设计文档），即存在声明的状态权威（只读状态子命令 + git 目录下 receipt 存储 + 资源锁）；而 data/audit 中按候选哈希 grep 命中的多个文件（exception_log、action_trace、change_log、inflight 等）全部是 provenance 记录，不构成生命周期状态。

## Short path
- 一次定点读拥有者脚本/设计文档（任务文本或 lane paths 已点名），取得状态约定：只读状态子命令、receipt 存储路径、资源锁命名。
- 以精确候选 SHA 调用官方只读状态入口并检查 receipt 存储存在性（可合并为一条沙箱命令）。
- 对资源锁文件查 lsof 持有者 + 进程表查 gate 进程，确认“文件存在但无在途持有者”。
- 三项均空 → 经受管入口以逐字命令启动一次；取得真实 job_id 与单份 job_output 快照后立即释放主 Run，不轮询。
- 任一项命中（有效终态/活持有者/入口拒绝）→ 不启动，把结构化判定或拒绝 reason 原样回执。

## Stop conditions
- 状态入口返回 found/有效终态，或 receipt 存储已有该候选记录 → 不启动，回执现状。
- 锁文件有 lsof 持有者或进程表见 gate 进程 → 不启动。
- 受管入口拒绝 → 原样回报拒绝 reason，不绕过、不改参数重试。
- 已取得一份启动快照（job_id+首段输出）→ 立即释放，不做后续轮询。

## Verification
- 状态裁决来自结构化返回（status/authority/live_authorization 类字段），而非关键词命中的文件数。
- “无在途”由三方独立证据合成：状态入口 not_found + 锁无持有者 + 进程表无 gate 进程。
- 启动回执含真实 job_id、cwd 与逐字一致的命令；单次快照确认 shared phase 取得（与其他 lane 并行的设计路径生效）。

## Counterexamples
- 拥有者未声明任何状态入口/回执约定（脚本无 status 子命令、无 receipt 存储）：判别器不成立，此时锁+进程+审计历史才是可用证据，或向用户/协调者求证。
- 状态权威是远程/集中式协调者或共享账本，本地 receipt 只是 clone 级副本：本地 not_found ≠ 全局不存在，必须查远端权威。
- 问题是“上次为什么失败/历史轨迹”而非“现在是否在跑/有无终态”：审计日志与事件流恰是正确来源，状态入口只回答当前态。
- 临时一次性后台命令（无 gate/无生命周期管理）：只查进程/端口即可，不存在回执面，不必套用。
