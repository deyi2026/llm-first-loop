# 验证凭证：进程重启后 stale in_flight 审查义务可恢复（更晚可信 PASS 结清）

- 日期：2026-12-20（宿主本地时区）
- worktree：`.worktrees/review-obligation-stale-inflight-20261220` @ branch `fix/review-obligation-stale-inflight-20261220`
  - base main=1cf61b30e（PR #200 合并后）
- 任务：GOAL-20261220-1dfc17a2 / lane-83169b1a

## 根因

1. `HostVerifyAuthority._independent_review_obligation` 收尾的「更晚可信 PASS 结清」只覆盖
   `revise_or_fail`（`newest_revise`）。进程重启后，账本中遗留的 `in_flight` 行因当前进程没有
   原 child 的进程内句柄，被投影成 `unknown_after_restart`，而 `_OBLIGATION_PRECEDENCE` 中
   unknown 排在 pass 之前 → 该候选永久阻断；`_OBLIGATION_RECOVERY` 给出的「重开独立审查
   （merge_review_start action=start）」即使拿到新 PASS 也无法结清旧行。
2. 跨进程 verify-receipt 见证桥的 R6 拒绝方向投影 `blocking_review_obligations` 直接读账本
   末行：`in_flight` 在 `_WITNESS_BLOCKING_STATES` 中，后续 PASS 永不解除 → Web 审批进程的
   见证补扫 / 发起 / 批准 / 签发一律 `independent_review_obligation_unsettled`。

真实样本（2026-12-20，lane-a9109afe / 候选 1cf61b30e..46972dfa0）：

- `subagent_964bd2266b48`：`in_flight` @ 2026-12-20T21:44:22+08:00（上一进程遗留，无进程内句柄）
- `subagent_e5119802210a`：`in_flight` @ 21:57:55 → `pass` @ 22:26:59（重启后重开独立审查，进程内终态 PASS）
- 旧 in_flight 使 verify_receipt 卡 ESC-20261220-91ebde02 的见证路径持续被拒。

真实账本只读复现（worktree 代码，读主工作区 `data/audit`）：

- 不带 `pass_child_id`：`blocking_review_obligations(...)` → `[('subagent_964bd2266b48', 'in_flight')]`
- 带 `pass_child_id=subagent_e5119802210a`：`[]`

## 修复

1. `src/llm_loop/introspection/host_verify_issuer.py`
   - 新增 `_OBLIGATION_LATER_PASS_SETTLEABLE = {revise_or_fail, in_flight, unknown_after_restart, unavailable}`；
     `_independent_review_obligation` 的结清判定由 `newest_revise` 泛化为 `newest_block`
     （同候选所有可结清旧义务态的 recorded_at 最大值）。
   - 保留既有守卫不变：仅当存在 recorded_at **严格更晚**的 PASS，且该 PASS 之后没有任何
     非 PASS 义务态（更晚 / 缺时间戳 / 同秒并列都无法证明严格更早）时才按 PASS 结算；
     否则退回 `_OBLIGATION_PRECEDENCE`（fail-closed，L123：阻断性结论与未知义务绝不被
     更新的记录覆盖）。`_OBLIGATION_PRECEDENCE` 本身未改。
   - `request()`：`_attest_any` 成功（Host 进程内终态逐字核验 PASS）后，对普通单一独立审查
     child 立即 `_record_obligation(child, frozen, state=pass)`（与 `_observe_obligation`
     首次投影同一事实），使账本及时具备带 recorded_at 的 PASS 行；不改审批/签发边界。
   - `_issue_witnessed` 的 `blocking_review_obligations` 调用传入 `pass_child_id=child_id`。

2. `src/llm_loop/tools/escalation.py`
   - `blocking_review_obligations(..., pass_child_id: str = "")`：缺省空串 = 不结清，
     与既有最严格口径完全一致（既有调用方与既有测试不变）。
   - `pass_child_id` 非空时，仅当该来源 child 的账本末行属于本候选且 `state=pass`、
     `recorded_at` 可解析，同候选不存在任何非 PASS 状态行（REVISE 等负面结论绝不被覆盖），
     且每个非 PASS 行都是可结清的非结论性阻断态（in_flight / unknown_after_restart /
     unavailable）、recorded_at 可解析并**严格早于** PASS，才返回 []；否则维持阻断。
   - `_witness_unblocked` 传入 `pass_child_id=facts["child_id"]`。

3. 测试（3 文件，新增 17 用例）：
   - `tests/unit/test_host_verify_review_lifecycle.py`：+8（进程重启 in_flight→新 PASS 结清应放 1；
     账本投影 in_flight/unavailable 应放 2；同秒/更早/缺时间戳 fail-closed 4；
     PASS 后更晚 in_flight 阻断守卫 1）
   - `tests/unit/test_escalation_cross_process_witness.py`：+8（3 种非结论性阻断态由来源 child
     更晚 PASS 结清应放 + 缺省不结清 3；时间戳 fail-closed 4；REVISE 不覆盖 + PASS 后新
     in_flight 阻断 1）
   - `tests/unit/test_escalation_witness_wiring.py`：+1（生产 HostVerifyAuthority 见证签发
     分支在 stale in_flight + 来源 child 更晚 PASS 下恢复签发）；契约替身同步传 pass_child_id

## 两侧实测

修复后（当前候选）：

- 三文件定向：`test_host_verify_review_lifecycle.py` + `test_escalation_cross_process_witness.py`
  + `test_escalation_witness_wiring.py` → **104 passed**
- 相关义务回归：`test_host_verify_issuer.py` + `test_host_verify_counter_review.py`
  + `test_host_verify_owner_settle.py` + `test_review_obligation_contract.py` → **273 passed**（309.73s）
- 其它相关回归：`test_escalation.py` + `test_escalation_m1_trust.py`
  + `test_escalation_resume_claim_hold.py` + `test_escalation_resume_served.py`
  + `test_review_host_runner_live.py` → **68 passed**（17.30s）
- `ruff check` 改动 5 个 py 文件：All checks passed
- 真实账本只读复现见上（带 / 不带 pass_child_id 两侧）

应拦输入（RULE-AI-35）：

- 同秒并列 / PASS 更早 / 缺时间戳 → 不结清（仍 `unknown_after_restart` / 阻断）
- REVISE 负面结论 → 不结清
- PASS 之后更晚的 in_flight → 不结清
- 见证桥未传 `pass_child_id` 的既有调用口径 → 维持阻断

## 边界

- 未改 `_OBLIGATION_PRECEDENCE` / `_WITNESS_BLOCKING_STATES` 集合；只新增窄路径
  「来源 child 末行 PASS，严格更晚，且其后无非 PASS 行」。
- 见证路径的结清不覆盖 `revise_or_fail`（与既有
  `test_later_pass_does_not_clear_earlier_block_on_same_candidate` 一致）。
- 本凭证只覆盖本地单测与真实账本只读复现；独审与官方 R9 另行记录。
