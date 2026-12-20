# Goal 状态机 blocked → archived 归档出口 设计 v1

- 文档类型：design（需求 → 实现 → 验收）
- 日期：2026-12-20
- 状态：**设计稿（随本 lane 实现）**
- 关联 Goal：`GOAL-20261220-96cfffd2`（Owner 2026-12-20 批示立项）/ `TASK-96cfffd2-001`
- 上游依据：`docs/analysis/PLAN-20261219-super-agent-goal-closure.md` §2.3-7、§3.4（4 个 blocked Goal 无法归档/关闭 → 另立项产品能力变更，不得夹带进 2026-12-19 收口迁移）
- 关联规则：RULE-AI-01（事实/完成诚实）、RULE-AI-24（防退化）、RULE-AI-28（独立审查）、RULE-AI-30（fail-closed）、RULE-AI-35（应拦输入实测）
- 事实基线：`main@8c98f81c6`（本设计对 `goal.py` / `goal_gates.py` / `tools_goal.py` / `task_center_projection.py` / `task_store.py` 的只读复核）
- 非目标声明：本变更**不修改**任何既有 blocked Goal 记录（另按批准后的路径执行）；**不改** active→complete 既有门禁语义；**不放宽**签发。

---

## 0. 结论摘要

1. 新增一个 terminal 状态 **`archived`**（中文「已归档」），**唯一入口是 `blocked → archived`**，必须带非空 `archive_reason`；`archived` 只表示「结束跟踪，不表示交付成功」。
2. 状态机其余部分**原样不动**：`active → complete`（照旧走任务图/终局证据/spec 归档/REQ 覆盖四道门）、`active → blocked`（照旧要 reason）、终态同状态幂等。`active → archived`、`complete → archived`、`blocked → complete`、`archived → 非 archived` 一律确定性拒绝（同状态幂等）。
3. 归档**不走** complete 证据门（`goal_gates.complete_gate`）、spec 归档门、REQ 覆盖门——它不书写"完成"；只走 `goal_gates.archive_gate`（当前必须 blocked + 非空 reason）与既有写权限门（owner session / 期望版本 CAS）。
4. 账本格式：`Goal` 记录新增 `archived_at` / `archive_reason` 两个可选字段（旧记录零行为变化，读取端对缺字段按空值处理）；不引入第二套持久化，不删 checkpoints / blocked_reason。
5. 消费者同步：任务中心状态过滤与 UI 显示「已归档」；跨 Goal 依赖把 archived 视同 blocked 上游（aborted，不等待）；cognitive/history 的 goal 终态墓碑包含 archived；autonomy mandate 对 archived 做幂等 reconcile；restart guard 把 archived 视同已关闭（deny）。
6. 存量 4 个 blocked Goal 的迁移**不在本变更执行**：设计只给路径（owner 会话 `update_goal(status=archived, reason=<依据>)`，或 Owner 明示授权的一次性受管迁移），且要求先在 checkpoint/回执里写清归档依据。

---

## 1. 问题与目标

### 1.1 现状事实（main@8c98f81c6 只读核对）

| 事实 | 位置 |
|---|---|
| `GOAL_STATUSES = ("active", "complete", "blocked")` | `src/llm_loop/introspection/goal.py:35` |
| `Goal` 记录字段只含 `status` / `blocked_reason` / `completed_at` 等，无归档字段 | `goal.py:67-90` |
| `GoalStore.update()` 仅接受 `complete` / `blocked`；`current != "active"` 且 `current != status` 时抛 `Goal 终态不可逆: {current} → {status}` | `goal.py:383-460`（`392-425` 为判定/迁移核心） |
| `update_goal` 工具状态枚举 `["complete", "blocked"]` | `src/llm_loop/introspection/tools_goal.py:149`、`615` |
| `complete_gate` 四道门（任务图收口 / evidence verified / 零 done 自报 evidence_refs / REQ 覆盖） | `src/llm_loop/introspection/goal_gates.py:14-103`、`106-159` |
| 任务中心状态过滤集合 `{"all","active","blocked","complete","aborted","paused"}` | `src/llm_loop/introspection/task_center_projection.py:135` |
| 跨 Goal 依赖：上游 `blocked`/`cancelled` → aborted；`complete` → satisfied；其它 → waiting | `src/llm_loop/introspection/task_store.py:573-616` |
| goal 终态（complete/blocked）→ 语义状态重建返回 None / 写 tombstone | `src/llm_loop/cognitive/state.py:348-353`、`src/llm_loop/core/history.py:566-579` |
| autonomy mandate 在 goal 终态时 reconcile（complete → completed；blocked → blocked） | `src/llm_loop/core/autonomy_ledger.py:355-372` |
| 重启守卫 `goal_status == "complete"` 或全任务终态 → deny；`_recheck_completed` 只认 complete | `src/llm_loop/feishu/restart_guard.py:187-198`、`402-419` |
| UI 状态标签表与筛选按钮（active/blocked/complete/all） | `webui/src/components/tasks/GoalProgress.tsx:13`、`109`、`116` |

