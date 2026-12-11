---
method_id: external-countdown-pending-book-facts-and-single-wake-not-repoll-beaee2610362
name: external-countdown-pending-book-facts-and-single-wake-not-repoll
description: 对依赖项（准入审查、子代理、外部审批）的状态查询返回 pending、reason 指名外部在途过程、回执携带剩余时间/截止时间时，该回执就是本时刻的终答：本 run 没有任何动作能改变外部过程的终态，时间地平线内重发同一查询必然得到相同结果、零信息。正确动作是立即把已核事实与下一步写入持久账本，排程恰好一次事件驱动唤醒（终态谓词+截止兜底），随后只做与该依赖无关的一次性核验，不做同参重询。本集同一状态查询发了 3 次、靠护栏才停，这个重复在第一次 pending 回执时即可避免。
aliases: 同一状态查询别查第二次, 有倒计时的等待别轮询, 挂起转定时任务, 为什么没变化还重复查状态, 干等不如记台账挂事件
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:5452:76bbd016edd9691cef6d
evidence_refs: learning:learn:750cf308cd44
created_at: 2026-12-06T10:43:45.653434+08:00
updated_at: 2026-12-06T10:43:45.653434+08:00
---
## Trigger
状态/资格查询回执为 pending，reason 指名外部在途过程（子代理未结算、审查仍在跑等），且回执含 remaining_seconds/deadline 等时间地平线字段。

## Discriminator
pending 回执同时具备 (a) 外部所有权的原因 与 (b) 时间地平线 ⇒ 终态由外部过程在已知窗口内驱动，本 run 无动作可改变它，地平线内同参重询必然同答、零信息；这两个字段在第一次 pending 回执中就已完整可见。

## Short path
- 首次 pending 回执即视为该未知量当前终答，记录外部原因与时间地平线
- 将已核事实+出处引用+未决项+下一步一次性写入持久账本
- 排程恰好一次唤醒：终态事件谓词 + 截止时间兜底
- 唤醒前只执行与该依赖无关的核验，每项一次，不回查依赖状态
- 唤醒后先核终态与身份绑定（sha/receipt 一致），再继续原计划

## Stop conditions
- 取得该依赖终态回执且绑定身份一致
- 账本已写入、唤醒已排程且无其他可独立推进的工作

## Verification
- 同一 run 内同一状态查询的同参重复次数=0；若 >1，每多一次必须对应一个本 run 主动施加的状态变更动作
- 唤醒排程回执同时包含终态事件谓词与兜底时限
- 每条已核事实在账本中有可解析引用

## Counterexamples
- pending 原因本地可修（命名缺失字段、可补前置）→ 这是合同差分，补齐后重发，本卡不适用
- 本 run 已发出会改变依赖状态的动作（steer、取消、重提）→ 重询一次是对自身动作的验证，合法
- 外部时延无上界且无时间地平线（人工浏览器审批类）→ 改用管道上限内分片等待并报告用户，不排长兜底唤醒
- 首次查询时地平线已耗尽或即将耗尽 → 立即重询一次优于排程
