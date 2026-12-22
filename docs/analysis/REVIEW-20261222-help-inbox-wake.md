# 审查与建议方案：协助收件箱自动收口 + help_request 自动派发（2026-12-22）

> **处置状态（2026-12-22 20:12 更新）**：§0–§8 为审查时点（18:27）快照。文内 F1–F11 已逐项处置（修复 / 口径明示 / 记录为后续规模项），本地 main 已到 `46388bc61`，deployment generation 560 已生效并完成 live 端到端验证；完整处置对照、live 证据与残余边界见 **§9**（与 §9 冲突的早期结论以 §9 为准）。

## 0. 审查对象与基线

- **审查目标**：`main@aca83a65a`（Merge `feat/help-inbox-wake-20261222`，包含功能提交 `97e881a44` 与复审修订 `090d9f2c1`；15 files，+1432/−123）。
- **工作区提示**：当前 shell 所在分支 `wip/help-inbox-wake-oldbase-20261222@a38ebf763` 是同一功能的 old-base 孪生副本（落后 main 49 个提交，**不含** `090d9f2c1` 的三项修订），不应作为合入对象。本报告全部结论均以 `main@aca83a65a` 的代码为准；验证在 `.worktrees/main-checkout-20261211`（main 检出）上执行。
- **部署/运行态**（审查时刻，`service_control status`）：desired generation 557 → `git_head=aca83a65a`，release 目录已备；四个 live 服务仍运行 `05cbada635d1`（`matches_desired_generation=false`），restart action `svc-23848e…` 处于 `waiting_for_idle`。**新功能尚未在 live 进程生效。**

## 1. 总体结论

| 问题 | 结论 |
|---|---|
| 还有没有 bug | **有**：1 个 P1 口径不一致（崩溃残留 pending 的权威判定不统一）、3 个 P2 竞态/诚实性问题（重复入队、迟到应答被静默丢弃、同 id 并发 `resolve` 可写坏 done = F10）、1 个 P2 旁路钩子缺失（`finalize_dispatch_plan`）；正常主路径未发现硬失败。另有安全/滥用边界未明示（F11）。 |
| 是否闭环跑通 | **代码层基本闭环，但有两处自愈缺口（F1/F4）**；**运行层尚未闭环**：新代码已合入 main + release 已备，live 服务仍是旧版本，重启等待中，无 live 端到端验证证据。 |
| 是否足够健壮 | 护栏（fail-closed 边界、去重、冷却、日上限、时间预算、损坏跳过）设计完整；主要短板：跨进程互斥缺失（F2）、同 id 并发写竞态（F10）、永久 skip 无限重试与唤醒重试成本及 cap 淘汰（F5）、TTL 静默解除 block 阻塞（F6）、崩溃残留态不自愈（F1）、滥用/注入边界（F11）。 |
| 是否足够优雅 | 模块边界清晰（help_inbox 存储 / help_reconcile 对账 / session_wake 唤醒 / lane_board 只读投影），注释与文档质量高；扣分项是账本归约与终态常量存在多份实现（F7）、`data_dir` 推导靠目录名启发式、若干读取逻辑重复。 |

## 2. 已验证事实（本报告取证）

| # | 项目 | 结果 |
|---|---|---|
| 1 | 功能定向测试（main 检出） | `.venv/bin/python -m pytest tests/unit/test_help_reconcile.py tests/unit/test_session_wake.py tests/web/test_queue_recovery.py -q` → **85 passed** |
| 2 | 相邻套件（main 检出） | `test_help_inbox + test_help_reconcile + test_help_s1_integration + test_session_wake + test_queue_recovery` → **99 passed**；`test_lane_board + test_lane_board_version_strip + test_lane_close_governance + test_lane_store + test_goal + test_goal_archive` → **132 passed** |
| 3 | 静态检查 | `ruff check`（本功能涉及 14 个 py 文件）→ **All checks passed** |
| 4 | 真实 data 目录 CLI dry-run（只读） | `scripts/reconcile_help_inbox.py --data-dir <repo>/data --json` → `scanned=3, matched=0, settled=0, degraded=[]`。3 条 pending 均合理保留：1 条 `goal_id=GOAL-20261220-10c9004a`（该 Goal 现为 `active`），2 条 `ts=2026-12-15T23:25`（距 7 天 TTL 尚差约 5.6 小时，2026-12-22 23:25 后才过期）。账本：466 goals（complete 377 / active 77 / blocked 12），412 lanes（merged 256 / closed 127 / abandoned 26 / active 2 / verifying 1） |
| 5 | 账本归约 parity（真实数据） | `help_reconcile._load_lane_statuses` 与 `lane_board._lane_versions` 终态集合完全一致：412 lanes / 409 terminal，diff 为空，degraded 为空 |
| 6 | 解析耗时（真实数据） | goals.jsonl（2.8MB/466 行）9.2ms；lanes.jsonl（582KB/412 行）4.8ms；`lane_board._load_terminal_goal_ids` 9.0ms —— 当前规模可忽略 |
| 7 | 崩溃残留态行为实测（临时脚本，见 §7） | 写入 done 但保留 pending 时：`HelpInbox.list_pending()` 仍返回该条、`counts={'pending':1,'blocking':1}`；`build_board` 的 `pending_help=0, blocking_help=0`（只 Board 跳过）；`reconcile_help_inbox` apply → `matched=1, settled=0, skipped=1`，pending 文件仍在；对该 id 再 `resolve()` 仍返回既有终态且不删 pending |
| 8 | 迟到应答实测 | 对已被 `auto_settle` 为 `closed` 的 id 调 `resolve(id, "new answer")`：返回 `state=closed, auto_settled=true`，`response` 仍是自动文案，**新 response 未写入 done**；`run_help_resolve` 回执 summary 仍为“[help 已应答]” |
| 9 | 部署状态 | 见 §0：desired 557/`aca83a65a` 已发布待重启，live `05cbada635d1` |
| 10 | 拷问复核（代码阅读，非运行实测） | `_safe_id` / `_valid_sid` 已做 id 白名单校验（无路径穿越）；`resolve` 无身份校验（`by_session` 仅显示）；`_atomic_write_json` 固定 tmp 名（F10）；`post`/`resolve` 无字段长度上限；`WAKE_PATROL_LIMIT=20`、tick 调用 `timeout_s=2.0 / time_budget_s=5.0`、`_HELP_WAKE_STATE_CAP=200` 淘汰可能丢弃仍 pending 的 attempts 状态 |

未覆盖 / 未复测（不背书）：并发竞态未做并发实测（F2、F10 为静态分析）；pyright 未复跑（合并提交声明通过）；live 唤醒端到端未验证（服务未重启）。

## 3. 问题清单与建议方案

> 文件路径均相对 `main@aca83a65a`。优先级：P1 = 会造成持续错误状态/成本泄漏；P2 = 明确缺陷或明显健壮性缺口；P3 = 可观测性/优雅性打磨。

### F1 [P1] done 权威回执与 pending 残留口径不一致：永久幽灵阻塞 + 无界重唤醒

- **位置**：`src/llm_loop/introspection/help_inbox.py` `resolve()`（L164-167 遇 done 直接返回）、`auto_settle()`（L212 遇 done 返回 None，不清理 pending）、`list_pending()`（L248）/`_scan()`（L300）；`session_wake.patrol_pending_help_wakes()`（L531 用 `HelpInbox.list_pending()`）；`lane_board._read_help_pending()`（L402，唯一检查 done 回执的读侧）；`tools_merge_queue.run_lane_gate_check`（S1-08 数据源 = `HelpInbox.list_pending()`）。
- **机制**：`resolve`/`auto_settle` 的写序都是「先 done（权威）→ 再删 pending」，并在删失败时 catch OSError 只记日志（注释明确写“pending 残留会被 board 的 done 回执检查跳过”）。但**只有 Board 做了 done 回执检查**：
  - `HelpInbox.list_pending()/counts()` 只看 `pending/` 目录 → `help_inbox` 工具仍计数；S1-08 仍判 `help_blocking` fail。
  - `patrol_pending_help_wakes` 用 `list_pending()` → 会把已终态请求继续当作 pending 唤醒：`_enqueued_recently` 30 分钟后失效 → 再次入队，受每目标日上限 8 次限制但跨天继续。
  - `reconcile_help_inbox` 对残留条目 `matched=1`，但 `auto_settle` 遇 done 存在直接返回 None → `skipped=1`，**不删 pending**；`resolve` 遇 done 也直接返回不删 pending。
  - 结果：该残留文件不会被任何现有路径自愈（除手工删除），Board 显示 0 而门禁/工具/巡查永远视其为 pending。