结果：`blocked` 是「终点站」——既不能改写成 `complete`（终态不可逆，且不应伪称完成），也不能归档/关闭；`task_*` 又要求 goal 为 active。这正是 2026-12-19 收口方案里 4 个 blocked Goal 无法结案的直接原因。

### 1.2 目标（可验收）

- R1：`blocked → archived` 合法，动作幂等、可审计（`archived_at` + `archive_reason`），且 `blocked_reason`、checkpoints 原样保留。
- R2：未授权迁移确定性拒绝并被实测：`active → archived`、`complete → archived`、`blocked → complete`、`archived → complete/blocked`、`archived → archived`（幂等成功）、空 reason 归档。
- R3：`active → complete` 的既有门禁语义**零变化**（`complete_gate` / spec 归档门 / REQ 门不动）。
- R4：消费者不漂移：任务中心（投影 + API + UI）能筛/显示 archived；跨 Goal 依赖把 archived 识别为「上游已中止」；终态墓碑/语义状态/autonomy/restart guard 覆盖 archived。
- R5：兼容 & 回滚：旧记录零改动；旧代码只读 archived 记录不崩溃（不识别但可见）；回滚只回滚代码，不回写账本。
- R6：不修改任何既有 blocked 记录（本变更只提供路径）。

### 1.3 非目标

- 不改 `blocked` 语义、不把 blocked 改写成 complete、不放宽 evidence/task 门。
- 不提供「重新打开 archived/blocked」通道（重开是另一条产品能力）。
- 不新增 Web 写端点/按钮（任务中心仍只读；归档入口 = `update_goal` 工具 + owner 会话）。
- 不执行存量 blocked 迁移（另按 Owner 批准后的路径执行；本变更不碰 `data/audit/goals.jsonl`）。

---

## 2. 方案选择

| 选项 | 描述 | 判断 |
|---|---|---|
| **A（选定）** | 新增 terminal 状态 `archived`，仅 `blocked → archived` 可达；非空 `reason`；`archived_at`/`archive_reason` 落账 | ✅ 语义清晰（结束跟踪 ≠ 交付成功）；与既有 terminal 不可逆模型一致；可计数/可筛选；不触碰 complete 门 |
| B | 允许 `blocked → complete` | ❌ 会把未过证据门的阻塞目标伪称「完成」，且不可逆；直接违反「不倒退/不伪造完成」 |
| C | 新增 `closed` 与 `archived` 两个状态 | ❌ 词义重叠、无独立消费者需求；增加状态空间与迁移矩阵成本 |
| D | 在 blocked 记录上加布尔标记 `archived=true`（不改 status） | ❌ `status` 仍是 blocked；任务中心/统计/依赖判决都要额外读布尔；状态机无法自解释；幂等与 CAS 语义混乱 |
| E | 允许 `blocked → active` 重开 | ❌ 与「终态不可逆」冲突；重开会绕过重新授权与预算边界，属另一能力（需独立设计） |

补充决策：

