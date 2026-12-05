# V12-D9 回执：最终答案截断的权威可接续事实 + 截断事实 generation/序号绑定

- Lane：`lane-e5a581c8`（worktree `.worktrees/longrun-l01-l02-20261204`，分支 `fix/longrun-l01-l02-budget-migration-20261204`）
- 登记：`lane_update` v14 → **v15**（51 路径；新增 `run_finalizer.py`、本回执、新契约测试；核验无其它活跃 Lane 占用 `run_finalizer.py`——仅历史 abandoned `lane-ade617b6` v18 曾登记）
- base main：`d93d964e3`（未前进）；候选 HEAD：`67311caf7`（**未提交**，本轮为工作树增量）
- 真实模型：`minimax/MiniMax-M4`；会话 `df5fc59a-8e70-4a5d-b161-72c252c3bc7f`；Goal `GOAL-20261204-c45efff2`
- 边界：未启动候选服务、未改生产 data、未重启；只写本 worktree + 隔离 tmp；B/C/D2 路径零写入；无 Host Lease → 未提交/未独审/未 R9/未 push/未合并/未部署

## 1. 本轮真实缺口（RED 实测，实现前）

| 缺口 | 证据 | 归属 |
|---|---|---|
| 最终答案 length/max_tokens 截断：`run_finalizer` 只写 message metadata + artifact，**无 durable `llm.truncation_partial`、无精确回读** → 无权威可接续事实（B 只能 HOLD） | D8 §6 第 1 条；`run_finalizer._persist_turn` 只做 `_capture_truncation_artifact` + metadata | D（本轮补齐） |
| `llm.truncation_partial` **无 `run_generation`** → 记录侧取"会话最新一条"，跨代串扰风险；旧格式事实可能被误接续 | D8 §6 第 2 条；`truncation_continuation_facts` 旧实现 `max(events, key=seq)` | D（本轮补齐） |

实现前 RED（新契约文件）：**19 failed, 2 passed**（2 passed = 基线保持项：已取消不写交接、异常类导出）。

## 2. 最小修复（只写 D 路径，不新建平台/调度层/账本）

1. `run_finalizer.py`（新登记）新增 `capture_final_answer_truncation(...)`：
   - 只在**模型自己的最终答案**被供应商以 length/max_tokens 结算时生效；完整源（原始文本 + 允许保存的推理部分 + `provider_replay`）先落 artifact，再**精确回读**（sha256 + 字节 + `partial_sha256` 三重一致），随后写一条 durable `llm.truncation_partial`（`scope=final_answer`、`executed=false`、`declared_count=0`、**绑定原 generation / round / operation**）。
   - fail-closed：未知 generation（`run_generation_unknown`）、仍有工具声明（`tool_declarations_present`）、终答不是模型正文（`final_answer_not_model_content`）→ **不写事实**（保持 HOLD）；完整源写不出 / 回读不一致 / WAL 活跃时事实未落盘 → 置宿主 `_truncation_receipt_undurable`（不宣称已保存、不得写可接续交接）。
   - 不派发任何工具、不执行截断 JSON、不重放已结算副作用、不刷新任何预算。
2. `run_finalizer._persist_turn`：存在权威采集回执（`status=known` + 同 sha + 非空 artifact_ref）时**复用同一 artifact**，不重复写完整源、不写第二条事实；否则保持原行为（metadata + artifact，无 durable 事实 → 仍 HOLD）。
3. `tool_cycle._capture_truncated_partial_source`（轮中截断）：事实新增 `run_generation` / `operation_id` / `scope=tool_declarations`（缺失一律字面量 `unknown`）。
4. `run_yield_handoff.py`：
   - `truncation_continuation_facts(..., generation="")`：**按原 generation 选取**；未给 generation → `unknown`（`truncation_generation_unknown`）；本 generation 无事实但存在无 generation 绑定的旧格式事实 → `unknown`（`truncation_fact_generation_unknown`，**旧格式永不权威**）；本 generation 无事实且无旧格式 → `absent`（`no_truncation_fact_for_generation`）。输出新增 `run_generation`/`operation_id`/`scope`/`round`。
   - 写盘闸 `_handoff_facts_problem`：截断交接事实必须 `run_generation == origin_run_generation`（非 unknown）且 `fact_seq` 为正整数，否则 `truncation_facts_not_authoritative`。
   - 接续闸（新增，全部 fail-closed）：`continuation_truncation_generation_unknown` / `continuation_truncation_generation_mismatch` / `continuation_truncation_fact_unavailable` / `continuation_truncation_fact_changed`（事实序号或精确源引用与交接不一致）；**新鲜回读改为以复核后的 live 事实为准**；blocked 回执条数复核不变；接续事实的 `truncation` 块改用 live 权威事实 + `fresh_readback` + `blocked_receipt_count` + `blocked_receipts_durable=true`。