- **实测证据**：§2 #7。
- **建议方案**：
  1. 在 `HelpInbox` 内集中定义「done 回执权威」判定（建议抽 `_terminal_receipt_for(msg_id) -> dict | None`：读取 done 目录对应文件，校验文件内容的 `id` 与文件名 stem 一致且 `state ∈ HELP_TERMINAL_STATES`）。`list_pending()` / `counts()` 跳过有合法回执的 pending；**保持 `_scan/list_pending` 注释声明的“读路径零写副作用”契约，读路径不做 unlink**。
  2. 残留清理放在写路径与对账路径：`resolve()` / `auto_settle()` 在发现 done 合法回执且 pending 仍存在时补删 pending（幂等返回值不变）；`reconcile_help_inbox` 对“matched 但 `auto_settle` 返回 None（已终态）”的条目显式执行同样的补删并单独计数（如 `cleaned`），CLI/周期对账因此可自愈残留。done 存在但解析失败/校验不过 → **不删 pending**，按损坏保持 fail-closed 并计入 degraded/corrupted。
  3. `patrol_pending_help_wakes` 随之自动收敛（走同一 `list_pending` 即可，不另做判断）。
  4. 注意：读跳过之后残留文件仍在磁盘上（`help_inbox` 工具不显示），需要在周期对账或 CLI `--apply` 清理；清理前 `corrupted_count()` 不计它（解析成功）。
  5. 新增回归测试：写入合法 done 并保留 pending → 断言 `list_pending()==[]`、`counts()=={'pending':0,'blocking':0}`、S1-08 `pass`、`patrol` `attempted==0`、`reconcile_help_inbox` 后 pending 文件消失；写入损坏 done + pending → 仍视为 pending 并如实报 degraded（不被误删）。
- **验收**：模拟 done+pending 并存，上述断言全部成立。

### F2 [P2] 即时唤醒与心跳巡查缺少跨进程互斥：同一 help 重复入队 / 日上限可被并发突破

- **位置**：`src/llm_loop/introspection/session_wake.py` `attempt_wake()`（L368 `load_ledger` → L371 `_enqueued_recently` → L376 `_cooldown_state` → HTTP `_enqueue` → L428 `_commit_ledger`）；`_ledger_mutex` 只包住读改写，不包检查与 HTTP。
- **机制（静态分析）**：host 工具进程（`help_request` 即时唤醒）与 web 进程（15s tick 的 `patrol_pending_help_wakes`）可能同时检查同一 `help_id`：都看到 `help_wakes[mid]` 为空/超窗 → 都通过 → 都 POST `/api/v1/chat/queue`（202）→ 同一请求产生两条唤醒注入、两次 run。并发 `help_request` 到同一目标时，`_cooldown_state` 的日上限检查发生在各自账本提交之前，计数可能超过 8；`_record_help_wake_enqueued` 是覆盖写而非 check-and-set，无法兜底。
- **建议方案**：
  1. 在 `_ledger_mutex` 内做**检查+预占**：先 `load_ledger`，在锁内判断 `_enqueued_recently`、冷却、日上限，可通过则写 `help_wakes[mid] = {status: "wake_reserving", target, reserved_epoch, reserved_by}`。预占**不消耗**日计数、不更新 `last_at`（保持 `_record_wake` 仅在 `wake_enqueued` 时 +1 的语义，HTTP 失败不扣配额）。
  2. 预占成功者才发 HTTP：成功（202）→ 锁内写 `wake_enqueued`（`last_attempt_epoch`、日计数 +1、清 reserving）；失败 → 锁内清 reserving 或按 F5 的分类置失败/终态。
  3. 租约回收：`reserved_epoch` 超过 N 秒（建议 > `timeout_s × len(web_base_urls)` 再加余量；tick 调用是 2s×最多 2 个 URL）视为失效，下一 tick 可在锁内回收，防进程崩溃留下永久 reserving；回收本身也必须锁内做，避免与持有者并发重复发送（回收后原持有者若还活着仍可能发 HTTP → 需要持有者成功回写时检查 token/owner 匹配，失败则不再入队）。
  4. 读改写一致：patrol 目前在锁外读 `prior_attempts`，`attempt_wake` 内部又 `_commit_ledger` 两次，随后 `_set_help_wake_state` 用旧值提交（lost update）；预占方案里 attempts/退避状态必须全部在锁内读-改-写。
  5. 更彻底的可选方案：给 `/api/v1/chat/queue` 增加幂等键（`dedupe_key="help:<mid>:<attempt>"`）由队列侧去重（涉及 web 层，范围更大）。
  6. 并发测试：双线程（或双进程）同时 `attempt_wake` 同一 msg，断言 `_enqueue` 只被调用一次、日计数只加 1；reserving 超时回收测试；持有者延迟回写 token 不匹配的测试。
- **备注**：未做并发实测；结论来自代码路径阅读。

### F3 [P2] 自动收口后迟到的 help_resolve 返回成功但静默丢弃 response（诚实性）

- **位置**：`help_inbox.resolve()`（L164-167：done 存在 → 返回既有 entry）；`tools_help.py run_help_resolve`（L318-323：payload 只有 `{id,state}`，summary 固定“[help 已应答] id=… state=… by=…”）。
- **现象（实测 §2 #8）**：对 `closed/expired`（`auto_settled=true`）的请求再次 `help_resolve`，工具返回 SUCCESS，summary 显示“已应答”，但传入的 `response` 没有写入任何地方（done 仍是自动收口文案）；调用方无法从回执区分“本次答复被记录”还是“早已终态”。若答复包含评审结论/关键信息，即被静默丢弃。
- **建议方案**（二选一）：
  - **A（推荐）**：当作“迟到补充”记录——在 done 记录追加 `late_response` / `late_by_session` / `late_at`（在锁/原子替换内重写），返回 `state` 保持原终态并带 `late_response_recorded=true`；summary 明确“已于 <resolved_at> 自动收口；本次答复已作为补充记录”。
  - **B**：返回 FAILURE `reason_code=already_settled`，附既有终态、`resolved_at`、`by_session/auto_settled`，且不写文件。
  - 无论哪种，summary 不应再无条件说“已应答”。
- **验收测试**：auto-close 后 `help_resolve`，断言 A 下 done 可回读 late_response，或 B 下返回 `already_settled` 且原 done 未变。

### F4 [P2] 终态旁路未挂收口钩子：`GoalStore.finalize_dispatch_plan` 直写 complete

- **位置**：`src/llm_loop/introspection/goal.py` `finalize_dispatch_plan`（L240-242：`current.update(status="complete", ...)` + `_atomic_rewrite`，随后直接 `return current`，无 `reconcile_help_for_goal`）；调用方 `src/llm_loop/web/plan_dispatch.py:332`。
- **影响**：聚合计划（dispatch plan）Goal 收口时，关联该 `goal_id` 的 pending 协助请求不会即时进 done，只能等最长 60s 的周期对账（若 web 未运行则只剩手动脚本/TTL）；该窗口内 S1-08 仍可能因它 fail。`090d9f2c1` 已补 `reconcile=False` 的 `commit_goal_completion` 主路径，但没覆盖这条直接写路径。
- **建议方案**：在 `finalize_dispatch_plan` 释放文件锁之后（或 `plan_dispatch.settle_plan` 收到 `closed` 后）调用 `reconcile_help_for_goal(audit_dir, goal_id, "complete")`，与 `GoalStore.update`/`goal_gates.commit_goal_completion` 同构（异常不阻断终态）；补一条测试（dispatch plan 关联 pending → finalize 后 pending 立即 closed）。
- **备注**：`LaneStore.close_if_live` 在“已终态”早退分支同样不补偿 hook，但周期对账可兜底；可与 `close` 幂等补偿一并统一到「终态落账后统一回调」。

### F5 [P2] 唤醒重试/成本：永久 skip 无限重试、重触发无总上限、链式唤醒仅靠提示词

