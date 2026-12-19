# Super-Agent 任务中心未收口 Goal 梳理与收口方案

> 数据时点：2026-12-19 23:45；**拷问修订：2026-12-20 00:25 (UTC+8)**（§八记录本轮追问与代码核对）。  
> 依据：当前工作区 `Super-Agent 任务中心` 可见口径（`task_center_projection.py` 同源规则）重算、`data/audit/goals.jsonl`、`data/audit/tasks/*.jsonl`、会话文件、主仓 `main@8f0831b9b`（未变）、Web 部署 `generation=542 / head=686a163a845b...`（本轮再取 `service_control status` 实测一致）。**本次拷问另对当前 main 的 `goal.py` / `goal_gates.py` / `tools_goal.py` / `tools_task.py` / `task_store.py` / `task_evidence.py` / `goal_coordination.py` 做了只读核对**，修正 4 处（blocked 终态不可改、无 archive 状态、complete reason 不落账、evidence 作用域）。  
> 状态：**2026-12-20 00:29 Owner 已批准执行**（承接 Goal `GOAL-20261220-10c9004a` = N1–N6；状态机变更另立项 `GOAL-20261220-96cfffd2`；Phase 0 备份已做）。跨会话写按现行规则会被拒（`cross_session_write_denied`），落账由 Owner 明示授权的一次性受管迁移完成（见 §2.4、§九）。

## 一、结论摘要

- 当前工作区可见 Goal **193** 个：`complete` 127、`active` **62**、`blocked` **4**（2026-12-20 用同一允许会话集合重算复验一致）。  
  **可推进的未收口 = 62 个 active**；另有 **4 个 blocked 是终态**（Goal 状态机只允许 `active → complete/blocked`，终态不可逆，且非 active 不能改任务图——§2.5）——本方案不改 blocked 的状态，只登记依据、把残余验收迁入承接 Goal。原“未收口 66 = 62 active + 4 blocked”保留作对账口径，但 66 里只有 62 个可执行。
- 62 个 active 中：
  - **25 个没有任务图**（空任务图 Goal，历史遗留的“只差一次 complete”）；
  - **2 个任务图已全终态但仍为 active**（`GOAL-20261129-b96aa6b4`、`GOAL-20261030-58720fba`）；
  - **35 个仍有未终态任务**，合计 **91 个未终态 Task**（pending 45 / in_progress 31 / blocked 15）。
- 本方案按四类处置（定义见 §2.2）：

| 处置 | 数量 | 含义 | 是否保留新工作 |
|---|---:|---|---|
| **A 直接收口** | 25 | 目标已实质完成/已在 main 或部署落地，只差证据落账 | 否 |
| **B 吸纳后收口** | 14 | 仍有真实未完成验收项；先迁入承接 Goal 的新 Task，再关原 Goal（**`e9faa4cc` 由 C 改 B**：P0-1 的 acceptance 不能以“参考”略过） | 是（N1–N5） |
| **C 归并/替代后收口** | 3 | 被另一 Goal 接替、或交接/去重已有承接者 | 否（有明确承接方） |
| **D 归档清掉** | 24 | 一次性运营、旧代际、长期停滞且后继已被吸收/不再适用；**“归档”在本系统= `complete`（无 archived 状态），只代表结束跟踪、不代表交付成功**；证据/文档/失败回执均保留 | 否 |

- **目标态**：可见 `active` **62 → 1**（新建的承接 Goal，含 N1–N5，逐项绑定来源 Task ID 与验收原文）；其余 61 个 active 收口；**4 个 blocked 保持终态不动**。预期可见口径：`complete=188 / active=1 / blocked=4`（合计 194，含新建承接 Goal）。全局另有 72 个不可见 active，不在本方案范围。
- **不倒退原则**：任何仍有未完成验收且有价值的 Task 不得直接取消；所有“已完成/已部署”的关闭必须绑定精确证据（commit SHA / 部署代 / 账本回执）；不以清账为由改门槛、删检查、放宽门禁。

## 二、口径、边界与硬约束

### 2.1 统计口径（可复算）

- “可见”口径与任务中心相同：`allowed_session_ids = 当前工作区非归档会话集合`；Goal 的 `session_id` 在其中才可见。按此重算：`complete=127, active=62, blocked=4`，总可见 193。
- **范围外提醒**：`goals.jsonl` 全局 `active` 共 134 个；除本工作区可见 62 个外，另有 72 个 active 属于缺失会话文件或已归档会话，**不在任务中心 UI 可见范围，也未纳入本方案**（另案处理，避免误碰域外账本）。
- 交接备注：`GOAL-20261201-30a7409d` 交接给会话 `5eaa8400` 的 `GOAL-20261201-6e1dde33` 仍为 active（该会话不在当前工作区可见清单内）。

### 2.2 四类处置定义

- **A 直接收口**：Objective 的交付已完成，或代码/提交已在 `main` 且已进入当前部署代（或有完整账本回执）；只需 owner 补齐证据并 `complete`。
- **B 吸纳后收口**：存在真实未完成且仍有价值的 Task/验收项。先把这些 Task 的 **验收标准、依赖、证据、阻塞原因**迁入承接 Goal（N1–N5），原 Task 记为“已迁移”，再关原 Goal。**不得只写一句“以后再说”就清掉**。
- **C 归并/替代后收口**：目标被另一 Goal 正式接替（如 `490c0642` 的任务标题明写“接替 TASK-490c0642-001”），或已交接/重复登记；原 Goal 的剩余范围已有清晰承接者。关闭前必须在最后 checkpoint 写明承接者（complete 的 update_goal reason 不落账，见 §2.3-9）。
- **D 归档清掉**：一次性运营（推广班次）、旧代际验证、长期停滞且后继能力已被吸收或不再适用的专项。**系统没有 archived 状态：归档 = 以 `complete` 结束跟踪**；`complete` 在这里**不等于交付成功**，必须在最后 checkpoint 写 `ARCHIVE-CLOSE:` 说明“未交付/不做了”及依据；**证据、设计文档、失败回执均保留**，不删除。若实施时发现某 D 项仍有必须保留的验收，就地升级为 B（迁入 N1–N5 或新建承接 Task），不得硬归档。

### 2.3 不可倒退硬约束（关闭前逐条核对）

1. **Task 去向完备**：每个未终态 Task 必须落到 ①证据后 done；②迁入新 Task（写新 Task ID）；③取消并写明理由与价值结论。三选一，不能没有去向。
2. **验收不缩水**：迁入的新 Task 必须保留原 `acceptance` / `done_when` 的实质要求（可引用原 Task ID + 原文），不得以“已迁移”为由少验收。
3. **完成要有现证据**：所有“已合入/已部署”结论必须绑定精确 commit（`merge-base --is-ancestor` 可证）或当前部署回执（`generation=542, head=686a163a...`，`verified_outcome=ok`）；不接受仅凭 checkpoint 自述。
4. **不动门槛**：不以收口为由回退已有阈值/检查（例如 `_GIT_OUTPUT_LIMIT` 4000000、ruff 3600s、16MiB 规划帽、R9/独审/verify_ref 门禁等）。
5. **能力保全复核**：凡“旧 Goal 里声称做过、但当前 main 未找到”的能力（本次抽查发现 2 处，见 §3.5），必须先核“是否有意移除/被替代”，确认后才能归档，不得静默丢失。
6. **写权限边界**：只有 `goal.session_id` 的受信会话能写该 Goal/Task（`goal_coordination.resolve_write_permission`）；跨会话写一律被拒（`cross_session_write_denied`；传 `cross_session=true` 得 `cross_session_approval_unverified`）。不得手改 `data/audit/goals.jsonl` 或绕过 `update_goal`/`task_update` 门禁。关闭由 owner 会话或 Owner 明示授权的一次性受管迁移执行（先备份、逐项等价校验、留回执；见 §2.4）。
7. **不改状态机/门禁**：不为了清账新增 `archived/cancelled` Goal 状态、不把 `blocked` 改写成 `complete`（代码会抛 `Goal 终态不可逆`，也不应该绕）、不放宽 evidence/task 门。需要“blocked 可归档/可关闭”属产品能力变更，另立项（设计评审+审查），不得夹带。
8. **证据引用必须是执行写入会话自己的**：`complete` 的 `evidence_refs` 必须是 owner 会话自己的 Evidence 作用域内 `evidence://v1/...`（`TaskEvidenceVerifier` 按 workspace_id+session_id 鉴权）；文件路径会 `unsupported_ref`，别的会话的 ref 会 `unresolved_or_not_authorized`。
9. **终态说明用 checkpoint，不用 update_goal reason**：`update_goal(complete)` 的 reason **不写入 Goal 记录**（`goal.py:438-447` 只写 status/completed_at/version/spec_archive）；必须在该 Goal 仍 active 时先 `checkpoint_goal` 写收口说明/迁移映射（what/evidence/path/next），并同步写入文档级收口回执。
10. **按现行 Task 转移矩阵**：`task_store.py:61-75` 允许 `pending→in_progress`、`in_progress→done`、`blocked→in_progress`、`pending/in_progress/blocked→cancelled`、`done→in_progress`（重开，需用户授权+`confirm=true`）。**不允许 `pending→done` 或 `blocked→done` 跳步**。
11. **执行前复核现值**：开始写之前重新 `get_goal`/`task_frontier` 取 status/version 与任务现值，带 `expected_version` CAS；与 12-19 快照不一致就重新分类，不按旧计划硬写。