- **Dispatch plan（聚合计划）不可归档**（设计评审 P1-1 修订）：`run_update_goal._write_permission_gate` 对一切 dispatch plan 无条件拒绝（「总体计划由已确认任务图的真实验收证据自动收口，不是会话 Goal」），聚合计划唯一的非 active 出口是证据门控的 `finalize_dispatch_plan → complete`；因此不存在 dispatch plan 的 blocked 出口，归档也不适用。`GoalStore.update` 对 `is_dispatch_plan && status == "archived"` 明确抛 `aggregate_plan_not_archivable`，`archive_gate` 亦返回 `BLOCKED archive_dispatch_plan_not_allowed`（防御纵深）。
- 归档**不要求**任务图收口、evidence verified 或任务全部 terminal：blocked 可能带 open 任务（其去留由收口方案/后续任务图决定），归档只结束 Goal 跟踪，**不改任何 Task 记录**（`task_*` 仍拒绝非 active goal 的任务图写入）。
- 归档**不**写 `completed_at`、**不**改 `blocked_reason`、**不**删除 checkpoints。

---

## 3. 状态机与迁移矩阵

```
                 ┌────────────┐
                 │   active   │
                 └─┬───┬──────┘
        complete   │   │   blocked（必须 reason）
   (complete_gate) │   │
                   ▼   ▼
           ┌──────────┐  ┌──────────┐
           │ complete │  │ blocked  │
           └──────────┘  └────┬─────┘
                              │ archived（必须 archive_reason；archive_gate）
                              ▼
                        ┌──────────┐
                        │ archived │
                        └──────────┘
```

| 当前 \ 目标 | active | complete | blocked | archived |
|---|---|---|---|---|
| active | — | ✅ 既有门禁不变 | ✅ 必须 reason | ❌ 确定性拒绝 `archive_requires_blocked` |
| complete | ❌ `终态不可逆` | ✅ 幂等（现状，不改写） | ❌ `终态不可逆` | ❌ `终态不可逆` |
| blocked | ❌ `终态不可逆` | ❌ `终态不可逆` | ✅ 幂等（现状） | ✅ **新增**（必须 reason） |
| archived | ❌ `终态不可逆` | ❌ `终态不可逆` | ❌ `终态不可逆` | ✅ 幂等（不改写） |

不变式：

- 幂等同状态提交**不重写** `updated_at` / `version` / 理由（沿用现有 complete/blocked 幂等语义）。
- 每次被接受的 `blocked → archived` 恰好 `version + 1`、`updated_at = now`、`archived_at = now`、`archive_reason = reason`（非空）。
- `expected_version` CAS 同样作用于 `blocked → archived`（冲突抛 `GoalVersionConflictError`，不写入）。
- 同一 Goal 的 `blocked_reason` 与 `archive_reason` 并存：前者是阻塞事实，后者是归档依据。

---

## 4. 账本格式与审计

### 4.1 `Goal` 记录新增字段（可选，向后兼容）

| 字段 | 类型 | 语义 |
|---|---|---|
| `archived_at` | str | 归档写入时刻（ISO，真实本地时间 `system_local_now()`，只有 `archived` 才有值） |
| `archive_reason` | str | 归档依据（非空；只来自 `update_goal(reason=...)`） |

- 旧记录缺这两字段 → 读取端 `row.get(...) or ""`，零行为变化；`Goal.to_dict()` 新字段默认空串，**不重写旧行**（`GoalStore` 只在真实迁移发生时重写整文件快照）。
- 不新增事件类型/第二账本：`goals.jsonl` 行内字段 + 既有 tool 调用事件流（`action_trace`）共同构成审计面。
- `task_center_projection._summary` 追加 `archived_at` / `archive_reason`（空串对非 archived 行）；不改既有字段。

### 4.2 审计可读性

- `get_goal(goal_id)` 回执行新增：当 `status == archived` 时输出 `归档: {archived_at} 理由: {archive_reason}`；`status` 行显示 `archived`。
- `update_goal` 成功回执：`[目标已更新] {gid} → archived\n理由: ...`（与 blocked 同构）。
- 回执/工具结果进入既有事件流，不另建账本。

---

## 5. 门禁与写权限

### 5.1 `goal_gates.archive_gate(host, gid, args)`（新增）