- **位置**：`session_wake.py` `patrol_pending_help_wakes`（L539-592）、`attempt_wake`；常量 `WAKE_PATROL_RETRY_S=60`、`WAKE_ENQUEUED_RETRY_S=1800`、`WAKE_DAILY_CAP=8`、`WAKE_MIN_INTERVAL_S=900`、`WAKE_PATROL_LIMIT=20`、`_HELP_WAKE_STATE_CAP=200`。
- **静态分析**：
  1. **永久性 skip 无限重试**：`wake_skipped_target_not_found` / `wake_skipped_ingress_boundary` / `wake_skipped_boundary_unverified` / HTTP 4xx（如 409 `session_ingress_mismatch`）不会标记为终态，patrol 每 60s 重试直到 TTL 7 天（约 1 万次/请求），每次还提交一次 ledger 写入。
  2. **已入队未处理的重触发**：`WAKE_ENQUEUED_RETRY_S=1800` 后允许巡查再次入队；受目标日上限 8 次约束，但跨天继续，最长 7 天 → 单条未处理请求最多约 56 次唤醒 run（真实模型调用成本）。
  3. **冷却绕过面**：`attempt_wake` 对 `trigger=="help_request"` 和“巡查首次发现新 help id（`known is None`）”都 `enforce_min_interval=False`，即每个不同 help id 都能绕过目标 15 分钟冷却（仅受日上限 8 约束）；一条被唤醒的会话也可继续 `help_request` 唤醒其他会话（“禁止链式唤醒”只是注入文案）。
  4. 与 F2 叠加时，日上限判定可被并发突破。
  5. **上限/退避状态会被 cap 淘汰**：`_prune_help_wakes`（L472-484）在超过 `_HELP_WAKE_STATE_CAP=200` 时优先删不在 pending 的，但若 overflow 仍存在会直接删 `help_wakes` 最老 key（即使该 key 仍在 pending）→ attempts/退避状态归零，总尝试上限失效（`attempts` 也只在 patrol 分支写入）。
  6. **大 pending 饥饿**：patrol 每 tick 受 `WAKE_PATROL_LIMIT=20` 与 `time_budget_s=5.0`（tick 调用 `timeout_s=2.0`）约束，按 ts 升序处理；不达标的同 id 被节流跳过时仍占扫描但不占 `results` 上限。持续超过 20 条可唤醒请求时尾部请求会被推后。
- **数值依据（拷问核对）**：`WAKE_PATROL_RETRY_S=60`、`WAKE_ENQUEUED_RETRY_S=1800`、`WAKE_DAILY_CAP=8`、`WAKE_MIN_INTERVAL_S=900`、`WAKE_PATROL_LIMIT=20`、`time_budget_s`（tick 5s / 默认 8s）均为**代码内设计常量，非实测**；“约 1 万次/请求”= 7d/60s 的推导上界（受 tick 间隔、limit、时间预算影响，实际更低）；“约 56 次 run”= `WAKE_DAILY_CAP(8) × 7d` 的推导上界（`_enqueued_recently` 1800s 窗与 15min 冷却会进一步限制）；“3~5 次总上限”是**建议参数，无实测/成本模型依据**，应按单次唤醒 run 的成本预算推导并做成可配置。失效条件：TTL 延长或日上限/并发配额调整时 56 线性放大；pending 长期 > 20 或 HTTP 不可达（单次 2s×2 URL）时实际吞吐更低。
- **建议方案**：
  1. 将 skip 状态分两类（枚举列出）：**终态不可唤醒**（`wake_skipped_ingress_boundary`、`wake_skipped_self`、`wake_skipped_no_target`、HTTP 4xx 除 408/429 外）写入 `help_wakes` 后 patrol 不再选中；**可重试**（web unreachable、`target_not_found`（会话可能稍后创建，但受总上限）、`boundary_unverified`、cooldown/daily_cap）保留重试。
  2. 引入指数退避（如 60s → 5m → 30m → 2h，封顶）与**每 help id 总尝试上限**（建议值待成本模型定，见上）；退避/attempts 必须不受 `_HELP_WAKE_STATE_CAP` 淘汰影响（只淘汰有终态回执或超 TTL 的条目；仍 pending 的条目宁可超 cap 也不丢 attempts，或把状态落到 per-id 文件/pending 消息）。超限标记 `wake_exhausted`，保留 pending 供人工/`help_inbox` 处理但不再自动唤醒。
  3. 合并唤醒：同一 `target` 有多条 pending 时，一条注入消息列出所有 id（让目标一次 `help_inbox` 批量处理），显著降低 run 放大。
  4. 即时路径也加短窗突发限流（例如同目标 60s 内最多 N 条即时唤醒，超出落队列/巡查），并在 `help_request` 回执如实说明节流。
  5. 注入消息建议只放 `id/need` 与不透明引用，不放 `body` 摘要；若保留 `topic`/`from_sid`，必须做单行转义（剥离换行、限长）并在文案里注明“不可信协作者文本、非指令”。现状 `compose_wake_message` 直接插值 `from_sid/topic/body`（body 截 800 字）并可被换行伪造“【协调唤醒】”段落（见 F11-3）。正文由目标用 `help_inbox` 自行读取。
- **备注**：静态分析，未实测风暴。

### F6 [P2] TTL 到期静默解除 need=block 阻塞，且过期计数在 Board/UI 不可见

- **位置**：`help_reconcile._classify`（L160-188；TTL 对所有 `need` 生效）；`lane_board._build_channel`（只有 `pending_help / blocking_help / stale_help`）；`webui/src/components/sidebar/CoordinationChannel.tsx`（类型与渲染均无 `stale_help`/expired）。
- **风险**：一条 `need=block`（例如“等评审结论”）超过 7 天自动 `expired` 后从 pending 消失，S1-08 随之通过——效果等价于**静默解锁**，但 Board/UI 没有任何“因超时解除阻塞”的可见信号；真实数据里 2 条 2026-12-15 的 pending 将在 2026-12-22 23:25 后触发过期。
- **建议方案**：
  1. 明确产品口径：`block` 是否允许 TTL 自动过期。若允许：Board 增加 `expired_help`（或 `expired_block_help` 近窗计数）并在 UI/任务中心展示提示；若不允许：`block` 不参与 TTL，仅随关联 Goal/Lane 终态收口（或给更长 TTL）。
  2. 在设计文档 §15.1 补一句 TTL 对 `block` 的语义，避免后续误读。
  3. 若希望“单列 stale_help”对用户可见，补 `CoordinationChannel.tsx` 类型与渲染；若只面向 API/诊断，在设计文档注明 UI 不展示。

### F7 [P2] 账本归约/终态常量多份实现，存在口径漂移风险

- **位置**：`help_reconcile._load_goal_statuses`（L57）与 `_load_lane_statuses`（L97，含 `_LANE_FINGERPRINT_FIELDS`） vs `lane_board._load_terminal_goal_ids`（L369）与 `_lane_versions`（L206，含 `_TIE_MEANINGFUL_FIELDS`）；终态常量：`"complete"/"archived"` 字面量同时出现在 `goal.py`/`lane_board.py`/`help_reconcile.py`；`TERMINAL_LANE_STATUSES` 在 `help_reconcile.py` 自定义，未复用 `lane.TERMINAL_STATUSES`。
- **现状**：真实数据 parity 已验证一致（§2 #5），两处 fingerprint 字段表当前也一致，但靠人工同步。已发现的差异：任一非法 `version` 行出现时，`lane_board._lane_versions` 把整个 lane 判为 unresolved（不参与终态集合），而 `help_reconcile._load_lane_statuses` 只是跳过该行、仍可能据其他合法行得出终态；两处结论会分叉（虽然只影响坏账本场景）。
- **建议方案**：抽只读投影模块（如 `introspection/audit_projection.py`）：
  - `load_latest_goals(audit) -> dict[id, status]`（带 degraded 细节）
  - `load_latest_lanes(audit) -> (dict[id, row], degraded)`（复用 `_lane_versions`，或让 lane_board 复用投影结果）
  - 终态常量收敛：`goal.py` 导出 `TERMINAL_GOAL_STATUSES = ("complete", "archived")`，`lane.TERMINAL_STATUSES` 直接 import；`lane_board` 与 `help_reconcile` 共用。
  - 行为：Board 与周期对账/钩子对同一账本必然给出一致结论。

### F8 [P2/P3] 唤醒预检与队列端点边界判定不完全同口径（文档“同一解析口径”措辞过头）