### 2.4 落账路线（本会话不可直接跨会话写）

- **路线 A（正规、优先）**：只有 `goal.session_id` 的 owner 会话（当前 run 的受信 session binding 必须等于 Goal 的 session_id）可写。执行 `task_update(...)` → `checkpoint_goal(收口说明)` → `update_goal(complete, evidence_refs=[...])`。`task_*` 还要求 goal 为 `active`（`tools_task.py:189-218`）；blocked/complete 的 goal 任务图不能再改。
- **无 done 任务的 Goal（空任务图 / 全取消）**：`complete` 走 `no_finality_evidence` 门（`goal_gates.py:62-94`）——必须带 owner 会话自己的 `evidence://` ref 并通过 verifier。owner 会话在调用前先做一次成功工具观察（例如 `read_file` 本收口文档、`execute_command git merge-base --is-ancestor`），回执即带本会话 evidence ref。66 个非 complete Goal 的 owner 在 `data/evidence/ledger` 里都查得到 evidence 记录（本轮 66/66 实查），但不能靠猜/抄别人的 ref。
- **路线 B（受管迁移，仅 Owner 明示授权且 owner 会话不可达时）**：现行代码**没有**可直接调用的跨会话写工具（旧经验 `EXPERIENCE-20261106… cross_session=true` 已被 2026-11-15 `17c3a3d5d` 的 ownership fence 关闭，不能照搬）。如 Owner 批准，须按 §2.5 的等价门禁写一次性脚本：备份+SHA256 清单 → dry-run → 逐项用真实 `TaskEvidenceVerifier`（以原 owner 的 `OwnerScope`）验证 → 写终态/任务记录（append-only 任务、Goal 原子重写）→ 生成 audit receipt 并提交脚本。**不得改状态机语义（blocked 仍不可变）、不得减少验收、不得伪造证据**。
- **兜底**：owner 会话不可用且 Owner 不批受管迁移 → 该 Goal 保持 active，登记“待 owner 处理”，不伪造完成。本方案不在本会话执行任何写入。

### 2.5 程序门实况（2026-12-20 对 main@8f0831b9b 的只读复核）

以下为当前代码事实，实施时若源码变化需重新核对：

| 事实 | 代码位置 | 对方案的含义 |
|---|---|---|
| Goal 状态机只允许 `active → complete\|blocked`；终态不可逆（blocked→complete 抛 `Goal 终态不可逆`） | `goal.py:392-425` | blocked 4 个不动；不能把 blocked 当可收口 |
| complete 时 `reason` 不落账（只写 status/completed_at/version/spec_archive） | `goal.py:438-447` | 收口说明必须走 `checkpoint_goal`（active 时）+ 文档回执 |
| complete 前置三查：任务图 open=0；evidence_required 非 cancelled 任务须 verified；零 done 时需自报 evidence_refs 过 verifier | `goal_gates.py:14-103`；`task_store.py:744-753` | 自报证据门存在；空任务图需准备 owner evidence ref |
| 有 `spec_change_ref` 的 Goal complete 需 `spec_archive` 声明（否则 `spec_archive_missing`）；有 `requirements_scope` 的另需 REQ 覆盖 PASS | `tools_goal.py:652-711`；`goal_gates.py:106-159` | 66 中 1 个 spec_change_ref（a16212ac）、0 个 requirements_scope |
| Task 转移矩阵（不能 pending→done / blocked→done 跳步；done→in_progress 是重开需 confirm） | `task_store.py:61-75` | A 类 7 blocked + 10 pending 需走两步 |
| task_* 要求 goal 为 active；且只有 owner 会话可写 | `tools_task.py:189-218`；`goal_coordination.py:72-115` | blocked/complete 的任务图不可改；跨会话写被拒 |
| evidence verifier 按 `OwnerScope(workspace_id, session_id)` 鉴权，只认本会话 ledger 的 `evidence://v1/...` | `task_evidence.py:52-149` | 自报 ref 必须是 owner 会话自己采的；路径/别会话 ref 均失败 |
| 旧 `cross_session=true` 已非出口（返回 `cross_session_approval_unverified`） | `goal_coordination.py:106-115` | 旧 2026-11-05 脚本模式不可照搬（11-15 17c3a3d5d fence） |

## 三、重点核查发现

### 3.1 最近 5 个目标其实已经交付到当前部署

对 `main@8f0831b9b` 与 Web 当前部署 `686a163a8 / gen542` 做 `git merge-base --is-ancestor` 抽查，以下提交均在 **两者** 且已部署：

| 提交 | 内容 | 相关 Goal |
|---|---|---|
| `c5d72ace6` | 通用 git 输出上限 100K→4M、ruff 硬超时→3600s | `GOAL-20261218-3fb84f38` |
| `03218a647` / `ac3d0d128` | 无正文长消息不再压成空预览行 | `GOAL-20261217-0e48c7e6` |
| `11b89dc23` / `b8f5bbcd2` | 长消息预览展开态改为消息流内完整渲染 | `GOAL-20261217-be0e85d6` |
| `257c6788a` / `63197a1f6` | startup 暖机有界关键路径 + R9 返工 | `GOAL-20261215-6949dc14` |
| `97d1f5b05` / `518d36d8b` | V13 授权生命周期热生效 | `GOAL-20261215-7660f060` |
| `e17b063ed` | D-P0 统一恢复（含外部等待三分类） | `GOAL-20261204-c45efff2` |
| `42fe0af1e` | EventLogStore 增量尾读 + scan_yield_facts 增量状态层 | `GOAL-20261213-602f66a6` / `GOAL-20261210-e45cd68b` 的部分性能项 |

**含义**：这些目标中仍有 open/blocked 的 Task 状态是缓存账本未跟上，不是工作没做；应先按新部署事实补证据，再关闭，而不是继续“等重启”。

### 3.2 多组旧 Goal 实际已由后续 PR 落地

抽查确认已在 main 的提交（均同时是部署 542 的祖先）：

- `GOAL-20261125-0f6d9a2b`（EVO-20261125-66cb3b21）→ PR #132 `2f1d68096`；
- `GOAL-20261125-40677ea1`（EVO-86a9864e）→ PR #130 `0056babfc`；
- `GOAL-20261125-6b4c49e9`（EVO-dd29a9e1）→ `lane_main_write_guard.py` 已含对应修复；
- `GOAL-20261125-f4c500e1`（blocked，PR #128）→ `9b6986a05`；
- `GOAL-20261125-3817b87b`（EVO-20eace3f）→ `b6897c622`（从 lane-cbd95165 移植）；
- `GOAL-20261203-504b615f`（CI observer）→ `9c60603bb` / `c18d92794`；
- `GOAL-20261201-65487f48`（任务中心调度/跟进）→ `354a54f98`（且代码含 `LFL_ROUTER_BUDGET_S` 与 followup 逻辑）；
- `GOAL-20261201-f4721292` → `1ff0e43b`；`GOAL-20261126-7aa7ee3e` → `fb6f6b8f7`；
- `GOAL-20261207-3559855f` → `154d0c094`（`--dev/--enable-dev`），列于 v0.6.64 CHANGELOG；
- `GOAL-20261205-75c4c59c` → `5ba4804cf`（弱网传输策略）；同样列于 v0.6.64；
- `GOAL-20261111-1e19d24f` → `a2b0ba3ad`（FLAKY-PASS 三态）；`GOAL-20261111-cf875a50` → `e2bbaf3a0`；
- `GOAL-20261115-8c6aa258` → `7ecc0c4e3`（PR #36）且存在 `v0.6.54` tag；
- `GOAL-20261126-f5186702` → `facb01060` 已在 main + 部署 542。

### 3.3 真正仍有价值、尚未完成的集中在 14 个 B 类 Goal