5. `engine.py`：run 末、写交接**之前**（且在 `cancel_session` 之前）对「模型终答 + `resp.truncated` + 无工具声明 + `_run_end_reason=completed`」采集最终答案截断事实；`_record_truncation_yield_handoff` 与 `_record_round_boundary_handoff` 默认扫描均传当前 generation；`_reset_run_buckets` 每 run 归零 `final_answer_truncation_capture`。
6. `runstate.py`：新增 per-run 字段 `final_answer_truncation_capture`。

唯一性：一个 run 终态仍只写**一条**可接续 `run.yield_handoff`（既有 `bucket.yield_handoff_recorded` 幂等标记，本轮新增测试钉住「轮中 + 终答两次截断 → 仍只有 1 条交接」）。

## 3. 证据（`PYTHONPATH=$PWD/src`，root `.venv/bin/python`，全部 exit 0）

- 新契约 `tests/unit/test_longrun_final_answer_truncation_contract.py`：**22 passed**
  - 含**真实两段 run 端到端**（`test_final_answer_truncation_continuation_completes_original_task`）：截断终答 → 受管入口 `issue_continuation_claim` 签发 → 新 generation 携带凭据接续 → **第二段 run 真实产出最终回答**（不以 attach 成功冒充完成）；断言 `effective_round_budget < 原 8`（原预算扣除已用轮次、不刷新）、`budget_reset_allowed=false`、`resumes_unfinished_only=true`、已执行工具不重做（`tool.calls == 1`）、截断 JSON 不执行。
  - 含回读不一致 → 不写交接 + `truncation_source_not_durable`；跨代事实忽略；旧格式事实永不权威；事实序号变化拒绝；已取消不写交接；generation/工具声明/非模型正文 → 不写事实。
- D8 契约 `tests/unit/test_longrun_unified_continuation_contract.py`：**27 passed**（数量不变；仅按新契约补 fixture 的 `run_generation`/`operation_id`/`scope` 与 contextvar 绑定）
- 定向回归（`tests/unit/test_longrun_*.py` + `test_max_iterations_fix` + `test_glm_busy_1305_retry` + `test_model_fallback` + `test_fallback_capability_floor`）：**384 passed, 2 skipped**（D8 基线 362 + 本轮新增 22；2 skip = 真实 B 探针，不计通过）
- `ruff check`（engine / runstate / run_finalizer / run_yield_handoff / tool_cycle / 两个契约测试）：**All checks passed**
- B 侧现有联合基线（**只读**跑 B worktree，组合树由 B 测试自建于 tmp；跑前后 `git status --porcelain` 逐行一致 = 零写入）：
  - `test_yield_continuation_joint_e2e.py::test_yield_continuation_joint_e2e` **PASSED**（D 真实引擎 + B 真实队列/凭据/派发，含 D9 改动）
  - `test_overload_handoff_joint_d_source.py::test_d4_joint_contract_xfail_becomes_xpass` **PASSED**
  - `test_overload_handoff_joint_d_source.py::test_joint_d_real_source_with_b_real_web` **FAILED — B 侧自身缺口，与 D9 无关**：`src/llm_loop/web/overload_handoff.py`（mtime 23:00）在 `establish_direct_handoffs` 内 `from llm_loop.web.yield_continuation import ...`，但该测试的 `_B_WEB_FILES`（mtime 21:43）未 overlay `yield_continuation.py`，而 D 的 src 无此文件（B 新增模块）→ `ModuleNotFoundError`。已发 help 通知 B6，未改 B 任何文件。

## 4. 给 B 的接口变更（同一权威契约，不抢写 B 路径）

1. **`llm.truncation_partial` 新增字段**：`run_generation`（原 generation，缺失=unknown）、`operation_id`（原 operation=`human_turn_queue_id`，缺失=unknown）、`scope` ∈ {`tool_declarations`,`final_answer`}、`round`；最终答案截断的 `settlement="provider_settled_length_final_answer"`。
2. **最终答案截断现在有权威可接续事实**（此前只能 HOLD）：条件 = durable 事实 `readback_verified=true` + `executed=false` + `artifact_ref`/`partial_sha256` 非空 + `run_generation` 绑定 + 全部声明（终答为 0 条）已证明未执行 + 义务已结算 + 未取消。
3. **接续侧新增拒绝 token**（`YieldContinuationRefusedError`，run 终态 failed、零模型调用、零工具）：`continuation_truncation_generation_unknown` / `continuation_truncation_generation_mismatch` / `continuation_truncation_fact_unavailable` / `continuation_truncation_fact_changed`；写盘侧 `truncation_facts_not_authoritative` 判定收紧（必须绑定原 generation + 正整数事实序号）。
4. **接续事实 `truncation` 块改以 live 权威事实为准**（含 `run_generation` / `fact_seq` / `scope` / `operation_id` / `fresh_readback` / `blocked_receipt_count` / `blocked_receipts_durable=true`）。
5. 旧格式截断事实（无 `run_generation`）**永不**可接续——B 侧不得为旧事实建可派发接续项。
6. 其余 D8 契约不变：三类 origin 同一 `run.yield_handoff` + `issue_continuation_claim`；同一 run 终态只允许一个可派发项；不得用固定继续提示；`budget_reset_allowed=false` / `resumes_unfinished_only=true`。