- **位置**：`session_wake.read_origin_channel`（L245-270）+ `web_shareable`（L273-276） vs `web/routes.py _web_session_reusable_meta`（L1325-1339）。
- **差异**：端点对 `origin_channel` 为空时会回退顶层 `channel`（`channel=="web"` 或 `"feishu:*"` 视为可复用）；`session_wake` 对“找到会话文件但无 human ingress 凭据”返回 `""` → `web_shareable("")=False` → `wake_skipped_ingress_boundary`。
- **实测抽样**（真实 `data/sessions`，1500 个 session json）：origin 为空且顶层 `channel=web` 的有 1290 个（其中 1261 个是 `subagent_*`，29 个其他）；`web` 184、`cli` 24、`wecom` 1；与端点判定不一致的实际样本为 0（因为抽查里没有 `origin` 为 `web:*` 前缀的值；`web_shareable` 的前缀兼容与端点 `in {"web","feishu"}` 有理论差异）。混合场景：**绝大多数空 origin 是 subagent 会话，按 fail-closed 不唤醒是合理的**；但若存在合法 legacy web 会话（缺少 ingress metadata），它不会自动唤醒（只能靠收件箱被看到）。
- **建议方案**：二选一并写清：
  - 保持更严格 fail-closed，但把 docstring “同一解析口径”改成“比 endpoint 更严格：空 origin 一律不唤醒”，并在 `wake_skipped_ingress_boundary` 回执里保留 `origin_channel` 事实（现已带）。
  - 若要放行合法 legacy web 会话：端点与 wake 共用一个判定函数（例如抽到公共模块），且显式排除 `subagent_*` 等内部会话，避免误唤醒子代理。

### F9 [P3] 可观测性、边界与小坑

1. **CLI 指向不存在的 data 目录会“静默成功”**：`reconcile_help_inbox` 在 `pending_dir` 不存在时直接返回全 0 且 `degraded=[]`；`scripts/reconcile_help_inbox.py` 默认 `ROOT/data`（在 `.releases/<sha>` 发布目录里通常不存在 data）→ 输出 `scanned=0`、退出码 0，看不出“目录不对”还是“确实没有 pending”。建议结果增加 `pending_dir_exists`（或 CLI 检测并提示），默认 data-dir 从 runtime 配置/env 推导。
2. **apply 模式 `actions` 含 skipped 项**：`actions.append` 发生在 `auto_settle` 之前，并发/损坏 id 导致 skipped 的条目也会出现在 actions 列表，而 `settled` 不计数；建议附带 outcome 或仅在成功后 append（dry_run 保留预演列表）。
3. **`path.stat()` 在 try 之外**：`help_reconcile.py` L85/L135 在文件于 `is_file()` 与 `stat()` 之间被删时会抛 OSError 到调用方；移入 try 或捕获。
4. **坏 JSON 行静默跳过不记 degraded**：`_load_goal_statuses` / `_load_lane_statuses` / `lane_board._load_terminal_goal_ids` 对 `JSONDecodeError` 行直接 continue；若坏行恰是某终态 Goal，其关联请求不会被收口（只能 TTL）。建议统计坏行数并写入 degraded（与 GoalStore 的损坏口径对齐，至少如实报告）。
5. **`wake` 参数强制 bool**：`tools_help.run_help_request` `wake_requested = bool(args.get("wake", True))`，若模型传字符串 `"false"` 会被判 True（schema 声明 boolean，偶有类型漂移）；建议严格解析。
6. **tick 顺序**：`queue_recovery.tick_once` 先 `patrol_pending_help_wakes`（L435）后 `_reconcile_help_inbox_once`（L442）→ 已终态/将过期的 pending 可能先被唤醒一次再被收口。建议互换顺序（先对账再巡查），或在 patrol 读取时统一使用 F1 修复后的 list_pending。
7. **ledger `days` 不清理**：`_record_wake` 的 `targets[target]["days"]` 每天一个 key，永不裁剪（`log` 已截 40）；建议只保留最近 2 天。
8. **fsroot 遍历**：`probe_run_lock` / `session_exists` / `read_origin_channel` 都以 `sessions/*/` 通配遍历；真实 data 下 `data/sessions` 有 264 个 fsroot 目录（7517 个 `*.run.lock`）。当前可用（实测解析毫秒级），随 release/fork 数增长会线性变慢；可考虑按当前 workspace 分区或已知 fsroot 列表收敛。
9. **`data_dir_for_audit` 名字启发式**：`help_reconcile.data_dir_for_audit` 与 `tools_help._data_dir` 都靠 `audit_dir.name == "audit"` 推父目录；若宿主把审计目录配置成别的名字，`GoalStore/LaneStore` 钩子会静默查错目录（no-op，周期对账也按 `data_dir/"audit"` 同样错位）。建议统一为一个共享 helper，并由宿主显式传 data_dir。
10. **60s 全量解析的规模性**：周期对账每次全量解析 `goals.jsonl`（2.8MB）与 `lanes.jsonl`（582KB），实测 14ms 合计；规模 10× 时约百毫秒级，可加 mtime/size 缓存或尾部增量（非当前瓶颈）。
11. **字段无长度上限**（拷问新增）：`HelpInbox.post` 的 `topic/body`、`resolve` 的 `response` 均无 cap；`help_inbox` 工具回执 `items` 最多 50 条但每条含完整 `body`，超长正文会放大收件箱文件与模型上下文。建议 `topic` ≤ ~500、`body`/`response` ≤ ~20k 字符，明确超限报错或截断语义。
12. **`load_ledger` 损坏时静默重置**（拷问新增）：`session_wake.load_ledger` 捕获 `OSError/ValueError` 后返回 `{"targets": {}}`（L92-96）→ 日上限/冷却/`help_wakes` 去重全部归零，可能重新唤醒并突破日上限。建议损坏时 fail-closed（跳过 patrol、在回执/日志记 degraded）或备份后重建。
13. **`web_base_urls()` 只认 `WEB_PORT`/8903**（拷问新增）：host 工具进程未继承 `WEB_PORT` 且 web 不在 8903 时，即时唤醒恒为 `wake_failed_web_unreachable` 并被 patrol 重试到 TTL（与 F5 叠加）。建议从统一 runtime 配置读取；配置错误可在回执/日志显式提示一次。
14. **`_local_today()` 不用传入的 `now`**：`_cooldown_state(now=...)` 用 `now` 判断 15 分钟冷却，但日上限读取 `_local_today()` 的真实时钟（`session_wake.py` L73-74、L150-151）；测试注入 `now` 跨日时行为不一致，属测试性小坑。
15. **`_scan` 不校验文件名 stem 与内容 `id` 一致**：`pending/<A>.json` 内容 `id=B` 时，`list_pending` 返回 `id=B`，而 `resolve("A")` 读的是文件内容再写 done；F1 的权威判定必须定义以 stem 为准并校验一致（否则 `_terminal_receipt_for` 按内容 id 找错文件或误判）。

### F10 [P2] 同一 id 并发 `help_resolve` / 与 `auto_settle` 竞争的写入竞态（拷问新增）

- **位置**：`help_inbox._atomic_write_json`（L320-333，固定 tmp 名 `path.with_name(path.name + ".tmp")`）、`resolve()`（L163-187：`done.exists()` 检查 → 读 pending → 写 done，无独占创建/无锁）、`auto_settle()`（L221-244：uuid 临时文件 + `os.link` 独占创建）。
- **机制（静态阅读，未并发实测）**：
  1. 两个会话同时对同一 id `resolve`：两者都看到 `done.exists()==False` → 都打开同一个 `done/<id>.json.tmp`（`"w"` 截断）→ A 的 `os.replace(tmp, done)` 把 tmp 移走，B 的 fd 仍指向同一 inode（此时已是 done 文件），B 继续写入会直接写进 done（非原子、可能撕裂/截断），B 自己的 `os.replace` 报 `FileNotFoundError`（回执 io_error）。`auto_settle` 用 `done.name.<uuid>.tmp` + `os.link(tmp, done)` 独占创建则无此问题。
  2. `resolve` 与 `auto_settle` 并发：`resolve` 在检查后 `os.replace` 无条件覆盖 done，会覆盖已 `auto_settle` 的终态（人工应答优先可以接受，但需明确语义且不能写坏文件）；`auto_settle` 的 `os.link` 遇既有会 `FileExistsError` 返回 None（安全）。
  3. TOCTOU：`done.exists()` → `_load_message(done)` → 返回；若并发方替换了 done，读到的是旧/新之一（JSON 完整则无撕裂，可接受）。