仅当 `args["status"] == "archived"` 时在 `run_update_goal` 调用；返回 `ToolResult|None`：

1. `reason` 去空白后为空 → `BLOCKED`，`reason_code=archive_reason_missing`（「归档必须给出依据」）。
2. `audit_dir` 缺失 → `BLOCKED`，`reason_code=archive_probe_unavailable`（fail-closed；不得照抄 complete_gate 的 fail-open 返回 None）。
3. 账本不可读/探针异常 → `BLOCKED`，`reason_code=archive_probe_unavailable`（fail-closed，RULE-AI-30）。注：`run_update_goal` 在进入门之前已有 `store.get(gid)` 探针，损坏目标会先得到既有的 `[goal 存储损坏]` FAILURE；门内此分支是直调 `archive_gate` 的防御路径。
4. 目标是 dispatch plan → `BLOCKED`，`reason_code=archive_dispatch_plan_not_allowed`。
5. 目标当前状态不在 `{blocked, archived}` → `BLOCKED`，`reason_code=archive_requires_blocked`（拒绝 `active→archived`、`complete→archived`）。
6. 放行 `blocked` 与 `archived`（后者为幂等；由 `GoalStore.update` 幂等返回）。

**明确不调用**：`complete_gate`（任务图/终局证据/REQ 覆盖）、`spec_archive` 门。归档不书写完成裁决。

### 5.2 其他门与边界（不变）

- 写权限门 `_write_permission_gate` → `goal_coordination.resolve_write_permission`：**原样生效**（只有 owner 会话可归档；无 owner 的 legacy goal 仍拒；`cross_session=true` 仍 `cross_session_approval_unverified`）。
- `expected_version` CAS：原样生效。
- `GoalStore.update` 自身再校验一次迁移矩阵（`ValueError` → 工具层 `[状态更新拒绝]`），双保险。
- `create_goal` / `checkpoint_goal` / `task_*`：对 archived 的行为 = 对 blocked 的行为（checkpoint 返回 None；task_* 报 `goal 非 active`）。

---

## 6. 消费者清单（全部需与 archived 对齐）

| 面 | 文件 | 变更 |
|---|---|---|
| 状态机 | `introspection/goal.py` | `GOAL_STATUSES` 加 `archived`；`Goal` 加 `archived_at`/`archive_reason`；`update()` 新增 `blocked→archived` 分支 + 迁移拒绝（`active→archived` 文案） |
| 门禁 | `introspection/goal_gates.py` | 新增 `archive_gate`（§5.1） |
| 工具 | `introspection/tools_goal.py` | `UPDATE_GOAL_TOOL_DEF` 枚举/描述加 `archived`；`run_update_goal` 接受 `archived`、跳过 complete/spec 门、调 `archive_gate`；`run_get_goal` 展示归档字段 |
| 工具描述 | `tools/registry.py` | `update_goal` 摘要补 `archived` 语义一句 |
| 任务中心投影 | `introspection/task_center_projection.py` | `list_task_center_goals` 的 status 过滤集合加 `archived`；`_summary` 追加 `archived_at`/`archive_reason` |
| 任务中心 UI | `webui/src/components/tasks/GoalProgress.tsx` | 标签 `archived:"已归档"`；筛选按钮加「已归档」；行内展示归档依据 |
| 跨 Goal 依赖 | `introspection/task_store.py` | `_evaluate_cross_goal_deps` 的 aborted 集合加 `archived`（归档 = 上游已中止，不得让下游永远 waiting） |
| 语义状态 | `cognitive/state.py` | `rebuild_state` 终态集合加 `archived` → 返回 None（墓碑） |
| 历史墓碑 | `core/history.py` | tombstone 触发集合加 `archived`，reason=`goal_archived` |
| 自主授权账本 | `core/autonomy_ledger.py` | `reconcile` 终态集合加 `archived`；active mandate 遇 archived → `blocked` + `status_reason="goal_archived"` |
| 重启守卫 | `feishu/restart_guard.py` | `_judge_snapshot` 的 closed 判定与 `_recheck_completed` 的终态判定加 `archived`（与 complete 同 deny） |
| 脚本 | `scripts/autonomy_e2e_acceptance.py` | 终态集合加 `archived`（e2e 等待终止条件） |
| 协调视图 | `introspection/goal_coordination.py` | 仅注释补 `archived`（`only_in_flight` 本来只认 active，行为不变） |

