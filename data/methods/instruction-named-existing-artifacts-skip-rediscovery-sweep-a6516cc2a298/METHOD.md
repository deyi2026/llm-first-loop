---
method_id: instruction-named-existing-artifacts-skip-rediscovery-sweep-a6516cc2a298
name: instruction-named-existing-artifacts-skip-rediscovery-sweep
description: 续跑/纠偏指令显式声明既有产物已存在并点名路径时，指令指针本身就是定位答案：先用一次有界元数据读（goal/task 详情）把目录简写展开成全路径，再直接读取点名证据文件——这些文件自描述当前状态与 remaining 差集，直接决定本轮增量动作。全树/全目录搜索对『指令已回答在哪』这一未知量零收窄，只产生超时与误投（实测两次 search_files 60s 超时、一次错误 workdir）。宽搜只留给指针失效断边或内容作用域未知量。
aliases: 续跑指令点名文件直接读, 别全盘搜索已有产物, 纠偏任务增量补夹具, resume instruction already names the files, 指令给的路径就是定位答案, remaining 清单当工作清单
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:1276:9544b538510b226aeeb1
evidence_refs: learning:learn:758783c79286
created_at: 2026-12-05T08:58:27.115012+08:00
updated_at: 2026-12-05T08:58:27.115012+08:00
---
## Trigger
续跑/纠偏类指令显式声明既有产物已存在并点名路径/回执（形如『X 已有真实状态，勿清空/重复』），且任务是在其上增量推进（补 delta、核闸、出报告），需要先定位读取这些产物。

## Discriminator
进入定位阶段时，指令文本已给出具名产物指针（文件名+目录简写、修正回执、状态描述），且点名文件自描述剩余工作（remaining 清单）。『在哪』已被指令回答；唯一未知量是简写到全路径的展开与文件内容本身，两者都有界（登记元数据一次读 + 点名 read_file），宽搜索对它零收窄。

## Short path
- 会话身份核对：session-scoped 只读回执确认目标会话。
- 一次有界元数据读（goal/task 详情或协调视图）把指令中的目录简写展开成完整根路径；该记录通常同时给出脚本与回执 sha。
- 直接 read_file 指令点名的证据文件，取得当前状态与 remaining/delta 清单。
- 仅对 remaining 差集用权威写入口写入并回读，重跑计数核对防重复。
- 按点名闸清单逐项核验，产出 go/no-go 与宿主侧精确命令。

## Stop conditions
- 点名产物已读取且 remaining/delta 明确、回读 PASS——定位阶段结束，转入增量写。
- 点名指针失效（文件不存在或与回执哈希不符）——记录断边，转一次有界精确检索，不对同一语料重跑同型宽搜。

## Verification
- 回读身份字段与上游 seed/receipt 一致（readback PASS、sha/会话 id 对上）。
- 增量写入后重跑计数不增（无重复夹具/行）。
- 调用清单中没有针对指令已点名范围发起新的宽搜。

## Counterexamples
- 指令未点名任何产物、上一轮状态完全未知的新调查——宽发现可能正是正确第一步。
- 点名文件已失效或哈希与回执不符——provenance 边断裂，不硬套本方法。
- 未知量是内容作用域（某机制在哪段实现），而非定位指令点名的具名产物——需换检索面。