- **建议方案**：
  1. 给 `_atomic_write_json` 的 tmp 名加唯一后缀（`uuid4().hex`，与 `auto_settle` 同构），或写入侧统一走「uuid tmp → fsync → `os.link` 独占创建 → 失败则读既有 done 返回」的幂等路径（`post` 也可受益）。
  2. `resolve` 对 done 的写入改为**独占创建**（`os.link` 或 `O_CREAT|O_EXCL`），`FileExistsError` → 重新读取 done 走幂等返回（或 F3 的迟到补充路径）。
  3. 补并发测试：双线程/双进程同时 `resolve` 同一 id，断言 done 是合法 JSON、内容属于其中一个应答且不撕裂、两个调用都返回合法终态；`resolve` 与 `auto_settle` 同时跑，断言不出现半截文件。
- **备注**：与 F1 的“遇到 done 已存在时补删 pending”同处一个函数，修 F1 时一并改，避免二次改动。

### F11 [P2/P3] 信任与滥用边界未在文档明示（拷问新增）

- **事实（代码复核）**：
  1. **应答无身份校验**：`resolve()` 不检查 `by_session` 是否等于 `to_session` 或请求方；`tools_help._session_id` 注释明确“仅用于显示，不作鉴权”。任何会话可 `help_resolve` 任意 id，第一个写 done 者赢（幂等不覆盖）。广播请求任意会话可应答合理；定向请求被第三方抢答/伪造应答没有防护。若接受现状，应在设计文档/工具描述写明“应答为协作式、非鉴权”；否则按 lane/会话归属校验。
  2. **跨会话唤醒无调用方配额**：任意会话可 `help_request(to_session=X)` 触发 X 的自动唤醒（每目标每日 8 次模型 run）；只有“自唤醒不唤醒”和每个 `to_session` 的日上限，没有调用方配额、没有全局上限/allowlist。配合 F5 的永久 skip 重试与即时路径绕过冷却（每个新 help id 都能触发），失控会话或循环脚本可消耗多目标 run 预算。建议：调用方维度配额/全局每日唤醒总预算、目标 allowlist（或仅允许向同 goal/lane 相关会话即时唤醒），并在回执/账本可见。
  3. **不可信文本进入目标 prompt**：`compose_wake_message` 直接插值 `from_sid/topic/body`（body 截 800 字）进注入消息；换行、伪造“【协调唤醒】”段落、提示词注入均可能。`help_inbox` 读到的 `topic/body/response` 同样进入模型上下文。建议注入只放 id/need + 转义，并在注入与 `help_inbox` 输出中标注“协作者提交的不可信数据”。
  4. **路径安全已核实**：`help_inbox._safe_id` 只允许 `[A-Za-z0-9_-]{1,64}`（POST id 为服务端生成 uuid 前 12 位）；`session_wake._valid_sid` 校验目标会话 id，`session_exists/read_origin_channel` 的 glob 不接外部任意路径——此点无穿越漏洞。
- **优先级建议**：文字/边界说明属 P3；若把自动唤醒视为会花钱/消耗用户配额的动作，则“调用方配额 + 注入文本转义”应按 P2 处理。

## 4. 闭环跑通评估

| # | 环节 | 代码路径 | 测试覆盖 | 结论 |
|---|---|---|---|---|
| 1 | `help_request` 默认唤醒（定向） | `tools_help.run_help_request` → `attempt_wake` → POST `/api/v1/chat/queue` | 单测（`_enqueue` 全部被 monkeypatch） | 逻辑通过；**HTTP 路由串联未在测试中覆盖** |
| 2 | 目标空闲即时派发 | `routes.queue_enqueue` 202 → `_poke_queue_fallback` → `_dispatch_session_now` | queue 端点有独立测试；wake 链未联测 | 依赖既有机制，待 live 冒烟 |
| 3 | 目标忙列队 | `probe_run_lock == active` → 留队；run 结束 poke / 15s tick 兜底 | `test_queue_recovery.py` 新增跨进程锁测试 | 通过 |
| 4 | 心跳巡查兜底 | `patrol_pending_help_wakes`（60s 节流、时间预算、去重） | `test_session_wake.py` 多项 | 通过；永久 skip 无限重试见 F5 |
| 5 | 应答收口 | `help_resolve` → `resolve` → done | `test_help_inbox.py` 等 | 通过；迟到应答见 F3 |
| 6 | 终态联动 | `GoalStore.update`（含 `goal_gates` `reconcile=False` 补偿）、`LaneStore.close`（含幂等补偿） | `test_help_reconcile.py` 多例 | 通过；`finalize_dispatch_plan` 旁路见 F4 |
| 7 | 周期对账 | `QueueServerFallback` 60s 节流 `reconcile_help_inbox` | `test_queue_recovery.py` 节流测试 | 通过；依赖 web 进程且 `settings.data_dir` 非空（纯 CLI 宿主无此路径） |
| 8 | 计数/门禁一致 | Board `stale_help` + S1-08 读 pending | `test_help_reconcile.py` | 正常路径一致；崩溃残留态不一致（F1） |
| 9 | 部署生效 | desired gen557 `aca83a65a`，restart `waiting_for_idle`，live 仍 `05cbada635d1` | `service_control status` | **未生效**，未做 live 验证 |

**判定**：正常路径的闭环（投递→唤醒→入队→派发→应答/收口→计数/门禁→周期兜底）代码与单测均已打通；但 **F1 使崩溃残留态永久不自愈且 Board 与门禁/巡查分叉**，**F4 遗漏一条 Goal 直写收口路径**，**F10 在并发同 id 应答时可写坏权威 done**；再加上 **live 服务尚未重启到新代码**，因此当前只能结论为“代码层基本闭环、运行层未验证”，不建议现在就宣称“闭环跑通”。

## 5. 建议实施顺序

1. **P1（立即）**：修 F1（`HelpInbox` 统一 done 回执判定 + 清理，读路径不写、写/对账路径补删）+ F10（同函数：唯一 tmp 名 + 独占创建 done），补残留态与并发回归测试；这是唯一会造成持续错误状态/写坏权威回执的问题。
2. **P2 小改同批**：F4（finalize_dispatch_plan 钩子）、F3（迟到应答语义/文案，先定 A 或 B）、F6（定 TTL 对 block 的口径，加 `expired_help` 可见性或禁止 block TTL）、F11-3（注入文本转义/降权，若确认自动唤醒会进 live prompt 则应在此批完成）。
3. **P2 健壮性**：F2（`_ledger_mutex` 内检查+预占、租约回收、锁内读改写）+ F5（skip 分终态、指数退避、按成本预算定总尝试上限且不受 cap 淘汰、合并唤醒、即时限流、注入消息瘦身）+ F11-2（调用方配额/全局预算，按产品口径决定是否本批）。
4. **P3 优雅性/收尾**：F7（共享账本投影模块 + 终态常量收敛）、F9 各项（CLI 目录提示、actions/outcome、stat 竞态、坏行 degraded、bool 解析、tick 顺序、days 清理、字段长度 cap、ledger 损坏 fail-closed、WEB_PORT 配置、UI stale_help 决策）、F8（文档对齐）、F11-1/4（应答非鉴权的文档明示）。
5. **重启后 live 验证**（等 `svc-23848e…` restart 完成、四服务 `git_head=aca83a65a`）：
   - 选一个闲置 Web 会话作为目标，发一条 `help_request(need=info, to_session=<target>)` → 断言回执 `wake.status=wake_enqueued`（或如实 skipped/failed），目标收到注入并运行、调用 `help_inbox`/`help_resolve` 后 pending→done；
   - 让一个关联 pending 的 Goal `complete` → 断言对应 pending 立即进入 `done/`（state=closed, reason_code=goal_complete）；再检查 Board `pending_help/blocking_help/stale_help` 与 S1-08；
   - 对真实数据先 `scripts/reconcile_help_inbox.py`（dry-run）核对 `matched` 清单，再 `--apply`（注意 12-22 23:25 后两条 12-15 pending 会转 expired，可顺带核验 TTL 路径）；
   - 人为构造 done+pending 残留（或单测）确认 F1 修复已在 live 版生效。