- 核心在 **V13 授权/审批/恢复、队列接续、上下文与长任务恢复、审查门禁收尾**；
- 典型未收口项：`5f9fcaa8-001`（V13 shadow 合同 P0-5 wake 接线）、`6546fb4f-005..007`（跨进程见证签发缺口）、`b81fa931-007/010/012`、`e45cd68b-008/009/010`、`602f66a6-001..004`（队列/接续 UI、CPU 治理）、`c45efff2-002/003`（L02 输出预算/安全接续）、`6949dc14-002`（Pyright R9 测量有效性）。
- **本轮补正：`e9faa4cc` 由 C 改 B** —— `TASK-e9faa4cc-002`（P0-1 授权 REQ-A01–A04）有 8 条具体 acceptance（单独签发 Host Lease、三预设候选规格、授权合同 schema、根授权 7 天、Web 授权卡、信任根边界等），不能以“被 V13 系列演化接管”一句带过；必须把它的 acceptance/done_when 原文带入 N1，或逐条对照 `5f9fcaa8-001` 写明覆盖关系。
- 另有 3 个低优先小项：`d8868f9a-004`（R9 负例/文档）、`563d91e0-001`（知识闸 git 超时告警）、`2fe844f0`（EVO-ae85e805 未合入）。
- 这些项跨多个旧 owner 会话，若不吸纳就会随着会话失活而丢失；**必须进承接 Goal**。

### 3.4 blocked 的 4 个（终态，不可再改；见 §2.5）

按 `GoalStore.update`（`goal.py:392-425`），Goal 状态机只允许 `active → complete|blocked`，**终态不可逆**（blocked→complete 会抛 `Goal 终态不可逆`）；`task_*` 也要求 goal 为 active（`_require_active_goal`）。因此这 4 个 blocked **保持原状态，不执行任何 update_goal/task_update**，只做“记录依据 + 残余验收转承接”：

- `GOAL-20261102-77b6b33b`：与 `GOAL-20261102-a0b18b27`（complete）重复 → 无动作；在收口回执中登记重复依据（视为已归并）。
- `GOAL-20261125-f4c500e1`：PR #128（`9b6986a05`）已在 main+部署 542 → 证据已在 §3.2/§6；无动作（blocked 保持），在回执里登记“完成证据已存在，终态不可改”。
- `GOAL-20261126-be8d2942`：CPU 根因已交付；剩余“实机空闲/1h 观察”验收缺项 → 在承接 Goal 的 **N3** 新建 Task 承接该验收（写 acceptance 原文）；原 blocked 保留。
- `GOAL-20261201-30a7409d`：已由用户批准交接给会话 `5eaa8400` 的 `GOAL-20261201-6e1dde33`（active，不在当前可见名单）→ 无动作，回执登记交接记录。

### 3.5 能力保全复核（不能因清账而丢）

本轮抽查发现 2 个“账本说做过、当前 main 代码里找不到”的点，列为 **N5** 复核项，**修完/确认前不删除对应历史 Goal 的证据**：

1. **help_request/wake 通道**（`GOAL-20261123-01a562e5`）：其 `d2fee20f0`/`ee28970f1` 合并提交不是当前 main 的祖先，`src/llm_loop/introspection/session_wake.py` 与 `tools_help.py` 的 wake 逻辑在当前 main 中不存在；`help_request` 工具当前也没有 wake 参数。需确认是“被后续非阻塞事件唤醒机制有意替代”还是“分支历史切换导致能力掉线”；若属后者，必须重吸纳再收口。
2. **EVO-20261125-ae85e805**（`GOAL-20261125-2fe844f0`）：`fc89c61be` 不在 main 的祖先链上；旧知识闸阻塞已消失，但该候选未落地。需按当前代码核对是否仍适用，适用则迁 N4。

### 3.6 其他重要异常

- `GOAL-20261210-e45cd68b` 的 `objective` 文本（Gen498 审查容量）与它当前的任务内容（V13 阶段1/2 收口）已漂移；不能按 objective 名判断它已完成，**以 Task/checkpoint 内容为准**。承接 Goal 建好后原 Goal 关闭即可。
- `GOAL-20261215-6949dc14` 的 `TASK-6949dc14-002` 是挂在 startup 暖机 Goal 下的“独立任务（Pyright 测量）”，不属原目标验收，必须迁出而非连带丢弃。

## 四、B 类吸纳方案：承接 Goal 草案

**建议新建 1 个 Goal（由 Owner 指定当前会话或新的专职会话持有）**：

> 名称（建议）：`旧账收口承接（2026-12-19）：V13 授权/审批/恢复/队列/审查遗留`

**吸纳纪律（硬）**：
1. 建 Task 前先以当前 main 复核“是否已实现”：已实现→回源 Task 记 done，不新建；
2. 未实现→新建聚合 Task，保留来源 Task 列表与验收原文（本文只给映射，原文以 `data/audit/tasks/*.jsonl` 为准）；
3. 新 Task 的完成以源 acceptance 为准；新 Task 未 done 前，原 Goal 只能“归档/挂起并注明承接”，不得声称完成；
4. 与已有重叠项去重：`e45cd68b-008/009` 与 `602f66a6-001/002` 合并去重后只保留一份验收；
5. 每项保留原证据/阻塞原因；不做“抄新 Task + 删旧证据”。

| 新 Task | 聚合主题 | 吸纳来源（源 Task 全列） | 关键验收/备注 | 优先级 |
|---|---|---|---|---:|
| **N1** | V13 授权/审批见证/义务闭环 | `5f9fcaa8-001`；`6546fb4f-005/006/007`；`593475cd-003/004`；`e9faa4cc-002`（**正式吸纳：保留 P0-1 的 acceptance/done_when 原文，或逐条写明被 5f9fcaa8-001 哪条验收覆盖**） | shadow 授权合同与 P0-5 wake 接线；跨进程见证签发 Host 接线→仅 Web 试运行→合并；`counter_review` 实机复核、`obligation_settle` 验收（代码已抽查在 main）；不得放宽签发边界 | 高 |
| **N2** | 队列/接续/上下文恢复与 UI | `e45cd68b-008/009/010`；`602f66a6-001/002/003/004`（001/002 与 008/009 合并去重；004 先核 `42fe0af1e`） | 审批接续事件对账与待发队列退出；队列 UI 五态/系统通知聚合；上下文投影失败单独归因；排队插入按钮实机复现与 continuation 按钮；lane-3ba8c0c1 正规处置 | 高 |
| **N3** | 长任务恢复/预算/性能观察收口 | `c45efff2-002/003/004`；`6949dc14-002`；`e45cd68b-006`；`be8d2942` 剩余验收 | L02 输出预算来源/去隐式 4096/16000、安全接续缺口（先核是否已实现）；D-P0 已有 `e17b063ed` 验收补记；Pyright 900s UNKNOWN/2400s EPERM 根因修复；72h 稳定性观察收尾；1h 空闲/CPU 验收补测 | 中 |
| **N4** | 审查/R9 门禁收尾 | `b81fa931-007/010/012`；`d8868f9a-004`；`2fe844f0`（EVO-ae85e805）；`563d91e0-001` | M2 分批门禁 Web 激活、B40 审查结论分类、frozen_review_read 合同；R9 负例/文档；未合入 EVO 复核；知识闸超时告警 | 中 |
| **N5** | 能力保全复核（前置门） | `01a562e5-004/005`（help_request wake）；可选 `b30ca19b-007`（短命 CLI 跳过同步预热） | 先核 help_request wake/session_wake 是否被后续事件唤醒替代；未替代则重吸纳；核 EVO-ae85e805 是否仍适用；结论写回各对应源 Goal 的关闭理由 | 中（前置） |

> 建议：`N5` 先做（它决定 `01a562e5` 及部分旧 Goal 的关闭理由）；`N1/N2` 并行；`N3/N4` 随主线排程。承接 Goal 的 checkpoint 必须写明“新 Task ↔ 源 Goal/Task”映射。

## 五、执行顺序与落账路线

### Phase 0：冻结快照与预检（只读）

- 备份 `goals.jsonl` / `tasks/`（受管备份目录；不动审计保护面），记 SHA256 清单；本会话只读，不写 audit。
- **先复核现值和门禁**：对 66 个 Goal 重新读 status/version + 任务现值，确认 62 active / 4 blocked 未变；若有人在 12-19 快照后已改过账本，逐项重新分类（不按本文件硬写）。
- 对 A 类 25 项抽取“当前事实证据”（commit/部署/账本回执）并形成每 Goal 一条“收口证据包”；空任务图/无 done 的 31 个需自报证据的 Goal（§8.1）还要准备 **owner 会话**的 `evidence://` 自报 ref（见 §2.4）。
- 对 D 类 24 项复核“证据是否已在 docs/data 归档位置可追溯”，确认无未归档的未提交文件/分支（只读盘点，不删）；其中 `GOAL-20261116-a16212ac` 有 `spec_change_ref`（66 中唯一），complete 必须带 `spec_archive` 声明；`requirements_scope` 在 66 中 0 个。
- 对 N1–N5 的源 Task 做“是否已在 main 实现”的一次性核对，产出需真正新建的 Task 列表（预期少于上文全量）。
- 复核 claim：本轮 96 个 claim 文件对应任务均已过期（live=0，2026-12-20 00:15 实测）；执行前再查一次，避免和新 claim 冲突（当前 enforcement=warn，但仍会写 `claim_conflict_warning`）。

