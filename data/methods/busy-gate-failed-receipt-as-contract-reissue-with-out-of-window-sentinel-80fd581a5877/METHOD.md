---
method_id: busy-gate-failed-receipt-as-contract-reissue-with-out-of-window-sentinel-80fd581a5877
name: busy-gate-failed-receipt-as-contract-reissue-with-out-of-window-sentinel
description: 受管服务的长窗口动作（重启/发布）以终态 failed 收口、且回执 detail 自带机制归因与 sanctioned 续步（busy 类：confirmed_busy + 附证据 override 配方）时，把回执当合同读：按 detail 的失败类别词分流，只对回执未回答的唯一外部未知量（锁持有者是否真实在跑）做一次协调面点查；持有者活跃则不 override、不直连脚本，取消窗口内旧哨兵后原参重发拿新窗口，核验哨兵排在 busy 窗口之外（窗内自唤醒会持锁饿死 idle）。自描述回执在手后，不再用事件流/记录库/文件系统全目录枚举重新归因——归因与下一步已在回执里，搜索空间坍缩为一次定点 status 查询加一次协调面点查。
aliases: 重启等不到全局空闲一直失败, 能不能强制重启打断别的会话, 失败详情自带处置建议照做就行, 核验闹钟要排在忙碌窗口之后, 服务更新卡在等会话退出
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b63978ff-d9ea-4e7f-a98d-11c3b84bf0ef:907:2e5e76baae3b40e2ea46
evidence_refs: learning:learn:caffb3d5126f
created_at: 2026-12-19T22:20:58.282255+08:00
updated_at: 2026-12-19T22:20:58.282255+08:00
---
## Trigger
service_control 类受管动作以终态 failed 收口，回执 detail 内嵌机器可读的机制归因（如 target still busy after 900s: confirmed_busy: active run locks: N）并点名附证据推进的 gated 续步（override）；此前已由协调面/事件流确认存在其他活跃会话。

## Discriminator
detail 的失败类别词是第一判别面：confirmed_busy = 确定性空闲闸、锁真实存在且经系统复核，非瞬态故障 → 禁止 override（除非用户显式授权），续步 = 重发 + 窗外哨兵；superseded/generation 漂移类 → 重绑当前 generation 而非原参重发。锁持有者活性以协调面（他 session 的 goal/job/事件流）为权威来源，不以文件系统枚举为准。

## Short path
- 对失败 action 做一次定点 status 查询取权威回执，从 detail 提取失败类别词与 sanctioned 续步配方
- 只对回执未回答的未知量——active run locks 持有者是否真实在跑——做一次协调面/事件流点查；不做全目录或文件系统枚举
- 类别=busy 且持有者活跃：不 override、不直连脚本；取消排在 busy 窗口内的旧哨兵
- expected generation 不变原参重发重启，取得新等待窗口；新哨兵延时 > busy 窗口（900s 窗口则排 1200s 级）
- 报告写明风险分支：窗内他 session 仍活跃则再次 busy 失败；立即生效需用户显式授权 override

## Stop conditions
- 回执已给出机制归因、协调面已回答持有者活性：停止一切调查类查询，进入处置
- 重发回执确认受理后停止执行类动作，只保留定时核验
- 用户显式授权 override：停止等待分支，按回执配方附证据推进

## Verification
- 新 action 终态 succeeded，且四服务 git_head/desired generation 收敛到目标值
- 核验哨兵时间戳 > busy 窗口长度，窗口内无本会话自唤醒记录
- 全程无无授权 override、无绕过受管入口的直连重启
- goal 收口前自报 evidence_refs 已补齐（fail-closed 闸要求）

## Counterexamples
- detail 为漂移类失败（如 superseded while waiting: desired deployment advanced）：原参重发会再次被 supersede，应改为绑定当前 generation 的重启；busy 分支不适用
- 协调面显示无活跃他 session 且锁陈旧（僵尸锁）：活性判别翻转，应走清理或按回执配方附证据 override，而非重发干等
- detail 不含机制归因（opaque 失败原因）：回执不能当合同，事件流/日志级诊断才是正路，本方法不适用
