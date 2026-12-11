---
method_id: protocol-typed-records-read-via-native-tool-after-scope-miss-6cf34fc6bcce
name: protocol-typed-records-read-via-native-tool-after-scope-miss
description: 当目标工件被指令或任务状态明确命名为某正式协议类型的实例（如『help <id>』，且上下文已出现 resolve/回执等正式收发动词），而对精确 ID 的仓库 grep、记录库检索零命中、或直读路径被任务根授权拒绝时：不要再换措辞反复搜同一批库、也不要全盘 find。把唯一未知量定为『该类型由哪个原生工具把守和读取』，用一次有界查证（工具帮助清单或该子系统源码的一次定向检索）找到原生访问器及其存储布局，然后直接调用它列出并过滤目标 ID；大快照用 evidence 分页读至 complete，最后以正式动词确认接收。
aliases: 搜不到的正式记录先找它的原生工具, 协助请求正文去哪读, 收件箱里定位交接清单, 受管协调目录别硬翻文件, 快照太长怎么分页读完, id 查无命中是不是被工具把守
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:380:8d99909b6502849e8484
evidence_refs: learning:learn:66fd90be067a
created_at: 2026-12-06T23:13:58.330245+08:00
updated_at: 2026-12-06T23:13:58.330245+08:00
---
## Trigger
用户指令或 task_state 已把目标命名为协议类型实例（带精确 ID 和正式动词），但对 ID 的通用检索零命中，或直读收件箱/账本路径返回 task_file_root_not_authorized。

## Discriminator
当时已可见两点事实：(1) 该记录被上游声明为『已送达』（旧owner已回传），精确 ID 检索却零命中 ⇒ 记录位于沙盒不可见、由授权把守的受管目录，缺的是合法通道而非记录本身；(2) task_state 已记载该类型的正式流程（前次 help 已走 resolve 回执）⇒ 存在专用原生访问器，filesystem 本来就不是其合法读取通道。

## Short path
- 从指令/task_state 认定记录类型与精确 ID；当前未知量=正文内容及其合法读取通道
- 一次有界查证该类型的原生访问器：工具帮助清单或对子系统源码一次定向检索，拿到工具名与存储布局（如收件箱的 pending/done 目录约定）
- 调用原生工具列出/过滤目标 ID，取得快照回执；命中即停止一切通用发现动作
- 快照超限时不重发工具调用，用 evidence 分页（recovery handle + range/next_start）读到 complete=true
- 用正式动词（resolve 等）确认接收，如实记录终态后停止

## Stop conditions
- 原生工具回执已含目标 ID 的完整正文且分页读到 complete
- 正式确认动词已执行成功并留下回执
- 原生工具判明该 ID 不存在/已 declined/corrupted ⇒ 如实上报，不再换通道搜

## Verification
- 目标 ID 确实出现在原生工具回执中，正文分页读至 complete 而非截断处下结论
- 读取走的是该类型声明过的原生工具或其文档声明的路径，无 unauthorized 残留、无绕过授权的直读
- 后续动作由回执内字段（body/need/deadline）驱动，而不是由猜测的文件路径驱动

## Counterexamples
- 目标只是仓库内普通文件或报告，不在任何账本/收发协议中 ⇒ 精确 ID 的 grep 本来就是正解，不套用本方法
- 该类型没有任何专用访问器，且记录确实位于工作区可见目录 ⇒ 正常文件系统发现即可
- 原生工具覆盖不到目标状态（如只列 pending 且已 done 项不可分页）⇒ 转向该子系统的权威文档/数据根声明，而不是反复换措辞全库搜
- 系统明确登记并授权了直读路径时 ⇒ 先补授权再直读更短，不必经列表工具绕行