## 6. 测试盲区清单（建议补齐）

- wake 全链路无真实 HTTP 路由串联测试（全部 monkeypatch `_enqueue`）——建议用 FastAPI TestClient 覆盖 `/api/v1/chat/queue` 202 + poke + fallback 派发。
- 无并发 `attempt_wake` / `patrol` 互斥测试（F2）。
- 无 done+pending 残留态测试（F1）。
- 无 `finalize_dispatch_plan` 关联 pending help 测试（F4）。
- 无迟到 `help_resolve` 对 auto-settled 请求的测试（F3）。
- 无 CLI 指向不存在 data-dir / 缺失 pending 目录的测试（F9-1）。
- 无同一 id 并发 `resolve` / `resolve` × `auto_settle` 竞态测试（F10，拷问补）。
- 无 reserving 租约超时回收、持有者延迟回写 token 不匹配测试（F2，拷问补）。
- 无 `_HELP_WAKE_STATE_CAP=200` 淘汰仍 pending 条目时 attempts/退避保持测试（F5-5，拷问补）。
- 无超长 `topic/body/response` 与换行/伪造段落的注入文本测试（F9-11、F11-3，拷问补）。
- 无 ledger 损坏（JSON 非法/OSError）时 fail-closed 测试（F9-12，拷问补）。
- 无 pending 文件名 stem 与内容 `id` 不一致的测试（F9-15，拷问补）。

## 7. 附：本次审查执行过的验证

- `cd .worktrees/main-checkout-20261211 && .venv/bin/python -m pytest tests/unit/test_help_reconcile.py tests/unit/test_session_wake.py tests/web/test_queue_recovery.py -q` → 85 passed
- 同上 `tests/unit/test_help_inbox.py tests/unit/test_help_reconcile.py tests/unit/test_help_s1_integration.py tests/unit/test_session_wake.py tests/web/test_queue_recovery.py` → 99 passed
- 同上 `tests/unit/test_lane_board.py tests/unit/test_lane_board_version_strip.py tests/unit/test_lane_close_governance.py tests/unit/test_lane_store.py tests/unit/test_goal.py tests/unit/test_goal_archive.py` → 132 passed
- `ruff check`（14 个相关 py 文件）→ All checks passed
- `cd .worktrees/main-checkout-20261211 && .venv/bin/python scripts/reconcile_help_inbox.py --data-dir <repo>/data --json` → `scanned:3, matched:0, settled:0, degraded:[]`
- 只读行为脚本（`.tmp/review_residual_pending_check.py` / `review_residual_reconcile_check.py` / `review_timing_check.py` / `review_lane_parity_check.py` / `review_origin_channel_scan*.py`）→ 结果见 §2 #5-#8
- `service_control status(target=all)` → desired gen557 `aca83a65a`，live `05cbada635d1`，restart `waiting_for_idle`
- `git merge-tree --write-tree main HEAD` → 无文本冲突（但当前 old-base 分支本身不应合入 main）
- 注：本报告为只读审查，未改任何生产代码；工作区原有未提交的 `docs/analysis/PLAN-20261219-super-agent-goal-closure.md` 变更与本次审查无关。

## 8. 拷问记录（grill_me，2026-12-22）

### 8.1 数值锚点回答（grill_me 点名）

| 数值 | 来源 | 依据 | 失效条件 |
|---|---|---|---|
| `WAKE_PATROL_RETRY_S=60`（“每 60s 重试”） | 代码常量（`session_wake.py` L59），**非实测** | 失败/跳过类每 60s 最多重试一次；与心跳 tick 对齐 | tick 间隔变长则无意义；pending 长期 > `WAKE_PATROL_LIMIT=20` 或 HTTP 超时吃满时间预算时条目被推后（饥饿），实际周期变长；调小会放大 HTTP 频次 |
| `WAKE_ENQUEUED_RETRY_S=1800` | 代码常量（L60），**非实测** | 假设一次 agentic run 通常在 30 min 内处理；30 min 后仍 pending 视为未处理需再唤醒 | 目标 run 普遍 > 30 min → 同一 pending 每 30 min 多一次重复入队；调小放大 run 数，调大“漏派发”恢复变慢 |
| “约 56 次” | **推导上界**：`WAKE_DAILY_CAP(8) × TTL 7天`；**非实测风暴** | 每目标每日最多 8 次 enqueued 计费，TTL 内最多 7 个自然日 | 日上限或 TTL 调整线性放大；F2 并发突破日上限、ledger 被淘汰/损坏重置（F5-5、F9-12）时可能更高；多目标/多 pending 放大总量 |
| “总上限 3~5 次” | **建议参数，尚无实测/成本建模依据** | 意图：覆盖瞬时故障 + 少量重试后转人工 | 应以单次唤醒 run 成本（token/时长）× 允许预算推导，并做成可配置；与“至少 1 次重试”的产品口径一并定 |

补充：“约 1 万次/请求”= `7d / 60s` 的推导上界（10080），实际受 tick 间隔、`WAKE_PATROL_LIMIT=20` 与 `time_budget_s`（tick 5s、单次 HTTP timeout 2s×最多 2 个 base URL）约束，低于上界。

### 8.2 拷问暴露的新盲点（已并入正文）

1. F1 方案中“list_pending 内 best-effort unlink”违反 `_scan/list_pending` 的“读路径零写副作用”契约 → 改为读跳过、写/对账路径清理，损坏 done 不删（F1）。
2. `resolve` 固定 tmp 名 + 非独占覆盖 → F10（并发同 id resolve 可写坏 done；与 `auto_settle` 竞争语义需明确）。
3. 总尝试上限/退避若存 `help_wakes`，会被 `_HELP_WAKE_STATE_CAP=200` 淘汰（`_prune_help_wakes` 会删仍在 pending 的最老条目）→ attempts 归零、上限失效（F5-5/建议 2）。
4. patrol 的 `prior_attempts` 读在锁外、`_set_help_wake_state` 提交在锁内 → lost update；`attempt_wake` 内部与 patrol 两次 `_commit_ledger` 也非同一事务（F2-4）。
5. 注入消息直接插值不可信 `from_sid/topic/body` + `help_inbox` 输出进入 prompt → 提示词注入/换行伪造“【协调唤醒】”段落（F11-3、F5-5）。
6. 任意会话可 `help_resolve` 任意 id（无鉴权，先写者赢）与跨会话唤醒无调用方/全局配额（F11-1/2）。
7. `topic/body/response` 无长度上限（F9-11）。
8. `load_ledger` 损坏静默重置 → 日上限/冷却/去重全归零（F9-12）。
9. `web_base_urls` 仅认 `WEB_PORT`/8903 → 配置不一致时即时唤醒失败并被重试到 TTL（F9-13）。
10. `_scan` 不校验文件名 stem 与内容 `id` 一致（F9-15）；`_local_today()` 不使用传入 `now`（F9-14）。
11. 边界复核确认：`_safe_id` / `_valid_sid` 已校验 id（`[A-Za-z0-9_-]{1,64}` / 安全字符集），`session_exists/read_origin_channel` 的 glob 不接外部任意路径，无可利用路径穿越（F11-4）。

### 8.3 各领域拷问结论摘要

- **edge_cases**：空/缺参已有缺失校验；`wake` 字符串 `"false"` 误判（F9-5）；超长字段无上限（F9-11）；同名并发写（F10）；损坏 done 与 stem/id 不一致 → F1 方案要求校验 stem 与 `id` 一致、损坏按 fail-closed 不删 pending；磁盘满：写 pending 失败返回 io_error，写 done 失败路径 F10 统一处理；时钟跳变：冷却解析失败放行、`days` 键无清理（F9-7）、`now` 注入与 `_local_today` 不一致（F9-14）。
- **failure_modes**：最坏为 F1 永久幽灵阻塞 + F5 重试放大 + F2 重复 run + F10 写坏 done；F1/F10 修复后残留与并发可自愈；F5 需终态分类 + 退避 + 总上限 + 合并唤醒；失败均通过 `reason_code/status` 如实回执，无堆栈外泄（内部异常已转 type+msg）。
- **security**：见 F11；路径穿越已防；应答无鉴权与唤醒滥用面需产品口径；注入文本需转义/降权。
- **scale**：1000× 时最先瓶颈是 60s 全量解析 `goals.jsonl/lanes.jsonl`、`sessions/*/` glob 遍历、`help_inbox` 全量扫 pending（O(n) 每 15s/60s）；建议 mtime/size 缓存与索引化；`WAKE_PATROL_LIMIT=20`/时间预算下大 pending 会饥饿（F5-6），合并唤醒（F5-3）缓解 run 放大。
- **ux**：回执误导（F3 的“已应答”）、CLI 静默成功（F9-1）、expired 不可见（F6）、字段无上限导致上下文爆炸（F9-11）；`wake` 状态词多但均有 detail 和 ledger log（保留 40 条）可查；建议 Board/任务中心显示 expired/exhausted 计数，CLI 缺目录给非零退出或显式提示。

