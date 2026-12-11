---
method_id: align-to-counterpart-live-contract-before-building-parallel-authority-1b259ff84048
name: align-to-counterpart-live-contract-before-building-parallel-authority
description: 当对端 lane 是共享契约（凭据签发/schema）的验真与权威方时，己方只能把签发/派发侧实现为『调用对端权威入口的 fail-closed 适配器』，不得按任务书快照自建一套凭据权威（进程内签名、issuer 非空校验等）。设计前先直读对端当前真实源码/事件面确认现役 schema 与签发函数；因对端在途，冻结候选前还要再探测一次是否有契约升级，发现变更（如升级为持久签发事实+白名单+撤销事实）立即对齐并复跑联合测试，确保系统内只存在一个凭据权威。
aliases: 跨会话协作先看对方最新 schema 再动手, 自己搞签发后来被删掉重写, 避免两套签发入口并存, 任务书里的接口版本已经过期, 对方升级了跟着改
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:1071:920d00121cfb6e7078cc
evidence_refs: learning:learn:0ee2a22afdcd
created_at: 2026-12-04T22:23:31.347607+08:00
updated_at: 2026-12-04T22:23:31.347607+08:00
---
## Trigger
多 lane 协作任务：任务书要求实现凭据/claim/接续事件等共享契约面，且验真与权威被明确划给对端 lane（如『对端负责引擎验真、复用现有可信 claim/事件/CAS 核验、禁止抢写』），任务书里只携带对端接口的某一时点快照（如要求签发某个 /v1 schema 的续接 claim）。

## Discriminator
实现开始前已有两类可观察事实：(1) 任务书自身的分工条款已声明验真权威在对端；(2) 协调快照显示对端 goal 仍 active、doing>0、checkpoint 距今仅数分钟，且对端 worktree 有数十个未提交在途改动——即对端正在同一接口上快速推进，任务书中的 schema 快照极可能已过期，任何自建平行权威都可能随即作废而被删除重写。

## Short path
- 读协调快照与对端 goal/worktree 状态 → 判定『对端在途推进、任务书接口快照有过期风险』
- 按任务书点名路径定向直读对端当前真实源码/事件面 → 记录现役 schema 版本与权威签发/验真入口
- 把己方签发侧实现为对端签发函数之上的 fail-closed 适配器：签发事实或 schema 版本缺失/不符即拒绝派发、不启动 run；不自建签名/验真模块
- 冻结候选代码前，再探测一次对端 worktree/事件面是否契约变更 → 若已变更，删除自建替代物、对齐新契约并复跑联合测试
- 取直读对端真实 src 的联合端到端证据（签发事实恰一条、伪造/重复/撤销凭据被拒、跨进程重启行为）→ 证据齐即停

## Stop conditions
- 已取得与对端当前权威契约一致的联合端到端证据（真实引擎真实队列，非 mock 固定提示）
- 己方树中确认无任何自建凭据签发/验真逻辑，且 fail-closed 分支已被测试验证（如对端签发模块不在场→拒绝签发）

## Verification
- 全库确认凭据权威唯一：签发/撤销只调用对端权威函数，operation 与队列条目 id 绑定
- 伪造凭据、签发事实缺失、重复 claim 必须被拒且不作为普通 run 执行；适配器侧在未签发时降级不启动
- 跨进程重启后已撤销凭据被拒、重新派发重新签发后可接续，证明撤销/签发事实走的是对端持久账本而非进程内状态

## Counterexamples
- 对端 goal 非活跃、无近期 checkpoint、worktree 无在途改动信号 → 任务书快照可采信，按其 schema 直接实现，不必加探测
- 契约面权威被任务书/设计明确划归己方，对端仅是消费方 → 己方自建凭据设计是正确的，不该外移权威
- 对端接口已合入并冻结（有明确变更冻结约定）→ 按快照实现即可，把对齐放到对端主动通知的例行复验