## 5. 给 D2 的只读事实源与 UNKNOWN 边界（HTTP 仍归 B；D 不新增端点）

- 截断事实：`llm.truncation_partial` durable 事件（`run_generation` / `operation_id` / `scope` / `round` / `finish_reason` / `partial_sha256` / `artifact_ref` / `text_chars` / `reasoning_chars` / `declared_tool_names` / `declared_count` / `executed` / `readback_status` / `readback_verified` / `source_saved` / `source_store` / `settlement`）。
- 交接/接续事实：`run.yield_handoff`（`truncation` / `overload` / `unfinished{pending_tool_declarations, blocked_tool_declarations, blocked_receipts_durable, truncated_remainder}` / `round_budget` / `task_budget` / `tool_settlement` / `obligations` / `ingress` / `model_policy` / `continuation`）、`run.yield_continuation`（`effective_round_budget` / `budget_resolution` / `original_rounds_remaining` / `budget_reset_allowed` / `resumes_unfinished_only` / `truncation.fresh_readback` / `overload.fact_seq` / `task_budget_restoration` / `evidence_refs`）。
- 预算事实（引擎侧只读函数，非 HTTP）：`llm/output_budget.py: OutputBudget.as_metadata()`（`output_budget_tokens` / `output_budget_source` ∈ {`model`,`provider`,`global`,`global_default`,`client_resolved_explicit`,`model_default`,`unknown_capability_conservative`,`derived_window`} / `output_budget_explicit` / `output_budget_bounded_by` ⊆ {`context_window`,`cost_cap`} / `output_budget_notes` ⊆ {`window_unverified`,`historical_default_not_applied`} / `output_budget_blocked_reason` ∈ {None,`context_window_exhausted`} / `output_budget_historical_default_not_applied`）；`overload_exhausted_fact.resolve_round_budget()`（`status` ∈ {`known`,`no_fixed_limit`,`unknown`} / `max_iterations` / `rounds_used` / `rounds_remaining` / `source` / `runtime_override`）；`overload_exhausted_fact.resolve_task_budget()`（`status` ∈ {`known`,`not_bound`,`unknown`} / `budget_id` / `phase` / `revision` / `stop_reason` / `numeric_status` / `remaining{}` / `outstanding_or_unknown[]` / `over_limit_dimensions[]`）。
- **UNKNOWN 边界（不得以 0/空冒充已知）**：费用上限**无事实源** → 不虚构 `cost_cap`；`output_budget_blocked_reason=context_window_exhausted` = fail-closed（不发越界请求）；推理/输出能力未知一律字面量 `unknown`；`operation_id` 在无 `human_turn_queue_id` 的直接 run 上为 `unknown`；`source_store=unavailable` 表示未配置完整源存储（源由会话行承载）；事件流不可读/有损坏行 → `unknown`（调用方 fail-closed）。
- **不提供**：调整/保存/恢复默认类写入口（本批 D 不提供；UI-13 的调整/保存/恢复默认应记 **BLOCKED**，不是 NOT_APPLICABLE）；只读投影的 **HTTP 端点归 B**（D 不新增 HTTP）。上述字段均**不含凭据**。
- UI-15 接续行模型事实：`run.yield_continuation.model_policy` / `dispatch_model` 已在 D 侧事实内，可由 B 投影。

## 6. 未验项 / 保留限制（如实）

- B 侧联合测试 `test_joint_d_real_source_with_b_real_web` 因 B 自身 overlay 缺口失败（见 §3），**非 D 回归**；需 B6 修 `_B_WEB_FILES`（加 `yield_continuation.py`）后复跑最终组合。
- B 侧过载接续接线（`_execute_claimed` 对过载 origin 签发 claim + 单项去重）仍未在 B 侧落地（D8 §6 未闭合项，本轮未变）。
- 真实 provider 线上 429/503/529 捕获、真实跨进程重启、UI 验收均未验（按统筹留安全隔离后统一执行）。
- 广域回归仍留集中准入；候选已冻结，**未提交、未独审、未 R9、未 push、未合并、未部署**。
