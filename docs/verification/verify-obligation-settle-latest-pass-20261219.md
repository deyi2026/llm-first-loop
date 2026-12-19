# 验证凭证：independent_review_obligation 按更晚独立 PASS 结清历史 REVISE

- 日期：2026-12-19（宿主本地时区）
- worktree：`.worktrees/obligation-settle-20261219` @ branch `fix/obligation-settle-latest-pass-20261219`（base main=48f957b29）
- 任务：GOAL-20261218-3f6077e1 / TASK-3f6077e1-001

## 根因

`_independent_review_obligation` 收尾按 `_OBLIGATION_PRECEDENCE` 取首个命中状态，而该常量把
`revise_or_fail` 排在最前。账本本身是 append-only 末行胜出，因此同一精确候选「先 REVISE、
后有独立 PASS」时，更晚的可信 PASS 永远压不过历史 REVISE → `merge_review_start(action=plan)`
的 `independent_review_obligation` 仍返回 `state=revise_or_fail`，且 `child_id` 指向旧的
REVISE 子代理。

真实样本（lane-097d7e3c，2026-12-18）：`subagent_d0470edaf96b` REVISE（p1=1）→ 随后
`subagent_de858dbd4331` PASS（p0=0/p1=0）→ plan 仍投影 `state=revise_or_fail`
（`child_id=subagent_d0470edaf96b`）。

## 修复（src/llm_loop/introspection/host_verify_issuer.py，+26 行）

终态选择前：取同一精确候选 `found` 中 `revise_or_fail` 的最新 `recorded_at`；若存在
`recorded_at` **严格更晚**的可信 `pass` 终态，按更晚的 PASS 结算返回。缺时间戳 / 同秒并列 /
无更晚 PASS → 一律退回既有 `_OBLIGATION_PRECEDENCE`（fail-closed；其它状态相对优先级不变）。

## 两侧实测（tests/unit/test_host_verify_review_lifecycle.py，新增 3 例）

复现（main 基线 48f957b29：临时还原 host_verify_issuer.py 后跑新用例）：

    1 failed, 2 passed, 16 deselected
    FAILED test_later_trusted_pass_settles_earlier_revise_on_same_candidate
    E  AssertionError: assert 'revise_or_fail' == 'pass'

修复后（当前候选）：

- `tests/unit/test_host_verify_review_lifecycle.py`：**19 passed**（16 既有 + 3 新增）
  - 应放 `test_later_trusted_pass_settles_earlier_revise_on_same_candidate`：REVISE 后
    晚 60s 的独立 PASS → `state=pass`、`child_id`=后 PASS
  - 应拦 `test_unsettled_revise_without_later_pass_still_blocks`：无后续可信 PASS 的
    REVISE → 仍 `revise_or_fail`，`start_local_validation` 仍按
    `independent_review_verdict_requires_rereview` 拒绝
  - fail-closed `test_same_second_pass_does_not_settle_revise`：同秒并列不得结清
- 回归：4 个 test 文件合跑 **264 passed**（原 261 + 新 3），零回归
  （test_host_verify_review_lifecycle / owner_settle / counter_review / test_host_verify_issuer）
- ruff：两改动文件全绿

## 边界

- 未改 `_OBLIGATION_PRECEDENCE` 或其它状态的相对优先级；只新增「更晚可信 PASS 结清更早 REVISE」一条窄路径。
- 本凭证只覆盖本地单测；独审与 R9 尚未做。
