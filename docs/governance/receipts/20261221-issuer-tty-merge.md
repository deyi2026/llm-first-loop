# 合并回执：lane-f1f22145 → main（TASK-1e53b005-001 / GOAL-20261221-1e53b005）

{
  "gate": "merge",
  "goal_id": "GOAL-20261221-1e53b005",
  "task_id": "TASK-1e53b005-001",
  "lane_id": "lane-f1f22145",
  "branch": "fix/issuer-tty-20261220",
  "worktree": ".worktrees/issuer-tty-20261220",
  "base_main_sha": "5ba860ec1600ca4a7be9261f41c5350758446ff0",
  "head_sha": "56025b24a4c7fb89772455fe666269c7e3e45ae0",
  "commits": [
    "56025b24a4c7fb89772455fe666269c7e3e45ae0 fix(issuer): open /dev/tty as separate reader/writer in operator_confirm"
  ],
  "changed_paths": [
    "scripts/premerge_host_snapshot_issuer.py",
    "tests/unit/test_premerge_host_snapshot_issuer.py",
    "docs/governance/submissions/20261221-issuer-tty-fix.json",
    "docs/verification/verify-issuer-tty-20261221.md"
  ],
  "merge_mode": "ff-only",
  "conflicts_resolved": [],
  "branch_disposition": "kept:merged（worktree/branch 保留以便追溯）",
  "reviewer": "subagent_e0c88c6f7f88",
  "reviewed_at": "2026-12-21",
  "verdict": "PASS",
  "p0": 0,
  "p1": 0,
  "scope": "local_merge",
  "verify_receipt_id": "lane-f1f22145:5ba860ec",
  "escalation_request": "ESC-20261221-74228685",
  "verify_note": "首次 ESC-20261221-b421144d 批准后因 R9 进行中 worktree 有临时文件，签发返回 lane_worktree_dirty；R9 完成后 worktree 干净，重新申请 ESC-20261221-74228685 获 Host 签发 verify_ref。",
  "queue_id": "mq-f4a0fd15",
  "preflight": {
    "base_main_current": "pass",
    "merge_tree_clean": "pass",
    "paths_disjoint": "pass",
    "verify_covers_base": "pass"
  },
  "focused_gates": [
    "pytest tests/unit/test_premerge_host_snapshot_issuer.py: 32 passed",
    "ruff check 改动两文件 All checks passed",
    "official R9 review_admission full_test PASS child=subagent_6b86e2aa8c92; job-3ae5cbf5b9cb43b19ba1 exit 0: 19953 passed, 210 skipped, 3 xfailed, 14 warnings in 1448.49s; ruff/env-pin/pyright/WebUI 全绿"
  ],
  "main_sha_after": "56025b24a4c7fb89772455fe666269c7e3e45ae0",
  "merged_at": "2026-12-21T08:09:19+08:00",
  "reconciliation": "main 分支当前检出在 .worktrees/main-checkout-20261211；ff-only 先推进了主仓库 detached HEAD（20db2507e→56025b24a），随后以 CAS（旧值 5ba860ec1600…）将 refs/heads/main 推进到 56025b24a，main 检出树与修复提交一致。",
  "scope_note": "仅本地 main 合并；不含远端发布、部署或正式 issuer 安装。"
}