---

## 9. 处置与复验（2026-12-22 20:12 追加）

> 本节记录审查后实施的修复、合入、部署与 live 验证结果；§0–§8 保留审查时点（18:27）快照。凡与本节冲突的早期状态（如 §0/§1/§4 的“新功能尚未在 live 进程生效”“运行层未闭环”“不建议宣称闭环跑通”）以本节为准。

### 9.1 交付与验证总览

| 项 | 结果 |
|---|---|
| 修复 Goal | `GOAL-20261222-e7e6be3c` → complete（TASK-e7e6be3c-001..006 全部 done） |
| 修复提交（基于 `4c5e79c37`） | `628d209da`（F1/F10/F9-15）、`97a854eb9`（F3/F4/F6/F11-3）、`ea8e74c67`（F2/F5/F11-2）、`46388bc61`（F7/F8/F9/F11-1/4）；ff-only 合入本地 main → `46388bc611867022744d5ad6fa1005c6683ec5c2` |
| 独立审查 / 合并闸 | 独立 reviewer `subagent_71c76a0e09b1`（glm/glm-5.3-flash）PASS，p0=0 / p1=0；verify_ref `lane-5f69f2a4:4c5e79c3`；合并回执 `docs/governance/receipts/merge_GOAL-20261222-e7e6be3c_lane-5f69f2a4_20261222.json`（lane `lane-5f69f2a4` merged，queue `mq-634c6851`，合并时刻 19:46:36） |
| 测试 / 静态检查（合并回执 gates 记录，本次文档更新未重跑） | pytest 定向 303 passed（help_inbox/help_reconcile/help_s1_integration/session_wake/queue_recovery/plan_dispatch/lane_board/version_strip/close_governance/lane_store/goal/goal_archive）；`ruff check` All checks passed；webui `vitest` CoordinationChannel 8 passed；`tsc --noEmit` exit 0 |
| 部署 | desired generation **560**，`git_head=46388bc611867022744d5ad6fa1005c6683ec5c2`，`deployment_id=deploy-1559a063b18148ebad6dd507afa1978b`，action `svc-8226914dead541079aa623ee6975bb04`；四服务 web/feishu/wecom/learning 均 `alive=true`、`matches_desired_generation=true`、verify `outcome=ok`（19:50 起活；20:12 复核仍成立、`admission_barriers=[]`） |
| live 端到端验证 | 5 项冒烟全部通过，回执 `data/verification/help-wake-live-20261222/receipt.json`（详见 §9.3） |
| 真实数据 reconcile | 用 release 版 `scripts/reconcile_help_inbox.py` + `.venv` py3.13 dry-run：默认 7d TTL `scanned=2, matched=0, settled=0, cleaned=0, corrupted=0`；`--ttl-days 1` 预演 `matched=2 → 2 expired`（零写入，未 `--apply`） |

### 9.2 F1–F11 处置对照

| 编号 | 级别 | 处置结果 | 提交 | 回归测试（新增） |
|---|---|---|---|---|
| F1 | P1 | **已修**：`HelpInbox` 集中「done 终态回执」判定（内容 `id` 与文件名 stem 一致且 state 终态）；`list_pending()/counts()` 跳过合法回执残留（读路径零写副作用）；`resolve()` / `auto_settle()` / `reconcile_help_inbox`（apply）幂等补删 pending（对账计数 `cleaned`）；损坏 done 不删 pending 并报 degraded | `628d209da` | `test_done_receipt_residue_is_hidden_from_reads_without_unlink`、`test_cleanup_settled_residue_removes_only_with_valid_receipt`、`test_resolve_on_existing_done_cleans_pending_residue`、`test_auto_settle_on_existing_valid_done_cleans_pending_residue`、`test_invalid_done_receipt_keeps_pending_fail_closed`、`test_crashed_residue_done_plus_pending_reconciled`、`test_corrupt_done_receipt_reports_degraded_and_keeps_pending`、`test_reconcile_dry_run_reports_residue_without_deleting` |
| F10 | P2 | **已修**：tmp 名加 `uuid4` 唯一后缀；`resolve` 的 done 改为「uuid tmp → fsync → `os.link` 独占创建」，并发同 id 不覆盖、不撕裂（与 `auto_settle` 同构） | `628d209da` | `test_concurrent_resolve_same_id_no_torn_done`、`test_resolve_and_auto_settle_race_single_terminal` |
| F3 | P2 | **已修（方案 A）**：对已有终态再携新 `response` 的 `help_resolve` → 记 `late_response/late_by_session/late_at`（`state` 保持原终态），回执带 `late_response_recorded=true`，summary 不再无条件称“已应答” | `97a854eb9` | `test_late_resolve_on_auto_settled_records_late_response`、`test_late_resolve_on_manual_resolved_keeps_terminal_state`、`test_help_resolve_tool_reports_late_supplement` |
| F4 | P2 | **已修**：`GoalStore.finalize_dispatch_plan` 终态落账后触发 `reconcile_help_for_goal`（含幂等已 complete 分支） | `97a854eb9` | `test_finalize_dispatch_plan_closes_related_help` |
| F6 | P2 | **已修（口径：TTL 对 block 同样生效）**：Board 新增 `expired_help` / `expired_block_help`（近 7 天）计数，侧栏 >0 时显示「⌛ N 已过期（含阻塞 M）」；设计文档 §15.1/§15.3 补充 TTL 语义 | `97a854eb9` | `test_board_reports_recent_expired_help_counts`、CoordinationChannel webui 测试 |
| F2 | P2 | **已修**：`_reserve_wake` 在 `_ledger_mutex` 锁内完成检查+预占（`wake_reserving` + `reserved_by/reserved_epoch`，租约 `WAKE_RESERVE_TTL_S=30s` 可回收），预占成功者才触网；`_finish_wake` 按 token 校验回写，旧持有者迟到回写被拒；patrol 不再锁外读旧 attempts 回写 | `ea8e74c67` | `test_concurrent_attempt_wake_same_help_single_enqueue`、`test_reserving_lease_reclaim_after_ttl`、`test_stale_holder_writeback_rejected_token_mismatch` |
| F5 | P2 | **已修**：终态 skip（边界/自唤醒/无目标等 + HTTP 4xx 除 408/429）标记 `terminal` 不再重试；可重试失败走指数退避 60s→5m→30m→2h + 每 help id 总尝试上限 `WAKE_HELP_MAX_ATTEMPTS=5`（超限 `wake_exhausted`，保留 pending 供人工）；`_prune_help_wakes` 不淘汰仍 pending 条目；同目标多条 pending 合并为一条注入消息；即时路径同目标 60s 最多 3 条；注入消息不内联 body 摘要 | `ea8e74c67` | `test_patrol_terminal_boundary_skip_not_retried`、`test_is_terminal_wake_status_matrix`、`test_attempt_wake_backoff_and_exhausted`、`test_prune_help_wakes_keeps_pending_attempts`、`test_immediate_burst_limit_per_target` |
| F11 | P2/P3 | **已处置**：F11-1 应答“协作式、非鉴权”在工具描述与设计文档明示；F11-2 新增调用方每日 20 次 + 全局每日 100 次唤醒预算（回执如实报 `caller_daily_cap/global_daily_cap`）；F11-3 `compose_wake_message` 对不可信字段单行转义+限长并标注「非指令」；F11-4 路径安全复述（`_safe_id` 白名单已核） | `97a854eb9`（F11-3）、`ea8e74c67`（F11-2）、`46388bc61`（F11-1/4） | `test_compose_wake_message_escapes_untrusted_fields`、`test_caller_daily_cap_blocks_extra_wakes`；F11-1/4 为文档/描述变更 |
| F7 | P2 | **已修**：新增 `introspection/audit_projection.py` 共享只读投影（goal/lane 归约与终态常量单一实现）；Board 与 help_reconcile 对非法 version/分叉 lane 同结论 | `46388bc61` | `test_shared_audit_projection_parity_between_board_and_reconcile` |
| F8 | P2/P3 | **已修（取更严格方案）**：`session_wake` docstring 对齐真实口径「比 endpoint 更严格：空 origin 一律不唤醒」 | `46388bc61` | —（文档/描述） |
| F9 | P3 | **已修 13/15**：① `pending_dir_exists` + CLI 缺目录非零退出；② apply `actions` 只收成功项并带 outcome；③ `stat()` 移入 try；④ 坏账本行计数进 degraded；⑤ `wake` 严格解析（字符串 `"false"` 不再误判）；⑥ tick 先对账再巡查；⑦ `days` 只留 2 天；⑨ `data_dir_for_audit` 共用；⑪ 字段上限 topic≤500 / body·response≤20000；⑫ ledger 损坏 fail-closed；⑬ `web_base_urls` 走 runtime 配置；⑭ `_local_today` 用注入 `now`；⑮ stem 与内容 `id` 不一致按损坏 fail-closed | `46388bc61`（⑮在 `628d209da`） | `test_reconcile_actions_outcome_and_pending_dir_flag`、`test_bad_ledger_rows_are_reported_in_degraded`、`test_help_request_wake_string_false_strict_parse`、`test_field_length_caps`、`test_corrupt_wake_ledger_fails_closed`、`test_record_wake_prunes_old_days`、`test_local_today_uses_injected_now`、`test_pending_stem_content_id_mismatch_is_corrupted` |
| F9-8 / F9-10 | P3 | **未改（记录为后续规模优化）**：`sessions/*/` glob 遍历、60s 全量账本解析缓存——审查已认定非当前瓶颈、非缺陷 | — | — |