不改的文件（经核对无需改）：`tools_task._require_active_goal`（非 active 一律拒，文案为通用 status 插值）、`plan_goal_gate`（只认 active）、`owner_finality_preflight`（非 active/complete → HOLD）、`autonomy_mandate`（status != active → 已知 goal_not_active）、`web/queue_recovery.py`（reconcile 兜底走同一 `reconcile`）、`session_handoff`（通用展示 status）、`human_turn_queue`（active_identity 只认 active）。

**消费者 grep 台账（`goal.get("status")` / goal status 比较，评审 P2-4 补全；均为 `!= "active"` 或 `!= "complete"` 的 fail-safe，archived 与 blocked 同路）**

| 文件:行 | 命中语义 | 处置 |
|---|---|---|
| `core/loop/engine.py:1176` | `goal_status != "active"` → None（自主续跑不接续） | 安全，不改 |
| `core/loop/engine.py:1224` | `current.status != "active"` → False（程序不代填 complete） | 安全，不改 |
| `core/loop/engine.py:1313` | `goal.status != "active"` → 拒绝自动收口 | 安全，不改 |
| `core/loop/engine_services/tool_cycle.py:1510` | `goal.status != "active"` → None（不注入 frontier） | 安全，不改 |
| `core/loop/hotcard.py:53` | `GoalStore.list(status="active")` | 安全，不改 |
| `core/scheduler.py:1417` / `core/schedule_delivery.py:413` | `wake_goal_binding_state not in {"active","unbound"}` → 放弃唤醒 | 安全，不改 |
| `core/longrun_continuity.py:51` | 只记录 `goal_status` 字符串 | 安全，不改 |
| `tools/escalation.py:2478` | `goal.status != "active"` → `held:origin_goal_inactive_or_owner_changed` | 安全，不改 |
| `tools/task_runtime.py:53` | `goal.status != "active"` → TaskExecutionError | 安全，不改 |
| `introspection/owner_finality_host.py:103` | `goal.status != "complete"` → `goal_not_complete` 回执 | 安全，不改（archived 同 blocked） |
| `introspection/tools_autonomy.py:153` / `autonomy_mandate.py:121` | `goal.status != "active"` → 拒发 / known goal_not_active | 安全，不改 |
| `core/autonomy_ledger.py:358` | `reconcile` 终态集合 | **已改**：加 archived |
| `introspection/task_store.py:580` | 跨 goal 依赖 aborted 集合 | **已改**：加 archived |
| `cognitive/state.py:352` / `core/history.py:571` | 终态墓碑集合 | **已改**：加 archived |
| `introspection/task_center_projection.py:135` | status 过滤白名单 | **已改**：加 archived |
| `feishu/restart_guard.py:193/410` | closed / 终态复核 | **已改**：加 archived |

---

## 7. 存量 blocked 的迁移路径（本变更不执行）

现状（2026-12-19 收口方案 §3.4）：工作区可见 4 个 blocked Goal：
- `GOAL-20261102-77b6b33b`（与 `GOAL-20261102-a0b18b27` 重复）
- `GOAL-20261125-f4c500e1`（PR #128 `9b6986a05` 已在 main+部署）
- `GOAL-20261126-be8d2942`（剩余验收 → 承接 N3）
- `GOAL-20261201-30a7409d`（已交接 `GOAL-20261201-6e1dde33`）

**本变更不修改任何一条**。新路径经审批+部署后，按下列规则逐条执行（需另取得 Owner 明示/或该 Goal 的 owner 会话执行）：

1. 先确认其 `status == "blocked"` 且 `version` 现值（`get_goal`）；不一致先重新核对。
2. 用 owner 会话（或 Owner 明示授权的一次性受管迁移，备份 → 逐项校验 → 写 → receipt）调用
   `update_goal(goal_id, status="archived", reason="<归档依据：重复/已交付PR/已迁移承接/已交接等，附精确引用>", expected_version=<当前版本>)`。
