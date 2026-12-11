---
method_id: refresh-cas-expected-version-by-targeted-reread-after-queue-version-conf-416173c7fceb
name: refresh-cas-expected-version-by-targeted-reread-after-queue-version-conflict
description: 在多会话共享、由自动校验流水线异步盖章的 version/CAS 队列账本上做 confirm/抢槽/终态转换时，version_conflict 拒绝不是故障而是并发写信号：不原地重试，也不直接复用错误回执里的 current 值（它本身在老化，且条目状态可能已变），而是先做一次只针对该条目的定点重读，确认条目仍处可确认态后再用新鲜 version 重发。若任务契约声明真实 S0 会在提交与确认之间写条目，可在首次转换前预防性重读，省掉一次必然失败。一次重读后仍冲突则停止并排查写入方，不进入重试循环。
aliases: 队列confirm报版本冲突怎么办, version_conflict后重读再确认, 乐观锁版本号过期重取, 队列条目被后台校验改了version, expected version用回执里的还是重新读, 抢合并槽时版本冲突
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3904:00488a964330a388938a
evidence_refs: learning:learn:00870dfbb9ff
created_at: 2026-12-02T15:55:42.238517+08:00
updated_at: 2026-12-02T15:55:42.238517+08:00
---
## Trigger
对带 version/CAS 的共享队列/账本条目执行状态转换（confirm 抢合并槽、终态确认等），回执以 version_conflict 拒绝并给出 expected/current 差值；或任务契约声明 S0/校验流水线会在两次调用之间异步写入该条目。

## Discriminator
拒绝码是 version_conflict且回执同时给出 expected 与 current（本集 expected=1 current=3），证明是并发异步写导致的版本过期，而非权限或政策拒绝；提交与确认之间版本已跳变说明条目是热记录——任何从旧回执继承的 expected 都不可信，错误回执里的 current 同样在老化。

## Short path
- 收到 version_conflict 后不做任何重试：先做一次只针对该条目的定点重读，同时核对 status 仍处可确认态、无 needs_human/close_reason、slot_owner 未变
- 用重读得到的新 version 作为 expected 原样重发被拒的那条 CAS 变更
- 把成功回执返回的新 version 记为下一次转换的候选 expected；两次转换之间若有异步写入证据（如 S0 盖章），转换前再定点重读一次
- 预防式用法：任务契约已声明真实 S0 会在提交与确认之间写条目时，首次 confirm 前直接重读，省掉必然失败的那一次调用

## Stop conditions
- 条目达终态 merged/closed、槽已释放（slot_acquired_at 为空）且回执交叉核对一致，即停止
- 一次定点重读加重试后仍 version_conflict：存在持续并发写，停止循环，排查写入方或上报
- 重读发现条目已 needs_human、进入失败态或槽被他人持有：不再 confirm，按该状态处理或交接
- 真实权限门拒绝 main ref 写入：按交接合同移交精确 base/head/ref/queue version 给授权方，不重试

## Verification
- 重发成功的回执显示 status=merging、slot_owner=本 lane，并记录新 version 供下一步使用
- CAS update-ref 后 rev-parse 验证 main==head 且 parent==base，确认纯快进
- 终态回执显示 merged 且槽已释放，queue 与 lane 的版本号和状态单调一致

## Counterexamples
- 单写者、无自动流水线的本地记录：create 回执的 version 依然有效，预防性重读只是浪费一次调用
- 拒绝属政策/前置类（stale base、paths 不相交、verify 不覆盖 base）：修复靠补齐被点名的合同差分，不是刷新 version 重发
- 错误回执或重读显示条目已终态或 slot_owner 为他人：任何 version 都不应再 confirm，走对账/交接
- 拒绝码是权限/认证类而非 version_conflict：重读不解决该类失败
