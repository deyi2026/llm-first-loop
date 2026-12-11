---
method_id: preflight-gate-refs-before-invoke-reroute-forward-only-divergence-fd9b8101bb9a
name: preflight-gate-refs-before-invoke-reroute-forward-only-divergence
description: 调用会把『钉死的 base/head』与多个 ref 做全等比较的门禁（合并审查/宿主签发类）前，若快照里已可见『base==本地 ref 但与某共享远端 ref 不等』，先做一次定点谓词读取并逐 leg 求值，而不是先发一次试探性调用。唯一假 leg 落在只能被合规流程单向前进的共享 ref 上（如受保护 main）时，门禁结构性不可满足：改道由能移动该 ref 的流程（PR+CI）承担合并与验证，受管对象以如实原因收口；假 leg 本地可修（如 lane base 过期）才走常规刷新+重发。避免注定失败的调用与事后源码考据。
aliases: origin/main 落后导致合并门禁死锁, 报 lane_base_or_head_stale 先别急着重试, 受保护分支推不了 main 时 lane 怎么合并, 调用门禁前先核对各 ref 是否一致, verify_ref 一直签不出来 换 PR 流程
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:2196:6e9f93bfd63710d1e781
evidence_refs: learning:learn:d6a570f2829c
created_at: 2026-12-01T03:23:12.242098+08:00
updated_at: 2026-12-01T03:23:12.242098+08:00
---
## Trigger
即将调用某门禁/签发动作，其接受谓词要求 pinned base 与多个 ref 全等；而手头 ref 快照已显示 base 与某一共享远端 ref 不等。

## Discriminator
调用前已观测到的 ref 不等式本身：base==refs/heads/main 但 origin/main 是另一提交；拒绝码/门禁名（*_stale 类）指向的恰是这类 base/head 腿。关键属性：该假 leg 上的共享 ref 只被合规流程单向前进（受保护），本地任何动作都无法令其等于 base。

## Short path
- 汇总已观测 ref 快照与 lane 记录，列出全部候选 leg 的不等项（本集仅 origin/main≠base）
- 把『门禁此刻是否会接受』当唯一未知量，一次定点读取谓词（错误码释义或 issuer 源码），不先发试探调用
- 逐 leg 将谓词与快照求值，定位唯一假 leg
- 判可满足性：假 leg 能否在不违反保护规则前提下取等；不能⇒结构性死锁，改道由 PR 承担合并+CI，lane 以如实 close_reason 收口；能⇒修 leg 后正常走门禁
- 以改道流程的真实回执（PR merged、CI 绿、远端 ref 值）验证目标事实后停止

## Stop conditions
- 谓词逐 leg 全真且门禁签发成功（拿到 verify_ref 类凭证）
- 证明结构性不可满足且改道完成：合并/CI 由替代流程出回执，受管对象以如实原因收口
- 唯一假 leg 属本地可修复（lane base 落后本地 main）⇒ 走常规刷新分支，不进入改道

## Verification
- 引用的谓词源码位置与拒绝原因码对应，且 leg 集合覆盖观测到的全部不等项
- 『不可满足』结论有外部回执支撑（如保护分支拒绝直推、PR 合并使远端 ref 越过 base）
- 收口记录写明合并闸由替代流程完成，不留未解释的凭证缺口

## Counterexamples
- 假 leg 是 lane 自身 base 落后本地 main：刷新 lane 后门禁即可满足，套用改道会绕开正常闸
- 源码谓词只比较本地 refs、不含远端 leg：观测到的 origin 差异与门禁无关，应正常调用
- 共享 ref 无保护、可直推或回退对齐：先对齐再走门禁，而非改道
- 拒绝属瞬时竞态（他人在途写、有界等待可能自愈）：等待+复测，不立即判死锁