3. 语义：**结束跟踪 ≠ 交付成功**；`archive_reason` 必须写清依据（引用 commit SHA / 承接 Goal / 交接记录），不得只写「清理」。
4. 不得把 `active` 或 `complete` Goal 归档（状态机会拒）；不得借归档放宽任何门。
5. 归档后：任务中心 `status=archived` 可查；跨 Goal 依赖方（如有）转 aborted；审计字段 `archived_at`/`archive_reason` 可回溯。

---

## 8. 兼容性与回滚不变式

### 8.1 兼容性

- **旧记录**：无 `archived_at`/`archive_reason` 的既有行，读取一律缺省空串；`GoalStore` 不因读而重写。
- **旧调用方**：`update_goal(status=complete|blocked)` 参数、回执文案与门禁路径不变；新增的只是 `archived` 枚举分支。
- **未知状态容忍**：任务中心 `_summary` / 协调视图对未知 status 原本就原样透传（`status=unknown` 兜底），不崩溃。
- **计数/统计口径**：archived 计入「非 active」；`coordination_snapshot(only_in_flight=true)` 仍只看 active（archived 自动不入）。

### 8.2 回滚不变式 / 回滚步骤

- 回滚 = `git revert` 本 lane 提交（或 merge commit），**不回写 `goals.jsonl`**。
- 回滚前若已产生 `archived` 行，旧代码行为核实（不崩溃即可）：
  - `GoalStore.get()`：`status != "active"` → 不是 active 候选，仍可作为 latest 返回（与 blocked 同）；
  - `GoalStore.update()`：`current != "active"` 且 `current != status` → 抛 `Goal 终态不可逆`（拒绝继续迁移，fail-closed）；
  - `checkpoint()`：`!= "active"` → 不写入；
  - 旧 `rebuild_state` 不把 archived 当终态（会为它重建语义状态）→ 回滚前**扫描 `goals.jsonl` 是否含 `"status": "archived"` 行**；有 archived 行时接受该降级（或先在旧代码外人工处理），无则无影响。部署验证在隔离/临时 audit_dir 进行，不向生产账本写 archived 行，因此生产账本在回滚时通常无 archived 行。
- 回滚不破坏任何既有字段/账本格式（纯新增可选字段）。

### 8.3 不变式（实现必须满足）

- I1：`active → complete` 门禁路径字节级保持（`complete_gate` 不改动；`tools_goal` 对 complete 分支不加新条件）。
- I2：`blocked` 行（未归档）的 `status`/`version`/字段不变。
- I3：一次合法归档只产生一次 `version + 1`，不写 `completed_at`，不改 `blocked_reason`，不删 checkpoint。
- I4：`active → archived`、`complete → archived` 必须被拒（工具回执 `reason_code=archive_requires_blocked`；store 抛 `ValueError`）。
- I5：空 `reason` 归档必须被拒（工具 `BLOCKED reason_code=archive_reason_missing`；store 抛 `ValueError`）。
- I6：非 owner 会话归档必须被拒（`cross_session_write_denied`）。

---

## 9. 测试与验收（正反例 + 应拦输入实测，RULE-AI-35）

新增 `tests/unit/test_goal_archive.py`（正反例全部实调生产入口：`GoalStore.update` 与 `run_update_goal`），并更新既有测试：

**正例（放行）**
1. `GoalStore.update(blocked → archived, reason)`：`status=="archived"`、`archived_at` 非空、`archive_reason==reason`、`blocked_reason` 保留、`version+1`、`completed_at` 仍空、checkpoints 保留。
2. `archived → archived` 幂等：`version`/`updated_at`/`archived_at` 不变。
3. 工具层 `run_update_goal(status=archived)` 成功；`get_goal` 回执含 `archived` 与归档理由。
4. 被 blocked 的 Goal 即使有 open 任务 / 未过证据门 / 有 `spec_change_ref` 未声明 spec_archive，`update_goal(archived)` 也成功（不走 complete 门；不要求 spec_archive）。
5. `list_task_center_goals(status="archived")` 返回该 Goal；`task_center_goal_detail` 摘要含 `archived_at`/`archive_reason`。
6. 跨 Goal 依赖：任务 `blocked_by_goals=[archived_goal]` → frontier 判 `blocked_upstream` / `reason_code=upstream_goal_aborted`（不再 waiting）。
7. `rebuild_state(archived_goal) is None`；tombstone 条件含 archived（history）。
8. autonomy reconcile：archived goal 的 active mandate → `blocked` + `goal_archived`。
9. restart_guard：archived goal 的 `/continue` → deny（不 confirm）。