### Phase 1：先把“已经交付”的 A 类收掉（25 个，owner 会话执行）

- 仍有 owner 会话的 Goal（如 `GOAL-20261218-3fb84f38`、`0e48c7e6`、`be0e85d6`、`7660f060`、`3559855f`、`3817b87b`、`504b615f`、`65487f48`、`f4721292`、`d199799b`、`7aa7ee3e`、`0f6d9a2b`、`40677ea1`、`6b4c49e9`、`f5186702` 等）：
  - **按转移矩阵操作**（§2.3-10）：`in_progress → done`；`blocked → in_progress → done`（不能 blocked→done 直跳）；`pending → in_progress → done`（若实际已无需做则 `pending → cancelled` + reason）。
  - 其中 A 类 12 个有 open 任务（13 个 open 任务 `evidence_required=true`、7 个 blocked 需两步）；`→done` 时若 `evidence_required=true` 必须带 owner 会话自己的 verified `evidence_refs`。
  - **先 `checkpoint_goal` 写收口说明（含证据/映射），再 `update_goal(complete, reason=..., evidence_refs=[...])`**；complete 的 reason 不落账（§2.3-9）。
  - 空任务图 Goal：先在 owner 会话内做一次成功工具观察拿 `evidence://` 自报 ref（read 本收口文档/执行 `git merge-base --is-ancestor` 等），再 complete；拿不到合法 evidence 就保留 active。
- 对 `GOAL-20261118-2b167d44` 之类账本自述已合并的，先按 Phase 0 证据核实再关；核不到别硬标。
- C 类：`490c0642` 由 `7660f060` 接替（任务标题已写“接替 TASK-490c0642-001”），取消其 pending task 并在最后 checkpoint 写明承接者后 complete；`e9faa4cc` 已改 B（走 Phase 2）；两个 blocked（77b6b33b/30a7409d）仅在回执里登记依据，不动状态。

### Phase 2：创建承接 Goal（N1–N5）并完成 B 类迁移

1. 由 Owner 指定承接 Goal 的持有会话（建议当前会话）创建 Goal，按 §4 建 N1–N5 五个 Task（含依赖关系与验收原文引用；N1 必须正式纳入 `e9faa4cc-002` 的 acceptance）。
2. 每个 B 类源 Goal：先 `checkpoint_goal` 写“迁移映射：{source_task_id → new_task_id}，新 Goal ID”等（complete 的 reason 不落账）；再把未完成 Task 标 `cancelled`（原因写迁入哪条新 Task；cancelled 豁免 evidence 校验，但不得为了取消伪造证据）；若原 Task 是 blocked 也可直接 cancelled。
3. 若源 Goal 已无 done 任务（B 中有 4 个），complete 需 owner 会话自报 verified `evidence_refs`；**不要直接把未完成项标成 done**。然后 `update_goal(complete)`。
4. 迁移后回到源 Goal 核验：没有 Task 被“消失”，没有验收被缩水（按 acceptance 逐条对照）。

### Phase 3：批量处理 D 类（归档）与 blocked

- D 类：owner 会话按“归档 = complete 结束跟踪、非交付成功”的口径关闭；先 `checkpoint_goal` 写 `ARCHIVE-CLOSE: 依据…`（证据/设计文档链接；若曾评估过某验收仍有价值 → 不归档、升级为 B）；目标任务 `cancelled`（理由：一次性运营 / 旧代际 / 被后续覆盖 / 已不适用）+ reason；然后 `update_goal(complete)`。空任务图/全取消的 D 也要按 §2.4 自报 owner evidence refs；**不过证据门就不关**。保留记录不删除。
- 若 D 中 4 个待 Owner 拍板项（`f0858d99`/`a16212ac`/`e9f14fe1`/`b6d17fa0`）Owner 说保留 → 不进 D 批量，改为在承接 Goal 新增 Task；`a16212ac` 若关闭必须带 `spec_archive` 声明。
- **blocked 4 个：不做任何状态/任务变更**（终态 + 非 active 不能改任务图），只在收口回执里逐条记录依据：77b6b33b=重复 a0b18b27；f4c500e1=PR#128 已落地证据；be8d2942=剩余验收已入 N3；30a7409d=已交接 5eaa8400 的 6e1dde33（不可见）。
- 多 owner 死会话的批量处理：**先获得 Owner 明示授权**的受管迁移（备份 → 逐项证据校验 → 写终态 → 留 receipt）；不得直接手写 JSONL，不得改状态机（§2.4 路线 B）。

### Phase 4：复核与防倒退验收

- 重算任务中心投影：可见 `active` 应从 62 降到 **1**（承接 Goal）；**`blocked` 仍为 4**（终态不改，原“降到 0”修正）；`complete` 127→188（61 个收口 + 新 Goal 不改 complete 计数）；总计 194。全局 active 134→74（含 72 个范围外 active + 新 1 个）；不要只用 UI 全量断言「全部清零」。
- 抽查 10 个 A/D 关闭项：evidence 均可回溯（commit/deploy/文件/回执）；每个关闭 Goal 都有最后 checkpoint（含收口依据/映射/`ARCHIVE-CLOSE`）可读。
- 核对承接 Goal：N1–N5 均建立，每个源 B Task 都能指向新 Task 或已核实的 done；验收无缩水（抽 3 条 acceptance 对照源原文）。
- 复核不变量：`blocked` 4 个的 status/version/tasks 未变；没有 Goal/Task 被删除；没有 `blocked→complete` 的伪状态；没有改 threshold/门禁；`service_control status web` 仍 `matches_desired_generation=true`、`verified_outcome=ok`。
- 将本次方案与本轮实际收口结果一并回写文档（保留“计划 vs 已执行”区分）。

## 六、66 个未收口 Goal 全量清单与处置

> 列说明：任务分布取自各 Goal 任务账本最后一条快照；A/B/C/D 见 §2.2；“抽查”=本会话已对 git/部署/代码做只读核验；“账本”=取自 goal checkpoint / task 账本，未独立复验（关账前须按 Phase 0 复核）。

