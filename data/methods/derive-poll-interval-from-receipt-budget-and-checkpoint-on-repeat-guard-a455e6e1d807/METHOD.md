---
method_id: derive-poll-interval-from-receipt-budget-and-checkpoint-on-repeat-guard-a455e6e1d807
name: derive-poll-interval-from-receipt-budget-and-checkpoint-on-repeat-guard
description: 轮询非终态异步门禁（独立审查子代理、CI 检查等）时，首个非终态回执已回答『现在完成了吗=没有』，其预算元数据（deadline/estimated/remaining）已回答『还要多久的量级』。此后相邻回执只剩纯倒计时差异，即无新信息信号。正确动作：先一次性把已核事实+唯一放行条件+下一步落账，再用最新 remaining 按比例定下一次等待间隔（如 remaining/4，夹在 30~120s），而不是按最小间隔重复同一查询直到 runtime repeat_guard 介入；guard 一旦触发，视为『节奏已超信息增益』的机械证据，落账并加大间隔，绝不原样重发。终态或回执出现语义变化即脱离该节奏。
aliases: 审查还在跑要不要一直查状态, pending轮询间隔怎么定, 回执只剩倒计时还有必要再查吗, 重复调用提醒后先记进度再等, 异步审查等多久查一次合适
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:372b9ccf-bce6-4d53-bbb2-473317632a4d:932:5adb496357d4b68390ef
evidence_refs: learning:learn:83be3354272e
created_at: 2026-12-21T18:15:48.786205+08:00
updated_at: 2026-12-21T18:15:48.786205+08:00
---
## Trigger
异步门禁轮询收到非终态回执（pending/review_still_running），且回执携带预算元数据（deadline_seconds/estimated_seconds/remaining_seconds）；或同一非终态查询已重复多次、runtime 发出 repeat_guard 提示先落账。

## Discriminator
knowledge-at-time：首个 pending 回执已同时给出『未完成』与『还剩约 679s / 预算约 713s、预估约 357s』。因此在第 2、3 次相同 status 调用发出前就可知：回执间唯一差异是倒计时，纯倒计时=无信息增益——下次再问的时机应由元数据算出，而非固定最小间隔重试。

## Short path
- status(wait_seconds=30) 首查 → pending：读预算元数据，确认唯一放行条件（终态 PASS + 对应 child_id/candidate_sha256）。
- 一次性写 task_state 账本：已核事实+未决+下一步，使长等待不依赖重复查询维持状态。
- wait(remaining 按比例、夹 30~120s) → status；每次用最新 remaining 重算间隔，回执 diff 仅剩倒计时则维持该节奏。
- qualification 到终态即停：PASS 才进受保护动作并核对 child_id/candidate_sha256 一致；FAIL 停止并按失败处理。
- 若 repeat_guard 仍触发：立即落账并加大间隔重算，不原样重发同一调用。

## Stop conditions
- qualification 到终态：PASS→推进受保护动作；FAIL→停止轮询并升级
- remaining_seconds 耗尽仍非终态——按超时/失败处理，而非继续拉长间隔
- repeat_guard 触发：处理方式=落账+加大间隔，不是再查一次
- 相邻回执出现语义变化（reason/attempts/错误），退出纯倒计时节奏，按协议节奏处理新信息

## Verification
- 相邻两次非终态回执 diff 仅剩 remaining 倒计时，才允许拉长间隔；否则退回协议节奏
- 进入长 wait 前，账本已含该门禁的已核事实+唯一放行条件条目
- PASS 作为放行凭据前，核对其 child_id 与 candidate_sha256 与当前产物一致（本集 push 前回执含匹配的 candidate_sha256）
- 同一 run 内 repeat_guard 对同一查询至多触发一次；第二次触发说明间隔重算未被执行

## Counterexamples
- 回执无预算元数据（如 checks 只报 pending 无 ETA）：无法从回执推导间隔，改用任务书固定节奏或历史观察时长，本方法不适用
- 相邻回执有语义变化（reason 改变、attempts 增加、错误出现）：每次调用都新增信息，按协议节奏继续查询，不要拉长间隔
- remaining 已小于一个等待粒度（终态临近）：再等一次短 wait+一次 status 即可，无需间隔调度
- 任务书显式定义等待参数+次数上限的轮询预算：应按预算计数每次消耗，不要用间隔算术替代计数