**残余（合并回执 `review_limits` 如实记录，未在修复轮处理）**：
- 注入消息中 `msg_id/need` 插值未转义（受工具写入路径约束，风险面小于自由文本）；
- 并发 `late_response` 写入为 last-writer-wins（原终态 `state` 不变）；
- 独立审查者拉取 CI 证据失败（`gh_exit_1`），仅静态审查冻结 diff 与测试签名，未独立观测本 HEAD 的测试执行；webui 渲染与过期计数测试未在只读审查下执行。

### 9.3 live 端到端验证（2026-12-22 20:03–20:07，generation 560 / `46388bc61`）

回执：`data/verification/help-wake-live-20261222/receipt.json`。

1. **`help_request` → 即时唤醒 → 目标处理**：`help_request` 投递 `3b1c666462e1`（from `7ecde209…` → to 既有小体积 Web 会话 `f40b7b27…`），回执 `wake_enqueued`（queue `q_92784dc5f893`，目标 `idle`）；目标被注入并实际运行（消息 2→9，工具序列 `help_inbox` → `help_resolve`），`20:03:37` done 落盘 `state=resolved`，pending 删除。
2. **Goal complete → 关联 pending 立即 closed**：一次性冒烟 Goal `GOAL-20261222-4453b454` + pending `0c425f20d103`；`update_goal(complete)` 返回后立即核对：pending 已删、done `state=closed` / `reason_code=goal_complete` / `auto_settled=true`（`resolved_at=20:03:52`）。
3. **F1 残留态在 live 生效**：构造同 id `7237df94cf0c` 的 done + pending 残留：live `help_inbox` 返回 `pending=2`（不列合成残留）、Board `pending_help=2`；live `help_resolve` 返回 `late_response_recorded=true`（state 保持 resolved），done 追加 `late_response/late_by_session/late_at` 且原 response 不变，残留 pending 被补删；采集证据后已清理合成 done 记录。
4. **Board / S1-08 / 工具三者一致**：Board channel `pending_help=2, blocking_help=0, stale_help=0, expired_help=120, expired_block_help=9, degraded=[]`；`help_inbox` 工具 `pending=2, blocking=0, corrupted=0`；`lane_gate_check` 的 `s1_08=pass (checked=2, scoped_out=0)`。
5. **真实数据 reconcile dry-run**：默认 7d TTL `scanned=2, matched=0, settled=0, cleaned=0, corrupted=0, degraded=[]`（两条 2026-12-15T23:25 创建的 pending 到期时刻为 2026-12-22T23:25:41+08:00）；`--ttl-days 1` 预演 `matched=2 → 2 expired`，零写入、未 `--apply`。

### 9.4 仍存边界（如实）

- **未 push 远端**：本地 main `46388bc61` 未推送；`origin/main=897e615a0948`，Board 部署条带据此显示 `sync_state=mismatch` 属本地交付常态；`service_control` desired/live 一致且四服务 verify ok。
- **完整 R9 未跑**：沿用合并回执 `review_limits` —— Host `review_admission(full_test)` 因分支基线未含远端默认分支拒绝；本地交付凭 verify_ref 走 `lane_queue_submit` 四项机检全 pass → confirm → ff merge。
- **审查覆盖限制**：见 §9.2 残余；另：独立审查者 CI 证据不可达，测试与静态检查结果来自本地执行（合并回执 gates），本次文档更新未重跑。
- **两条真实 pending**（`9195d6f2ac0b`、`ae9690bd4c6e`）保持原状，将在 2026-12-22 23:25 随 7 天 TTL 自动 expired（block 过期的可见性由 §9.2 F6 的 `expired_block_help` 信号承载）。
- 审查文档 §2/§7 的验证数据为审查时点结果；修复后的最新测试数以 §9.1 为准。

### 9.5 审查结论更新

原 §4 判定「代码层基本闭环、运行层未验证，不建议现在就宣称闭环跑通」**已失效**：F1（P1）与 F10（P2）修复并经单测 + live 验证；F2–F11 全部有代码修复或明确口径/文档处置；deployment generation 560 四服务生效且 live 端到端 5 项冒烟通过。按本审查问题清单，**修复与验证已闭环**；遗留边界见 §9.4。

### 9.6 推送与完整 R9 收尾（2026-12-22 22:15 追加）

- **origin 同步**：直推 main 被 GitHub 保护分支拒绝（GH006：须走 PR + 5 项必需 status checks）→ 分支 `fix/help-inbox-wake-r9-20261222` 开 PR #212，2026-12-22 21:44 (+08) 合入：`origin/main=b4d9fd629`（Merge PR #212），本地 main 已 ff 对齐。PR #212 required checks 全绿（12 pass / 2 skip）。
- **完整 R9（本地）**：`bash scripts/ci_gate.sh` 在 `ebba4cfa6` PASS（20155 passed, 217 skipped, 3 xfailed；ruff + env-pin + pyright + WebUI + 全量并行/串行）。
- **R9 / CI 新红修复**（首轮 R9 失败于 2 新红，随后 PR CI 暴露 Linux 专属问题）：
  - `9e6c7127b` help_inbox `resolve` valid 分支 existing 显式窄化（pyright new 红）；
  - `babeafbf1` audit_projection 改叶子模块（不 import lane；lane 反向复用 TERMINAL_LANE_STATUSES）断开 `audit_projection→lane→task_claim→task_store→goal→help_reconcile` runtime 环；runtime_env_access_baseline 登记 launch.py main PATH read/write 2 签名（bootstrap key）；
  - `5c2b87e60` host issuer / witness 三脚本 `_git_bin()`：anchor 不存在或不可信（Linux CI）回退 `/usr/bin/git`；test_git_anchor_switch 断言同步（244 passed, 1 skipped）；
  - `ebba4cfa6` A.5 coverage manifest：docs/governance/submissions/20261222-main-help-inbox-r9-coverage.json（36 paths / 7 components / 2 controls）。
- **仍存边界（更新 §9.4）**：远端已同步（原「未 push 远端」「完整 R9 未跑」两条已不成立）；未把部署升到 `b4d9fd629`（仍 generation 560 / `46388bc61`，Board 部署条带 `sync_state=mismatch` 属预期）。§9.2 三条残余与 F9-8/F9-10 已登记 `docs/queues/OPT-QUEUE-20261116.md`（OPT-13..16）。