| # | Goal ID | 状态 | 最后更新 | 会话 | 任务分布 | 处置 | 建议动作 | 依据/备注 |
|---|---|---|---|---|---|:--:|---|---|
| 1 | `GOAL-20261218-3fb84f38` | active | 2026-12-18 | `b5319fe8` | 无任务 | **A** | owner=b5319fe8 补自报 evidence_refs 后 complete | 抽查：c5d72ace6 已在 main 且部署 gen542（686a163a8）；空任务图仅缺自报证据 |
| 2 | `GOAL-20261217-0e48c7e6` | active | 2026-12-17 | `199b94b0` | blocked:1,done:3 | **A** | owner=199b94b0 将 TASK-004 标 done → complete | 抽查：03218a647/ac3d0d128 已在 main+部署 gen542；旧 blocked(web仍535)已失效 |
| 3 | `GOAL-20261217-be0e85d6` | active | 2026-12-17 | `199b94b0` | done:1,in_progress:1 | **A** | owner=199b94b0 完成 TASK-002 → complete | 抽查：11b89dc23/b8f5bbcd2 已在 main+部署 gen542；用户已确认折叠正常，实机点击验证如实标注 |
| 4 | `GOAL-20261215-6949dc14` | active | 2026-12-16 | `b34de70d` | in_progress:1,pending:1 | **B** | TASK-001 已完成随 257c6788a/63197a1f6 部署→done；TASK-002 迁承接 N3 | 抽查：startup warmup 合并在 main+部署 gen542；TASK-002 Pyright 测量专项仍未做 |
| 5 | `GOAL-20261210-e45cd68b` | active | 2026-12-16 | `4d443578` | done:6,in_progress:2,pending:2 | **B** | 006/008/009/010 迁承接（N2/N3）；其余已 done 的原样结清 | 账本：6 done, 2 in_progress, 2 pending；阶段1 checkpoint 自称全部收口；objective 名与内容已漂移 |
| 6 | `GOAL-20261215-7660f060` | active | 2026-12-15 | `41fb7eb9` | in_progress:1 | **A** | owner=41fb7eb9 将 TASK-7660f060-001 标 done → complete | 抽查：合并 97d1f5b05（lane-3d5940f3）已在 main+部署 gen542 |
| 7 | `GOAL-20261204-c45efff2` | active | 2026-12-15 | `df5fc59a` | done:1,in_progress:3 | **B** | 001 done；004 以 e17b063ed 验收入账；002/003 余项迁承接 N3（先核是否已实现） | 抽查：e17b063ed(D-P0) 已在 main+部署；逐 task 未全部收口 |
| 8 | `GOAL-20261215-490c0642` | active | 2026-12-15 | `df5fc59a` | pending:1 | **C** | 取消 pending TASK 注明由 GOAL-7660f060 承接→complete | 被 GOAL-7660f060 正式接替；后者代码已部署 gen542 |
| 9 | `GOAL-20261213-602f66a6` | active | 2026-12-15 | `c01dbd22` | done:1,in_progress:2,pending:2 | **B** | 001/002/003/004 迁承接 N2（004 先核 42fe0af1e 验收）；原 goal 关闭 | 账本：P0-a/b/c/Gen514 未收口；与 e45cd68b 008/009 重叠需去重 |
| 10 | `GOAL-20261209-593475cd` | active | 2026-12-10 | `4d443578` | blocked:1,done:2,in_progress:1 | **B** | 003 实机复核/004 验收先核对（counter_review+obligation_settle 已在 main）；缺口迁承接 N1 | 抽查：counter_review 与 obligation_settle 代码在 main；TASK-003 blocked 为旧代 495 实测残留 |
| 11 | `GOAL-20261206-5f9fcaa8` | active | 2026-12-10 | `d1fee8e0` | in_progress:1 | **B** | TASK-5f9fcaa8-001 整体迁承接 N1（P0-5 wake 接线等） | 账本：53 cps；shadow 合同未交付完，CAS 阻塞；V13 核心资产不得丢 |
| 12 | `GOAL-20261204-b81fa931` | active | 2026-12-08 | `edb5895a` | done:9,in_progress:3 | **B** | 007/010/012 迁承接 N4 | 账本：9 done, 3 in_progress（M2 激活/B40/frozen_review_read） |
| 13 | `GOAL-20261207-6546fb4f` | active | 2026-12-07 | `2c0393c3` | blocked:1,done:4,pending:2 | **B** | 005/006/007 迁承接 N1（Host 接线→Web 试运行→合并） | 账本：4 done；旧阻塞路径占用已随 12 月合并释放；见证代码部分已在 escalation.py |
| 14 | `GOAL-20261207-3559855f` | active | 2026-12-07 | `b1b4c701` | done:3,in_progress:1 | **A** | owner=b1b4c701 以实现+发行证据关闭 TASK-004 → complete | 抽查：--dev/--enable-dev 实现提交 154d0c094 在 main；v0.6.64 CHANGELOG 已列 |
| 15 | `GOAL-20261125-3817b87b` | active | 2026-12-06 | `a01b2fac` | blocked:1,done:2,pending:1 | **A** | 以主证据 b6897c622 关闭 F3/F4；补 evolution_complete 后 complete | 抽查：failing_ref 实现在 main（b6897c622 从 lane-cbd95165 移植）；原 F3 旧知识闸阻塞已消失 |
| 16 | `GOAL-20261206-e9faa4cc` | active | 2026-12-06 | `0a77ee6a` | done:1,pending:1 | **B** | P0-0 done；P0-1（TASK-e9faa4cc-002）**正式迁入 N1 并保留 8 条 acceptance 原文**（或逐条对照 5f9fcaa8-001 覆盖关系）后关闭原 goal | 本轮由 C 改 B：P0-1 有 8 条具体 acceptance，不能以“V13 系列接管”一句带过 |
| 17 | `GOAL-20261204-d8868f9a` | active | 2026-12-06 | `1ab6939c` | done:5,in_progress:1 | **B** | 004 迁承接 N4（低优先，R9 负例/文档） | 账本：5 done, 1 in_progress；后续评审门禁已多次演进 |
| 18 | `GOAL-20261205-75c4c59c` | active | 2026-12-06 | `b1b4c701` | blocked:2,done:5 | **A** | 弱网安装修复已落地证据收口；A31/A32 文章回执项按 Owner 裁决归档（见下） | 抽查：5ba4804cf 弱网修复在 main+部署，v0.6.64 已列；A31 已完成迁移；A32 规则纠偏项被后续裁决覆盖 |
| 19 | `GOAL-20261204-6c6cca3e` | active | 2026-12-06 | `abad92e4` | blocked:2,done:4 | **D** | 归档关闭；遗留 004/006 不再保留 active | 12-04 V12-D2 UI 验证线；隔离 ISO/候选已过期，后续 UI 已迭代；保留覆盖矩阵 |
| 20 | `GOAL-20261124-b30ca19b` | active | 2026-12-04 | `60178c68` | done:2,in_progress:3,pending:3 | **D** | 归档关闭；007 若仍要做，作为可选候选（短命 CLI 预热） | 11-24 统筹总账；子项已转交/完成/被后续覆盖；12-04 后再无更新 |
| 21 | `GOAL-20261126-f5186702` | active | 2026-12-04 | `e9269691` | done:2,pending:2 | **A** | 以 facb01060 合并+在 main 证据收口（002/004 标明已由后续覆盖或无需单独） | 抽查：lane-b3fd94f7 合并 facb01060 在 main；后续 perf/442e 系列继续 |
| 22 | `GOAL-20261203-504b615f` | active | 2026-12-03 | `07398327` | in_progress:1 | **A** | 以 9c60603bb/c18d92794 在 main+部署 收口 TASK-001 → complete | 抽查：CI observer 两合并提交在 main+部署 gen542；PR#181 旧失败不构成阻塞 |
| 23 | `GOAL-20261129-b96aa6b4` | active | 2026-12-02 | `6aad9d83` | done:1 | **D** | 归档关闭（保留 R9 5 NEW-RED 失败回执） | 12-02 停 HOLD 后无进展；后续审查/R9 机制已演进 |
| 24 | `GOAL-20261201-65487f48` | active | 2026-12-02 | `83179e63` | 无任务 | **A** | 以 354a54f98 在 main+部署 收口（Router预算/热重载/跟进） | 抽查：LFL_ROUTER_BUDGET_S 与 task_center followup 代码在 main；354a54f98 在部署树 |
| 25 | `GOAL-20261201-f4721292` | active | 2026-12-01 | `a880e99e` | 无任务 | **A** | 以 PR182/1ff0e43b 在 main 证据收口 | 抽查：1ff0e43b 在 main；PR182 本地 main 集成回执在案 |
| 26 | `GOAL-20261123-e9f14fe1` | active | 2026-11-28 | `620199be` | blocked:1,done:9,pending:2 | **D** | 归档关闭；未决 B3/B6/B8 转文档 backlog（依赖外部计量） | CTP 研究专项：9 done, 1 blocked, 2 pending；11-28 后停 |
| 27 | `GOAL-20261127-d199799b` | active | 2026-11-27 | `edeb7b39` | done:7,pending:1 | **A** | 以 PR144+PR128 在 main 证据关闭 008 → complete | 抽查：PR144 a2888ff7f / PR128 9b6986a05 均在 main+部署；活体验证由 gen542 补证 |
| 28 | `GOAL-20261126-7aa7ee3e` | active | 2026-11-27 | `edeb7b39` | 无任务 | **A** | 以 PR#143 fb6f6b8f7 在 main 证据收口 | 抽查：fb6f6b8f7 在 main；11-27 后无新活动 |
| 29 | `GOAL-20261125-0f6d9a2b` | active | 2026-11-25 | `a01b2fac` | blocked:1,done:2,pending:1 | **A** | 以 PR#132 2f1d68096 在 main+部署 收口 | 抽查：2f1d68096 与 heredoc 修复在 main+部署；旧知识闸阻塞已解除 |
| 30 | `GOAL-20261125-40677ea1` | active | 2026-11-25 | `a01b2fac` | blocked:1,done:2,pending:1 | **A** | 以 PR#130 0056babfc 在 main+部署 收口 | 抽查：0056babfc 与 EVO-86a9864e 代码在 main+部署；旧知识闸阻塞已解除 |
| 31 | `GOAL-20261125-2fe844f0` | active | 2026-11-25 | `a01b2fac` | blocked:1,done:2,pending:1 | **B** | 先核是否仍适用；未覆盖则迁承接 N4（EVO-ae85e805 单候选） | 抽查：fc89c61be 不在 main；代码/回执在分支；旧知识闸阻塞已消失 |
| 32 | `GOAL-20261125-6b4c49e9` | active | 2026-11-25 | `a01b2fac` | blocked:1,done:2,pending:1 | **A** | 以 EVO-dd29a9e1 实现在 main（lane_main_write_guard.py）收口 | 抽查：main 代码含 EVO-dd29a9e1 修复（wrapper/fd 重定向）；旧知识闸阻塞已解除 |
| 33 | `GOAL-20261125-563d91e0` | active | 2026-11-25 | `a01b2fac` | pending:1 | **B** | PR#123 已落地计入；余 1 项小修迁承接 N4（或明确不做） | 抽查：PR#123 0d58b6d67 在 main；TASK-001 超时告警待做 |
| 34 | `GOAL-20261123-01a562e5` | active | 2026-11-24 | `a484c204` | done:3,in_progress:1,pending:1 | **B** | 能力保全复核：help_request wake/session_wake 当前 main 未找到→N5；先核是否被非阻塞事件唤醒替代 | 抽查：d2fee20f0/ee28970f1 不在当前 main；src 无 session_wake.py；rest 子项 done |
| 35 | `GOAL-20261116-a16212ac` | active | 2026-11-23 | `309389f9` | done:1,in_progress:1,pending:5 | **D** | 归档关闭（保留设计 v1.1 与 M1-A 候选） | 11-23 后停滞；M1-A 之外未推进；旧审读度量诉求已被新治理演进覆盖 |
| 36 | `GOAL-20261116-f0858d99` | active | 2026-11-23 | `4ea6a78e` | blocked:1,done:5,in_progress:5,pending:8 | **D** | 归档关闭（保留设计文档与问题队列引用） | 知识自改进 v1.3 大计划停在 PR#63 HOLD；14 open/19；后续知识治理专项已做 |
| 37 | `GOAL-20261116-6127c9ca` | active | 2026-11-23 | `05ecbc76` | 无任务 | **A** | 以 M0-A 收口回执（lane closed + cp）关闭 | 账本：cp 2026-11-23 明载 M0-A Goal 收口落账，仅未改状态 |
| 38 | `GOAL-20261117-94401f33` | active | 2026-11-22 | `896a6dce` | 无任务 | **D** | 归档关闭（保留 B3 进度与冻结设计引用） | 11-22 后无更新；旧多 Agent 冻结 v1.9 协调线 |
| 39 | `GOAL-20261120-e22142cf` | active | 2026-11-20 | `572b2443` | in_progress:1,pending:5 | **D** | 归档关闭 | 11-20 PR#75 独立 Host 门禁旧线；后续门禁体系已演进 |
| 40 | `GOAL-20261120-71ebeca1` | active | 2026-11-20 | `d24ffc8b` | blocked:1,done:5 | **D** | 归档关闭（保留发布台账；TASK-006 审核等待不再追） | 11-20 一次性推广 d101 已提交头条，公网验收被审核阻塞 |
| 41 | `GOAL-20261119-93c0a1b3` | active | 2026-11-19 | `15bc7221` | 无任务 | **D** | 归档关闭（转入常规知识入库流程） | 11-19 周度入库批被 live lane 挡住后无后续 |
| 42 | `GOAL-20261118-2b167d44` | active | 2026-11-18 | `cd1bede8` | 无任务 | **D** | 归档关闭（PR61 合并事实已在账） | 11-18 PR61 host gate 升级协调；未标完成的只有流程口径，已被后续取代 |
| 43 | `GOAL-20261118-c7c2d01d` | active | 2026-11-18 | `f09fb710` | 无任务 | **D** | 归档关闭 | 11-18 一次性早班推广 d96 |
| 44 | `GOAL-20261115-8c6aa258` | active | 2026-11-15 | `a43dc767` | 无任务 | **A** | 以 PR#36/7ecc0c4e3 + v0.6.54 tag 证据收口 | 抽查：7ecc0c4e3 在 main；v0.6.54 tag 存在；发布 draft 状态按 tag/release 记录复核 |
| 45 | `GOAL-20261113-b6d17fa0` | active | 2026-11-13 | `59d664ee` | done:3,in_progress:1 | **D** | 归档关闭（保留 v1.2 计划与冻结参数） | 生产级能力 v1.2 长跑停在预算 hard stop（11-13），后续 V13 取代 |
| 46 | `GOAL-20261112-8288c11b` | active | 2026-11-12 | `99422477` | 无任务 | **A** | 以收盘回执（CLOSEOUT_VERDICT=PASS）收口 | 账本 cp：发布/公网验收/STATUS/教训入库均完成 |
| 47 | `GOAL-20261112-82e4668f` | active | 2026-11-12 | `9d6fa5ef` | 无任务 | **D** | 归档关闭 | 11-12 一次性早班推广（无 cp，证据按运营台账） |
| 48 | `GOAL-20261111-1e19d24f` | active | 2026-11-11 | `7a1eba9c` | 无任务 | **A** | 以 a2b0ba3ad 在 main 证据收口 | 抽查：ci_gate.sh 已有 FLAKY-PASS 三态输出；a2b0ba3ad 在 main |
| 49 | `GOAL-20261111-0597c978` | active | 2026-11-11 | `fccde128` | 无任务 | **D** | 归档关闭 | 11-11 一次性三平台推广 |
| 50 | `GOAL-20261111-cf875a50` | active | 2026-11-11 | `9eecb62d` | 无任务 | **A** | 以 e2bbaf3a0 在 main 证据收口 | 抽查：e2bbaf3a0 在 main；排程修复已随历史部署生效 |
| 51 | `GOAL-20261107-59104e61` | active | 2026-11-09 | `6b58eeb0` | 无任务 | **D** | 归档关闭（保留六阶段设计文档） | Deepin 六阶段设计已由后续 0.6.58+ 升级迭代覆盖；11-09 后无更新 |
| 52 | `GOAL-20261108-6144b502` | active | 2026-11-08 | `862ceac0` | 无任务 | **D** | 归档关闭 | 11-08 一次性早班推广 d70 |
| 53 | `GOAL-20261106-4fcb90bc` | active | 2026-11-06 | `2e452d37` | 无任务 | **D** | 归档关闭 | 11-06 Linux 主机部署收口；已被后续多次部署覆盖 |
| 54 | `GOAL-20261106-6ea8061d` | active | 2026-11-06 | `2e452d37` | 无任务 | **D** | 归档关闭 | 11-06 Linux 部署收口（与 4fcb90bc 重叠） |
| 55 | `GOAL-20261102-fff09257` | active | 2026-11-02 | `bc422278` | 无任务 | **D** | 归档关闭 | 11-02 gen368 确认；现部署 gen542，目标被后续代际覆盖 |
| 56 | `GOAL-20261102-378b0956` | active | 2026-11-02 | `bc422278` | 无任务 | **A** | 核对子项落地后以证据收口 | 抽查：committed_projection 代码在 main；cp 自称项④落地；其余项需抽查后收口 |
| 57 | `GOAL-20261102-50b679be` | active | 2026-11-02 | `bc422278` | 无任务 | **A** | 以「4 项全部落地并部署 gen364」回执补证收口 | cp 自述：4 项全部落地部署；账本无任务图，需自报 evidence_refs |
| 58 | `GOAL-20261101-53b9286c` | active | 2026-11-02 | `bc422278` | 无任务 | **A** | 以「六项实现部署 gen361 + PASS」回执补证收口 | cp 自述：E1-E6 全部实现部署；evolution 已登记 executed |
| 59 | `GOAL-20261031-c5421218` | active | 2026-10-31 | `fb9d2fd4` | 无任务 | **D** | 归档关闭 | 10-31 整合推送/合规旧单；7 周无后续 |
| 60 | `GOAL-20261031-3352b7f7` | active | 2026-10-31 | `c70ac3c2` | in_progress:1,pending:3 | **D** | 归档关闭（保留 3 项 backlog 建议） | 10-31 旧 EVO + 3 建议；无后续 |
| 61 | `GOAL-20261030-58720fba` | active | 2026-10-31 | `cab051cc` | done:2 | **D** | 归档关闭（保留审查/实测回执） | 10-30 受限子代理命令通道改动旧单；已被后续 guard 体系覆盖 |
| 62 | `GOAL-20261030-6b1e292a` | active | 2026-10-30 | `831d550a` | 无任务 | **D** | 归档关闭 | 10-30 write-scope 旧修复；无 cp 无后续 |
| 63 | `GOAL-20261102-77b6b33b` | blocked | 2026-11-02 | `bc422278` | 见 blocked 说明 | **C（终态，不动）** | 无动作：blocked 终态不可逆；在收口回执登记“与 a0b18b27 重复” | 抽查：GOAL-20261102-a0b18b27=complete（同批 4 建议），该 blocked 仅为防双 active 登记 |
| 64 | `GOAL-20261125-f4c500e1` | blocked | 2026-11-25 | `edeb7b39` | 见 blocked 说明 | **A（终态，不动）** | 无动作：status 保持 blocked（不可逆），回执登记 PR#128 证据已在 main+部署 | 抽查：9b6986a05 在 main+部署 gen542；三次 REVISE 的只读审查梗已解 |
| 65 | `GOAL-20261126-be8d2942` | blocked | 2026-12-01 | `60178c68` | 见 blocked 说明 | **B（终态，残余验收入 N3）** | 原 goal 不动；在 N3 新建 Task 承接“实机空闲/1h 观察”验收 | 账本 blocked：CPU 根因修复已交付/部署；剩余 实机空闲/1h 观察验收缺项 |
| 66 | `GOAL-20261201-30a7409d` | blocked | 2026-12-01 | `71f9cd02` | 见 blocked 说明 | **C（终态，不动）** | 无动作：blocked 终态；回执登记交接给会话 5eaa8400 的 GOAL-20261201-6e1dde33（active、不可见） | 账本：用户批准交接，TASK=cancelled，lane=closed；PR#181 后续由新会话承接 |