**反例（应拦输入实测）**
1. `update_goal(active_goal, status="archived", reason="x")` → 工具失败，`archive_requires_blocked`，goal 仍 active、version 不变。
2. `update_goal(complete_goal, status="archived", reason="x")` → 工具失败，`archive_requires_blocked`，goal 仍 complete。
3. `GoalStore.update(complete, "archived")` → 抛 ValueError（`Goal 终态不可逆`）。
4. `GoalStore.update(archived, "complete")` / `archived → blocked` → 抛 ValueError。
5. `update_goal(blocked_goal, status="archived", reason="  ")` → `BLOCKED archive_reason_missing`，未写入。
6. 非 owner 会话 `update_goal(blocked, archived)` → 拒绝（`cross_session_write_denied`），状态不变。
7. `expected_version` 不匹配 → 版本冲突，不写入。
8. `complete` 既有门禁回归：active + open task 的 `update_goal(complete)` 仍被 `[收口拒绝]` 拒；无 evidence 的空任务图 complete 仍 `no_finality_evidence`（证明未放宽）。
9. dispatch plan：`GoalStore.update(dispatch_plan, "archived")` 抛 `aggregate_plan_not_archivable`；`archive_gate` 直调 → `archive_dispatch_plan_not_allowed`；`update_goal(dispatch_plan, archived)` 由既有写权限门拒（「总体计划…」），状态不变。
10. store 层：`GoalStore.update(active, "archived")` 抛 ValueError；`GoalStore.update(blocked, "archived", reason="")` 抛 ValueError；缺 `audit_dir` 时 `archive_gate` → `archive_probe_unavailable`；工具层 `archived → archived` 幂等（version 不变）。

---

## 10. 交付与验证

- 独立 Lane：`feat/goal-blocked-archive-20261220`（worktree `.worktrees/goal-blocked-archive-20261220`，base `8c98f81c6`）。
- 设计评审（本设计）→ 实现 → 定向测试 + arch guards → 独立审查 PASS（`review_admission`）→ 官方 R9 (`scripts/ci_gate.sh`) → 受管合并 main → 部署验证（`service_control` 状态核对 + `get_goal`/任务中心实测 archived 显示）。
- 部署后验证必须实测「应拦输入」与「放行输入」（RULE-AI-35）：对一个测试 Goal（非既有 blocked 记录）通过 `update_goal` 走 `blocked → archived`；并验证 `active → archived` 被拒。**不得**以本变更的名义修改存量 4 个 blocked Goal。

---

## 11. 设计评审记录（独立只读审查 subagent_76cf8e61849f）

- 结论：FAIL（1 P1 + 5 P2，无 P0）；以下均已修订，无遗留未决项。
- P1-1 dispatch plan 与写权限门矛盾 → §2/§5.1 改为「dispatch plan 不可归档」，`goal.py` + `archive_gate` 双重拒绝 + 测试。
- P2-1 archived 幂等措辞矛盾 → §0.2 改为「archived → 非 archived 拒绝；同状态幂等」。
- P2-2 回滚前提 → §8.2 改为「回滚前扫描 goals.jsonl 是否含 archived 行；部署验证用隔离 audit_dir，不写生产账本」。
- P2-3 audit_dir 缺省与损坏分支 → §5.1 明确 fail-closed 与既有前置探针的优先级。
- P2-4 消费者 grep 不全 → §6 增补 grep 台账。
- P2-5 测试缺项 → §9 补 store 层 active→archived/空 reason、工具层幂等、dispatch plan、audit_dir 缺失。
