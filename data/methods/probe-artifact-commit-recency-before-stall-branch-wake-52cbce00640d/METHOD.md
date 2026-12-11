---
method_id: probe-artifact-commit-recency-before-stall-branch-wake-52cbce00640d
name: probe-artifact-commit-recency-before-stall-branch-wake
description: 统筹/接手中，依据协调账本里他会的 last/checkpoint 时间戳得出『对方停滞、需唤醒』并准备介入（唤醒/接管/催办）时，先识别该时间戳的记账语义：同一回执里 session 的 last 与 goal 的 last_cp 时刻微秒级邻接，说明它是账本写入派生的时间，不是逐动作心跳——账本无新写入只证明『没写账』，不证明『没干活』。对以 git 分支为交付物的 goal，一条定向只读命令取其分支最近 commit 时间即可把『停滞 vs 记账滞后』一次定谳：活跃则取消唤醒转只读监视，停滞才进入落盘核查+唤醒。
aliases: 对方没动静要不要唤醒, 以为另一个会话停摆了, 看最近提交判断还活不活跃, 协调状态时间戳只是记账, owner 几小时没更新是不是死了
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:85c6135b-6fc7-4f55-ba32-98d35191a7bf:113:2d8b4c23244d20235cde
evidence_refs: learning:learn:5dae352a594c
created_at: 2026-11-26T21:46:37.290780+08:00
updated_at: 2026-11-26T21:46:37.290780+08:00
---
## Trigger
协调/统筹状态核查中，依据账本 last（或 last_cp）时间戳判定归属他会的 Goal『owner 停滞』，且下一步动作具有介入性（唤醒、打断、接管、催办）。

## Discriminator
同一状态回执内 session 的 last 与 goal 的 last_cp 时间戳几乎相同（微秒级差，本集 18:40:50.387284 vs .387294）→ last 是 checkpoint 记账派生字段而非活动心跳；且 checkpoint 内容显示刚完成大项收口、push/PR 闸尚未走完，属 mid-flight 语境。账本沉默 ≠ 没有活动，当时即可把『停滞 3 小时』降级为与『记账滞后但仍在干活』并列的待验假设。

## Short path
- 读协调账本；核对 last 与 last_cp 的耦合关系，据此把『停滞』降级为待验假设，与『记账滞后但在干活』并列，不写入结论性叙述
- 一条定向只读命令在交付工件面取活动痕迹：按 committerdate 排序列分支（git for-each-ref --sort=-committerdate）或在 goal 分支上取最近 commit 时间（git log -1 --format='%h %ci'）
- commit 时间在停滞阈值内 → 判活跃：不唤醒，转只读监视并可排程自动复查；顺带核查 lane 间冲突面等非介入事项
- commit 时间陈旧且 worktree 有未提交改动 → 停滞成立：才按停滞分支先核落盘/备份状态，再唤醒
- 上报中以工件证据（commit sha+时间戳）承载活跃/停滞裁决；若先前叙述断言过停滞，显式勘误

## Stop conditions
- 工件面最新活动时间已取得 →『是否停滞』未知量定谳，停止探测
- 判活跃 → 不执行任何唤醒/打断，进入监视姿态
- 判停滞 → 才转入落盘核查与唤醒流程

## Verification
- 停滞/活跃结论引用的证据必须是工件面回执（分支 commit sha+时间），不是账本 last 字段
- 探测显示阈值内新 commit 时，唤醒/接管动作未被执行
- 若中途叙述出现『停滞 X 小时』，最终上报含显式修正

## Counterexamples
- goal 交付物不是 git 工件（外部服务操作、消息应答类）：无 commit 时间戳可探，需换权威面（服务 status、显式 ack），此时账本时间戳可能是最佳可用信号
- last 字段已被验证为逐动作心跳（随普通读写刷新）：长间隙本身就是强停滞证据，可直接进入停滞分支
- 分支上近期 commit 来自第三方会话/CI 而非 owner：工件新近 ≠ 该会话活跃，需归因后再判
- 下一步动作本无介入性（本来就要只读观察/读文件）：误判成本低，不必为每次只读动作增加探测仪式