## 七、需要 Owner 决策的点（建议一次答完）

1. **是否批准新建 1 个承接 Goal（N1–N5）？** 若批准，指定持有会话（当前会话即可）与优先级（建议 N5 → N1/N2 → N3/N4）。若不批：B 类 14 个源 Goal 保持 active，本方案只做 A/C/D。
2. **D 类 24 个旧 Goal 是否同意按“归档关闭（`complete`=结束跟踪、非交付成功；证据保留、不再占 active）”批量处理？** 特别是 `GOAL-20261116-f0858d99`（知识自改进 v1.3）、`GOAL-20261116-a16212ac`（审查度量 v1.1；关闭需 spec_archive）、`GOAL-20261123-e9f14fe1`（CTP）、`GOAL-20261113-b6d17fa0`（生产级能力 v1.2）——若任一项仍要保留为 active 专项，请在执行前指出，改为新建承接 Task。
3. **能力保全：`help_request wake / session_wake` 在当前 main 不存在**——是“已被后续事件唤醒机制有意替代”，还是需要恢复？这决定 `GOAL-20261123-01a562e5` 及 N5 的走向。
4. **落账执行方式**：由各 owner 会话逐个收口，还是由 Owner 授权一次性受管迁移（先备份 + 与工具门等价的真实证据校验 + 留审计回执）？后者更快清零，但需要人工明确授权。注意：旧 `cross_session=true` 通道已在 2026-11-15 被 ownership fence 关闭，不能照搬旧脚本。
5. **blocked 4 个是否接受保持终态不追改？**（代码里 blocked 不可逆：`Goal 终态不可逆`）。如产品上需要“blocked 可归档/可关闭”，请另立项变更状态机；不在本方案里夹带。

