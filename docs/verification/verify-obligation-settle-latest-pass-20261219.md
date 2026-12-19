# 验证凭证：independent_review_obligation 结清守卫 + joint 组合树附件依赖 + env 基线登记

- 日期：2026-12-19（宿主本地时区）
- worktree：`.worktrees/obligation-settle-20261219` @ branch `fix/obligation-settle-latest-pass-20261219`
  - 原 base main=48f957b29；已 merge origin/main（0af4b0a70，release v0.6.64 元数据）对齐 first-push 锚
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

## 修复 1（src/llm_loop/introspection/host_verify_issuer.py）

终态选择前：取同一精确候选 `found` 中 `revise_or_fail` 的最新 `recorded_at`；若存在
`recorded_at` **严格更晚**的可信 `pass` 终态，且该 PASS 之后**没有**非 PASS 义务态（更晚，
或无法证明严格更早——缺时间戳 / 同秒并列），才按更晚的 PASS 结算返回；否则一律退回既有
`_OBLIGATION_PRECEDENCE`（fail-closed，L123：阻断性结论与未知义务绝不被更新的记录覆盖）。
`_OBLIGATION_PRECEDENCE` 与其它状态的相对优先级不变。

## 修复 2：R9 五条红（joint 组合树附件链 + env-access 基线）

- 三个 joint e2e（test_overload_handoff_joint_d_source / test_truncation_joint_e2e /
  test_yield_continuation_joint_e2e）的 `_B_WEB_FILES` 补 `attachment_admission.py` 与
  `attachments.py`；新增 `_B_MEMORY_FILES=("attachments.py",)` 覆盖 `memory/attachments.py`
  （`AttachmentTooLargeError` 定义所在）。四条 import 期红（ModuleNotFoundError / ImportError）转绿。
- `tests/fixtures/runtime_env_access_baseline.json`：经 `scripts/audit_runtime_env.py
  --update-baseline` 显式登记 `src/llm_loop/web/attachment_admission.py|_env_int|read|<dynamic>`
  （+1；access_count 215→216、direct_access_count 215→216 等），附 reason。

## 两侧实测

基线复现（临时 worktree 把 `host_verify_issuer.py` 还原到 48f957b29 后跑本文件）：

    2 failed, 18 passed
    FAILED test_later_trusted_pass_settles_earlier_revise_on_same_candidate
    FAILED test_later_non_pass_state_after_pass_blocks_settlement

修复后（当前候选）：

- `tests/unit/test_host_verify_review_lifecycle.py`：**20 passed**（16 既有 + 4 新增）
  - 应放 `test_later_trusted_pass_settles_earlier_revise_on_same_candidate`：REVISE 后
    晚 60s 的独立 PASS → `state=pass`、`child_id`=后 PASS
  - 应拦 `test_unsettled_revise_without_later_pass_still_blocks`：无后续可信 PASS 的
    REVISE → 仍 `revise_or_fail`，`start_local_validation` 仍按
    `independent_review_verdict_requires_rereview` 拒绝
  - fail-closed `test_same_second_pass_does_not_settle_revise`：同秒并列不得结清
  - L123 守卫 `test_later_non_pass_state_after_pass_blocks_settlement`：
    REVISE(t0) → PASS(t1) → 重启后在途审查(t2) → 仍 `revise_or_fail`（不得被 PASS 结清吞掉）
- 回归：host_verify 4 文件合跑 **265 passed**；runtime_env_access_gate + 三个 joint e2e 文件
  **15 passed**；test_version_consistency **2 passed**；ruff 全绿
- routes.py:6560 的 `-> UploadResponse | Response` 注解：`UploadResponse` 在
  `src/llm_loop/web/routes.py:105` 的 `from .schemas import (...)` 块内已导入
  （`git grep -n UploadResponse -- src/llm_loop/web/routes.py` → L105 位于 import 块内）；
  ruff `--select F821` 全绿（无未定义名）。该文件无 `from __future__ import annotations`，
  但模块级名字已导入，def 时求值可解析。

## 边界

- 未改 `_OBLIGATION_PRECEDENCE` 或其它状态的相对优先级；只新增「更晚可信 PASS 且其后无非 PASS 义务态」一条窄路径。
- 合并 origin/main 只为对齐 first-push 锚（release v0.6.64 元数据；routes.py 仅版本号一行，自动合并）。
- 本凭证只覆盖本地单测；独审与 R9 尚未做。