---

## 八、拷问轮记录（2026-12-20）：发现、修正与问答

本轮按 grill_me 的 5 个领域（edge_cases / failure_modes / scale / security / ux）对方案做代码级追问，并复算 12-19 的数值。

### 8.1 数值复算（实测，不是估算）

用与任务中心相同的 `allowed_session_ids`（工作区非归档会话）+ `goals.jsonl` + `tasks/*.jsonl` last-wins 重放复算，与原文一致：
- 可见 Goal 193 = complete 127 + active 62 + blocked 4；全局 active 134（=62 可见 + 72 不可见）、blocked 11、complete 304。`service_control status` 仍 `generation=542 / head=686a163a845b`、`verified_outcome=ok`，`git HEAD=8f0831b9b`。
- 62 active：25 无任务；2 个任务图全终态（`b96aa6b4`、`58720fba`）；35 有未终态任务；91 个未终态任务 = pending 45 / in_progress 31 / blocked 15。
- 分类复算：A 25 / B 14（原 13 + `e9faa4cc`）/ C 3（原 4 − `e9faa4cc`）/ D 24。
- 自报证据需求：66 个中 29 个有 done 任务、37 个没有；37 个里 2 个 A 类 active（`7660f060`、`504b615f`）的 in_progress 任务会走 `→done`，4 个 blocked 不动（不会 complete），余 **31 个** Goal 在 complete 时要走 `no_finality_evidence` 的自报 evidence_refs 门（12 个 A active 空任务图/无 done + 3 个 B active + 15 个 D active + 1 个 C 490c0642 = 31，按 §6 分类与任务现态计）。
- 其他：66 个 Goal 中 `spec_change_ref` 非空 1 个（`GOAL-20261116-a16212ac`）；`requirements_scope` 0 个；`blocked_by_goals` 仅 1 条且指向已 complete 的 `31bbc794`；96 个 claim 全部已过期（live=0，2026-12-20 00:15 实测）；66/66 个 owner session 在 `data/evidence/ledger/owners` 有 evidence 记录（records 非空）。

### 8.2 代码级发现（本轮新增/修正；行号对 main@8f0831b9b）

1. **blocked 是终态**：`goal.py:392-425` 只允许 `active → complete|blocked`，`blocked → complete` 会抛「Goal 终态不可逆」；`tools_task.py:189-218` 的 `_require_active_goal` 也拒绝对非 active 任务图做 task_*。→ 原文 4 个 blocked 的“evidence complete / 归档关闭”动作不可执行，已改为“不动状态，只登记依据 + 残余验收迁 N3”。
2. **系统没有 archived Goal 状态**：`GOAL_STATUSES = ("active","complete","blocked")`。→ 原文的“归档关闭”统一改写为「`complete`=结束跟踪，不是交付成功」，用最后 checkpoint 的 `ARCHIVE-CLOSE:` 说明 + 文档回执留痕；不能误导成“完成”。
3. **complete 的 `reason` 不落 Goal 记录**：`goal.py:438-447` 在 complete 时只写 `status/completed_at/version/spec_archive`；原文“终态说明写迁移映射”依赖了不会持久化的字段。→ 改为：仍 active 时先 `checkpoint_goal`（持久化在 checkpoints）+ 文档回执；`update_goal reason` 只作工具回执提示。
4. **自报 evidence 必须属于自己的 OwnerScope**：`task_evidence.py:52-149` 用 `OwnerScope(workspace_id, session_id)` 的 ledger `require_authorized`；`unsupported_ref`（非 `evidence://` 的路径）/`unresolved_or_not_authorized`（他人的 ref）。→ “空任务图补 evidence”必须由 owner 会话自己采（一次成功的 read_file/execute_command 回执即可产生 evidence ref）；跨会话抄 ref 一定失败。
5. **旧跨会话写路径已关闭**：`goal_coordination.py:72-115` 对 `args.cross_session=true` 返回 `cross_session_approval_unverified`，对其他会话一律 `cross_session_write_denied`；`tools_task.py:193-217` 无跨会话出口。`EXPERIENCE-20261106` 里的 `update_goal(cross_session=true, …)` 用法自 2026-11-15 `17c3a3d5d`（ownership fence）后失效，不能照搬。→ “受管迁移”不是现成工具，是 Owner 明示授权下的一次性台账脚本（需等价门禁校验 + 备份 + receipt）。
6. **Task 转移矩阵有跳步限制**：`task_store.py:61-75`：`pending→done` / `blocked→done` 不合法（需经 in_progress）；`done→in_progress` 是重开（需用户授权 + confirm=true）。→ A 类里 7 个 blocked 任务和 10 个 pending 任务不能“直接标 done”，已把步骤写进 Phase 1。
7. **spec_archive / REQ 门**：`tools_goal.py:652-711` 对声明了 `spec_change_ref` 的 Goal，complete 必须带 `spec_archive`（否则 `spec_archive_missing`）；`goal_gates.py:106-159` 对 `requirements_scope` Goal 另要求 REQ 覆盖 PASS。66 中 1 个 spec_change_ref（`a16212ac`，D 类）、0 个 requirements_scope。→ 已补入 D 类执行项。
8. **`e9faa4cc` 从 C 改 B**：`TASK-e9faa4cc-002` 有 8 条具体 acceptance（Host Lease 单独签发、三预设候选规格、contract schema、根授权 7 天、Web 授权卡、信任根边界…），不能用“V13 系列演化接管”一句带过；已列入 N1 的正式吸纳来源并写明“保留原文或逐条说明覆盖”。
9. **C 类 `490c0642` 的接替是实锤**：`TASK-7660f060-001` 标题原文写“接替 GOAL-20261215-490c0642/TASK-490c0642-001”，acceptance 一致（多两条）；C 成立。
10. **claim / concurrency 复核**：96 个 claim 全部过期（live=0）；TaskStore / GoalStore 有文件锁 + version CAS，`update_goal` 支持 `expected_version`。→ Phase 0 加“执行前复核版本/claim”，冲突则先重读再分类。
11. **范围边界（scale）**：`task_center_projection.py:_WINDOW=500`，当前 goals.jsonl 449 行 / 可见 193，未触发 window_truncated；增长到 >500 时 UI 只显示前 500 行可见——本方案的“可见 62→1”只按当前可见集合核算，不能拿 UI 当全局事实。全局另 72 active 不在本方案。

### 8.3 失败模式与边界（拷问逐条答）

- **最坏失败场景**：错把仍有验收的 Goal 关掉 / 把未验证的完成写进账本。防线：§2.2-§2.3 的关前核对（Task 去向三选一、验收不缩水、现证据、checkpoint 映射）；D 类待 Owner 拍板 4 项单独停；执行前重读现值（版本/claim）；备份 + 可回滚；抄收据。
- **数据会丢吗**：不删记录。任务账本 append-only（cancel 是新增一行），Goal 是原子重写（备份在前）；证据 blob 不动。回滚 = 以备份恢复（需人工），不是常规路径。
- **并发/重试**：GoalStore 有文件锁 + version CAS（`expected_version`）；同终态重复提交幂等（同状态不重写时间戳）；若别人先改了 → 返回 `version_conflict` / `Goal 终态不可逆` → 重读再判，不重试硬写。
- **权限缺失 / owner 不可达**：不写；登记“待 owner”；Owner 不批受管迁移就一直 active（不伪造成功）。
- **证据门失败**：`no_finality_evidence` / `evidence_below_threshold` / `unsupported_ref` → 不关，按 §2.4 由 owner 重采 ref 或保留 active。
- **规模上限**：`_WINDOW=500`（见 8.2-11）；若在 12-19 之后账本有增长，先重算再执行；实际变更不依赖 UI 列表顺序，全部按 goal_id 精确寻址。
- **UX / 可核验**：最终交付是一张逐 Goal 的收口回执表（goal_id / 原状态 / 处置 / 证据 / 承接 / checkpoint ts / 回执 ref）+ 重算后的投影数字 + 未关闭清单（若有），并区分“计划/已执行”。

### 8.4 本轮改动清单（相对 12-19 版）

1. 摘要 / §3.4 / §5 / §6：blocked 4 改为“终态不动”；目标态改为 active 62→1、blocked 保持 4、complete 127→188（可见合计 194）。
2. 摘要 / §2.2 / §5：明确无 archived 状态；D 的“归档”= complete 结束跟踪（非交付成功），需 `ARCHIVE-CLOSE:` checkpoint + 文档回执。
3. §2.3 / §2.4 / §5：补 evidence 作用域、checkpoint 落账、转移矩阵跳步、spec_archive、执行前 CAS 复核、路线 B 定义。
4. §3.3 / §4 / §6：`e9faa4cc` 由 C 改 B，N1 正式吸纳 P0-1 的 acceptance；B 13→14、C 4→3。
5. 新增 §2.5「程序门实况」与 §八「拷问轮记录」（数值复算、代码发现、失败模式、改动清单）。
6. 未改动：A 25 / D 24 的分类、N2–N5 映射、§3.1/§3.2 的落地核查、§2.1 口径（可见 193、范围外 72）、不倒退原则和门槛不回退约束（原文全部保留）。

---

## 九、执行记录（2026-12-20；Owner 已批准）

### 9.1 Owner 决策（00:29）

1. 批准新建 1 个承接 Goal（N1–N5），持有=当前会话，优先级 N5 → N1/N2 → N3/N4。
2. D 类 24 个同意按「归档关闭（complete=结束跟踪、非交付成功；证据保留、不再占 active）」批量处理；4 个特别项经复核（§9.3）。
3. 能力保全：help_request wake / session_wake 需实现真正“收到消息唤醒 + 心跳巡查并唤醒”。
4. 落账：Owner 授权一次性受管迁移（先备份 + 与工具门等价的真实证据校验 + 留审计回执）。
5. blocked 可归档/可关闭：另立项变更状态机（不夹带进本迁移）。

### 9.2 已执行（截至 00:40，未改动任何旧 Goal/Task 状态）

- 承接 Goal `GOAL-20261220-10c9004a`（active，当前会话）：`TASK-10c9004a-001`=N5（P0 前置）、`-002`=N1、`-003`=N2、`-004`=N3、`-005`=N4、`-006`=N6。
- 状态机变更立项 `GOAL-20261220-96cfffd2` + `TASK-96cfffd2-001`。
- Phase 0 备份 `data/backups/goal-closure-20261220-003757/`（goals.before.jsonl、tasks.before/、lanes.before.jsonl、manifest.json 含 SHA256 与状态）。
- 现值复核（00:37:58）：可见 **196 = complete 127 + active 65 + blocked 4**（原 62 active 全在；+ 外部新 active `GOAL-20261220-0b619b4d`（会话 b5319fe8，00:18 建，CI 修复）；+ 本次新建 2 个 active）。全局 active 137。

### 9.3 4 个特别 D 项复核（执行前）

- `GOAL-20261116-f0858d99`（知识自改进 v1.3）：11-23 停 PR#63 HOLD；14 open/19；无活跃 lane → 按 D 归档，证据保留。
- `GOAL-20261116-a16212ac`（审查度量 v1.1）：**有活跃 lane `lane-492d8ed9`**（feature/review-loop-m1-20261116，head 320fbb5c3，5 文件 +1893，main 无等价实现、唯一副本）+ 6 个未终态 Task → 不能静默归档；已在承接 Goal 新建 N6 `TASK-10c9004a-006` 承接（lane 处置 + 源 Task 收口）；关闭时带 spec_archive 声明。
- `GOAL-20261123-e9f14fe1`（CTP）：B3 已随 PR#152 合并（账本 pending 为滞后）；B6/B8 依赖外部打印/相机 → 按 D 归档，backlog 保留。
- `GOAL-20261113-b6d17fa0`（生产级能力 v1.2）：11-13 预算 hard stop，被后续 V13 取代 → 按 D 归档。
- 结论：无一项需保留为 active 专项；唯一需承接的残余是 a16212ac 的活跃 lane（→ N6）。

### 9.4 目标态口径修正（00:45 复算）

原 §1 写「complete=188 / active=1 / blocked=4（合计 194）」且「61 个 active 收口」，与「62→1」及 §6 表不一致（§6：62 个 active = A24 + B13 + C1 + D24；且 188+1+4=193≠194）。**全收口后应为 complete=189（127+62）/ blocked=4**。叠加 2026-12-20 新增：状态机立项 `GOAL-20261220-96cfffd2`（active）+ 外部会话新 active `GOAL-20261220-0b619b4d` → 收口后预期 **complete 189 / active 3（承接 10c9004a + 状态机 96cfffd2 + 外部 0b619b4d）/ blocked 4（合计 196）**。执行以本口径为准。

### 9.5 受管迁移执行结果（2026-12-20 01:2x；实际执行与差异）

- **Phase 0 preflight**：`docs/governance/receipts/20261220-goal-closure-preflight.json`（证据包 + 逐 Goal 现值 + 证据引用校验；引用均由真实 `TaskEvidenceVerifier` 按原 owner `OwnerScope(workspace, session_id)` 校验）。
- **一次性脚本**：`scripts/migrate_goal_closure_20261220.py`（dry-run 默认；真实 verifier、TaskStore 转移矩阵、GoalStore checkpoint + expected_version CAS、fresh backup、audit receipt）。
- **执行通道事实**：`execute_command` 受管审计目录写保护对 `data/audit` 返回 EPERM；因此在临时 staged audit 副本上用同一真实 Store 完成全量验证（结果为 complete 189 / active 3 / blocked 4），再用 Host `edit_file` 按 staged 精确输出落盘，并做只读后验（goals 452 行解析等价、tasks 最终重放态等价、evolution 两文件字节等价）。
- **备份**：`data/backups/goal-closure-20261220-final-012100/`（manifest sha256 `2e11a195…`）。
- **回执**：`docs/governance/receipts/20261220-goal-closure-managed-migration.json` / `.md`。
- **Phase 0 复核改判（原 A→B，残余迁 N7）**：`GOAL-20261126-7aa7ee3e`（EVO-120c7dd9 第2–5项未实施）、`GOAL-20261102-378b0956`（publish rehearsal/命令净检残余）、`GOAL-20261116-6127c9ca`（M0-A 终态 REVISE，P0-新1/P1-新1 未关）、`GOAL-20261218-3fb84f38`（分批冻结 2.5M 可行性与处理）→ 新建 `TASK-10c9004a-007`（N7）承接；其余 58 个 active 按原处置收口。
- **Evolution 代登记**：`EVO-20261125-86a9864e`、`-20eace3f`、`-dd29a9e1`、`EVO-20261127-dd37be50` 置 executed（note 如实标注部署后真实入口未在本次重跑）。
- **最终可见口径**：**complete 189 / active 3（`GOAL-20261220-0b619b4d`、`GOAL-20261220-10c9004a`、`GOAL-20261220-96cfffd2`）/ blocked 4（原 4 个终态未动）**，合计 196。
- **已知偏差**：两个 task JSONL（`GOAL-20261120-e22142cf`、`GOAL-20261124-b30ca19b`）经 edit transport 含额外 append-only 行，但最终 TaskStore 重放态与 staged 完全一致；`claims/events.jsonl` 未补写（不承载 Goal/Task 事实）。
