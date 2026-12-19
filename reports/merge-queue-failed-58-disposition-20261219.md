# 合并队列历史 failed 58 项处分明细清单

- 生成时间：2026-12-19（Asia/Shanghai）
- 数据源：lane_queue_status(repo_root=<repo_root>, include_terminal=true) 只读重查；账本 data/audit/merge_queue.jsonl（248 行）；lane 状态 data/audit/lanes.jsonl
- 分诊口径：coordination_status R5 分诊（failure_class → 4 桶；未知/空 fail-closed 归 human）
- 后续：本清单为清理前分诊快照；账本清理已在 TASK-6d4c2061-002 完成（58 条 failed→aborted），清理前后对账见 `reports/merge-queue-failed-ledger-cleanup-20261219.md`

## 一、总账与对账

- 队列总项数（include_terminal=true）：248；状态分布：aborted=26 / failed=58 / merged=164
- 在途（非终态）队列项：0（账本仅 merged/failed/aborted 三类）→ 本次清理不触碰任何在途项
- 在途基线复核：lane_queue_status(repo_root=..., include_terminal=false) 返回 0 项；清理前在途=0，后续清理不得改变此值
- failed 总数：58；四桶计数：该重投=0 / 该 rebase=29 / 该补凭证=13 / 该人看=16；闭合 58/58
- 与 coordination_status 分诊对账：failed=58，该 rebase=29 / 该补凭证=13 / 该人看=16 → 一致（29+13+16=58）
- 58 项对应 lane 的最新状态：abandoned=3 / closed=9 / merged=46 → 全部为终态（merged/closed/abandoned），无在途
- 处置结论：58 项全部为历史项，逐项处置建议均为「无需动作」；无「补凭证」项，无「待人工裁决」项。TASK-6d4c2061-002 已完成账本归档清理（见 `reports/merge-queue-failed-ledger-cleanup-20261219.md`）。

| 分诊桶 | 计数 | 逐项处置建议 | 依据 |
|---|---:|---|---|
| 该 rebase | 29 | 无需动作 | 对应 lane 均为终态（merged/closed/abandoned） |
| 该补凭证 | 13 | 无需动作 | 对应 lane 均为终态；无在途 verify 项需补凭证 |
| 该人看 | 16 | 无需动作 | 对应 lane 均为终态；无在途 human 项需人工裁决 |

处置选项口径：无需动作（历史项，lane 终态）/ 补凭证（在途 verify 项）/ 待人工裁决（在途 human 项）；本清单 58 项均为全终态历史项，故全部落「无需动作」。

## 二、该 rebase 桶（29 项）

| # | queue_id | lane_id | branch | failure_class | primary_reason | lane 最新状态 | 处置建议 |
|---:|---|---|---|---|---|---|---|
| 1 | `mq-34e40005` | `lane-0f0b9a1d` | `m1-desktop-honesty` | needs_rebase | base_stale | merged | 无需动作 |
| 2 | `mq-3cf58f44` | `lane-2b8d9976` | `m1-browser-cdp` | needs_rebase | base_stale | merged | 无需动作 |
| 3 | `mq-9a42a21d` | `lane-f4598c0e` | `browser-m2-batch` | needs_rebase | base_stale | merged | 无需动作 |
| 4 | `mq-cb388f98` | `lane-bf158530` | `feat/peer-channel-20261107` | needs_rebase | base_stale | closed | 无需动作 |
| 5 | `mq-694d7785` | `lane-c578f527` | `fix/peer-p2-20261108` | needs_rebase | base_stale | merged | 无需动作 |
| 6 | `mq-a1dbab4f` | `lane-56b7c044` | `fix/review-findings-none-placeholder-20261109` | needs_rebase | base_stale | abandoned | 无需动作 |
| 7 | `mq-753db8d0` | `lane-6cd98390` | `feat/subagent-convergence-contract-20261108` | needs_rebase | base_stale | merged | 无需动作 |
| 8 | `mq-c9fff4ac` | `lane-e8e9c97c` | `feat/lane-stale-reclaim-20261109` | needs_rebase | base_stale | merged | 无需动作 |
| 9 | `mq-bc4c2b05` | `lane-e62a4068` | `feat/knowledge-flush-push-gate-20261109` | needs_rebase | base_stale | merged | 无需动作 |
| 10 | `mq-931c5ee4` | `lane-3b1c2e71` | `feat/review-admission-knowledge-flush-gate-20261109` | needs_rebase | base_stale | merged | 无需动作 |
| 11 | `mq-ad735c7b` | `lane-3e94a8a0` | `feat/lane-githooks-exec-guard-20261110` | needs_rebase | base_stale | merged | 无需动作 |
| 12 | `mq-2f113213` | `lane-0d9ad8e0` | `feat/lane-zombie-close-20261110` | needs_rebase | base_stale | merged | 无需动作 |
| 13 | `mq-469709a7` | `lane-557db454` | `fix/r9-probe-env-preflight-20261110` | needs_rebase | base_stale | merged | 无需动作 |
| 14 | `mq-174d480d` | `lane-aab32b1d` | `fix/ci-gate-flaky-exemption-coupling-20261110` | needs_rebase | base_stale | merged | 无需动作 |
| 15 | `mq-9c6fb791` | `lane-3e9d1b73` | `fix/github-ci-followup-20261111` | needs_rebase | base_stale | merged | 无需动作 |
| 16 | `mq-46081a25` | `lane-a4e7865d` | `fix/ci-gate-flaky-pass-distinguishable` | needs_rebase | base_stale | closed | 无需动作 |
| 17 | `mq-5537235b` | `lane-465751a0` | `evo/mechanical-fix-rereview-20261111` | needs_rebase | base_stale | merged | 无需动作 |
| 18 | `mq-e359895d` | `lane-694a0b00` | `lane/run3-docs-v131` | needs_rebase | base_stale | closed | 无需动作 |
| 19 | `mq-978272ea` | `lane-deb190f7` | `lane/run3-dpe-specv2` | needs_rebase | base_stale | closed | 无需动作 |
| 20 | `mq-1348914a` | `lane-8f8c539c` | `lane/m0-r4-anchors` | needs_rebase | base_stale | closed | 无需动作 |
| 21 | `mq-7b46c9b9` | `lane-193be56b` | `lane/m0-c11-freshness-refresh-20261116` | needs_rebase | base_stale | closed | 无需动作 |
| 22 | `mq-5fad41e1` | `lane-09530407` | `lane/q09-reviewer-fingerprint-contract-20261116` | needs_rebase | base_stale | closed | 无需动作 |
| 23 | `mq-9fc9e1ee` | `lane-240958be` | `fix/premerge-host-queue-state-20261117` | needs_rebase | base_stale | merged | 无需动作 |
| 24 | `mq-6ded33ad` | `lane-2c4a5b39` | `fix/issuer-test-gid-fixture-20261118` | needs_rebase | base_stale | closed | 无需动作 |
| 25 | `mq-e2eee3b1` | `lane-60a5c409` | `feat/web-sidebar-slim-20261125` | needs_rebase | base_stale | merged | 无需动作 |
| 26 | `mq-98e2e173` | `lane-8c3901f4` | `fix/super-agent-router-sa-20261125` | needs_rebase | base_stale | merged | 无需动作 |
| 27 | `mq-6454de62` | `lane-203c50ed` | `docs/reader-v1-boundary-20261130` | needs_rebase | base_stale | merged | 无需动作 |
| 28 | `mq-5e46a136` | `lane-a9f0c5f3` | `knowledge/rules-20261211` | needs_rebase | base_stale | merged | 无需动作 |
| 29 | `mq-2818782b` | `lane-757daa96` | `feat/test-governance-20261214` | needs_rebase | base_stale | merged | 无需动作 |

## 三、该补凭证 桶（13 项）

| # | queue_id | lane_id | branch | failure_class | primary_reason | lane 最新状态 | 处置建议 |
|---:|---|---|---|---|---|---|---|
| 1 | `mq-91f1687f` | `lane-38056b1a` | `probe/merge-queue-availability-20261105` | verify_missing | verify_required | abandoned | 无需动作 |
| 2 | `mq-a46f9046` | `lane-f86b04f7` | `escalation-m11-review-fixes` | verify_missing | verify_required | merged | 无需动作 |
| 3 | `mq-58d06d8e` | `lane-673b3dad` | `fix/wheel-install-correctness` | verify_missing | verify_required | merged | 无需动作 |
| 4 | `mq-421d8d90` | `lane-c578f527` | `fix/peer-p2-20261108` | verify_missing | verify_required | merged | 无需动作 |
| 5 | `mq-4d31412c` | `lane-e8e9c97c` | `feat/lane-stale-reclaim-20261109` | verify_missing | verify_stale | merged | 无需动作 |
| 6 | `mq-81b2c139` | `lane-9286edca` | `fix/lane-guard-p2-residuals-20261109` | verify_missing | verify_required | merged | 无需动作 |
| 7 | `mq-14efa4be` | `lane-3b1c2e71` | `feat/review-admission-knowledge-flush-gate-20261109` | verify_missing | verify_stale | merged | 无需动作 |
| 8 | `mq-3c7c9192` | `lane-aa639969` | `feat/gate-residuals-4p-20261109` | verify_missing | verify_required | merged | 无需动作 |
| 9 | `mq-b0420493` | `lane-0d9ad8e0` | `feat/lane-zombie-close-20261110` | verify_missing | verify_required | merged | 无需动作 |
| 10 | `mq-5bb385b1` | `lane-3e9d1b73` | `fix/github-ci-followup-20261111` | verify_missing | verify_stale | merged | 无需动作 |
| 11 | `mq-fb932c98` | `lane-9fe4e054` | `lane/lane-reap-p2-20261114` | verify_missing | verify_required | merged | 无需动作 |
| 12 | `mq-6215877a` | `lane-1992b090` | `fix/knowledge-batch-tooling-20261129` | verify_missing | verify_required | merged | 无需动作 |
| 13 | `mq-0764a66d` | `lane-b0f58e32` | `fix/web-scan-incremental-20261213` | verify_missing | verify_stale | merged | 无需动作 |

## 四、该人看 桶（16 项）

| # | queue_id | lane_id | branch | failure_class | primary_reason | lane 最新状态 | 处置建议 |
|---:|---|---|---|---|---|---|---|
| 1 | `mq-4b098451` | `lane-5af8407a` | `m1-escalation-trust` | env_config | main_head_unknown | merged | 无需动作 |
| 2 | `mq-b845921d` | `lane-b5000927` | `fix/m1-revision-r01-r05` | env_config | main_head_unknown | merged | 无需动作 |
| 3 | `mq-12b2254a` | `lane-f86b04f7` | `escalation-m11-review-fixes` | env_config | main_head_unknown | merged | 无需动作 |
| 4 | `mq-e6ee8237` | `lane-f86b04f7` | `escalation-m11-review-fixes` | env_config | main_head_unknown | merged | 无需动作 |
| 5 | `mq-7f21e3e7` | `lane-bf158530` | `feat/peer-channel-20261107` | env_config | main_head_unknown | closed | 无需动作 |
| 6 | `mq-64d97bbe` | `lane-4836381d` | `fix/review-terminal-predicate-20261108` | env_config | main_head_unknown | merged | 无需动作 |
| 7 | `mq-62d6a403` | `lane-56b7c044` | `fix/review-findings-none-placeholder-20261109` | env_config | main_head_unknown | abandoned | 无需动作 |
| 8 | `mq-ae7912f4` | `lane-6975c7b2` | `fix/local-context-runtime-budget-20261117` | env_config | main_head_unknown | merged | 无需动作 |
| 9 | `mq-4070d136` | `lane-1a2b434b` | `feat/development-test-closure-20261120` | env_config | main_head_unknown | merged | 无需动作 |
| 10 | `mq-586748ed` | `lane-94ae40f6` | `docs/ctp-a4-artifacts-20261123` | env_config | main_head_unknown | merged | 无需动作 |
| 11 | `mq-9f343d0d` | `lane-e940db67` | `docs/ctp-a4-artifacts-20261123` | env_config | main_head_unknown | merged | 无需动作 |
| 12 | `mq-b9870cd8` | `lane-46b6821c` | `fix/verify-receipt-issue-failed-state-20261127` | needs_serialize | paths_overlap | merged | 无需动作 |
| 13 | `mq-edfdc57e` | `lane-81ce3a08` | `fix/chatgpt-model-role-wiring-20261127` | env_config | main_head_unknown | merged | 无需动作 |
| 14 | `mq-34584dfc` | `lane-62cf7ccd` | `fix/canonical-parent-model-inheritance-20261203` | env_config | main_head_unknown | merged | 无需动作 |
| 15 | `mq-f8fcee8f` | `lane-7b0a74eb` | `fix/web-shared-sse-local-20261203` | env_config | main_head_unknown | merged | 无需动作 |
| 16 | `mq-c5257af5` | `lane-7c2cfa52` | `feat/v13-p012-shadow-contract-20261206` | env_config | main_head_unknown | merged | 无需动作 |

## 五、逐项下一步命令（按 coordination_status 生成器原样）

- `mq-91f1687f` / `lane-38056b1a`：# 历史项：lane lane-38056b1a 已 abandoned，无需动作（queue=mq-91f1687f；账本清理另行判定）
- `mq-34e40005` / `lane-0f0b9a1d`：# 历史项：lane lane-0f0b9a1d 已 merged，无需动作（queue=mq-34e40005；账本清理另行判定）
- `mq-3cf58f44` / `lane-2b8d9976`：# 历史项：lane lane-2b8d9976 已 merged，无需动作（queue=mq-3cf58f44；账本清理另行判定）
- `mq-4b098451` / `lane-5af8407a`：# 历史项：lane lane-5af8407a 已 merged，无需动作（queue=mq-4b098451；账本清理另行判定）
- `mq-b845921d` / `lane-b5000927`：# 历史项：lane lane-b5000927 已 merged，无需动作（queue=mq-b845921d；账本清理另行判定）
- `mq-12b2254a` / `lane-f86b04f7`：# 历史项：lane lane-f86b04f7 已 merged，无需动作（queue=mq-12b2254a；账本清理另行判定）
- `mq-e6ee8237` / `lane-f86b04f7`：# 历史项：lane lane-f86b04f7 已 merged，无需动作（queue=mq-e6ee8237；账本清理另行判定）
- `mq-a46f9046` / `lane-f86b04f7`：# 历史项：lane lane-f86b04f7 已 merged，无需动作（queue=mq-a46f9046；账本清理另行判定）
- `mq-58d06d8e` / `lane-673b3dad`：# 历史项：lane lane-673b3dad 已 merged，无需动作（queue=mq-58d06d8e；账本清理另行判定）
- `mq-9a42a21d` / `lane-f4598c0e`：# 历史项：lane lane-f4598c0e 已 merged，无需动作（queue=mq-9a42a21d；账本清理另行判定）
- `mq-7f21e3e7` / `lane-bf158530`：# 历史项：lane lane-bf158530 已 closed，无需动作（queue=mq-7f21e3e7；账本清理另行判定）
- `mq-cb388f98` / `lane-bf158530`：# 历史项：lane lane-bf158530 已 closed，无需动作（queue=mq-cb388f98；账本清理另行判定）
- `mq-694d7785` / `lane-c578f527`：# 历史项：lane lane-c578f527 已 merged，无需动作（queue=mq-694d7785；账本清理另行判定）
- `mq-421d8d90` / `lane-c578f527`：# 历史项：lane lane-c578f527 已 merged，无需动作（queue=mq-421d8d90；账本清理另行判定）
- `mq-64d97bbe` / `lane-4836381d`：# 历史项：lane lane-4836381d 已 merged，无需动作（queue=mq-64d97bbe；账本清理另行判定）
- `mq-62d6a403` / `lane-56b7c044`：# 历史项：lane lane-56b7c044 已 abandoned，无需动作（queue=mq-62d6a403；账本清理另行判定）
- `mq-a1dbab4f` / `lane-56b7c044`：# 历史项：lane lane-56b7c044 已 abandoned，无需动作（queue=mq-a1dbab4f；账本清理另行判定）
- `mq-753db8d0` / `lane-6cd98390`：# 历史项：lane lane-6cd98390 已 merged，无需动作（queue=mq-753db8d0；账本清理另行判定）
- `mq-c9fff4ac` / `lane-e8e9c97c`：# 历史项：lane lane-e8e9c97c 已 merged，无需动作（queue=mq-c9fff4ac；账本清理另行判定）
- `mq-4d31412c` / `lane-e8e9c97c`：# 历史项：lane lane-e8e9c97c 已 merged，无需动作（queue=mq-4d31412c；账本清理另行判定）
- `mq-81b2c139` / `lane-9286edca`：# 历史项：lane lane-9286edca 已 merged，无需动作（queue=mq-81b2c139；账本清理另行判定）
- `mq-bc4c2b05` / `lane-e62a4068`：# 历史项：lane lane-e62a4068 已 merged，无需动作（queue=mq-bc4c2b05；账本清理另行判定）
- `mq-931c5ee4` / `lane-3b1c2e71`：# 历史项：lane lane-3b1c2e71 已 merged，无需动作（queue=mq-931c5ee4；账本清理另行判定）
- `mq-14efa4be` / `lane-3b1c2e71`：# 历史项：lane lane-3b1c2e71 已 merged，无需动作（queue=mq-14efa4be；账本清理另行判定）
- `mq-3c7c9192` / `lane-aa639969`：# 历史项：lane lane-aa639969 已 merged，无需动作（queue=mq-3c7c9192；账本清理另行判定）
- `mq-ad735c7b` / `lane-3e94a8a0`：# 历史项：lane lane-3e94a8a0 已 merged，无需动作（queue=mq-ad735c7b；账本清理另行判定）
- `mq-2f113213` / `lane-0d9ad8e0`：# 历史项：lane lane-0d9ad8e0 已 merged，无需动作（queue=mq-2f113213；账本清理另行判定）
- `mq-b0420493` / `lane-0d9ad8e0`：# 历史项：lane lane-0d9ad8e0 已 merged，无需动作（queue=mq-b0420493；账本清理另行判定）
- `mq-469709a7` / `lane-557db454`：# 历史项：lane lane-557db454 已 merged，无需动作（queue=mq-469709a7；账本清理另行判定）
- `mq-174d480d` / `lane-aab32b1d`：# 历史项：lane lane-aab32b1d 已 merged，无需动作（queue=mq-174d480d；账本清理另行判定）
- `mq-9c6fb791` / `lane-3e9d1b73`：# 历史项：lane lane-3e9d1b73 已 merged，无需动作（queue=mq-9c6fb791；账本清理另行判定）
- `mq-5bb385b1` / `lane-3e9d1b73`：# 历史项：lane lane-3e9d1b73 已 merged，无需动作（queue=mq-5bb385b1；账本清理另行判定）
- `mq-46081a25` / `lane-a4e7865d`：# 历史项：lane lane-a4e7865d 已 closed，无需动作（queue=mq-46081a25；账本清理另行判定）
- `mq-5537235b` / `lane-465751a0`：# 历史项：lane lane-465751a0 已 merged，无需动作（queue=mq-5537235b；账本清理另行判定）
- `mq-fb932c98` / `lane-9fe4e054`：# 历史项：lane lane-9fe4e054 已 merged，无需动作（queue=mq-fb932c98；账本清理另行判定）
- `mq-e359895d` / `lane-694a0b00`：# 历史项：lane lane-694a0b00 已 closed，无需动作（queue=mq-e359895d；账本清理另行判定）
- `mq-978272ea` / `lane-deb190f7`：# 历史项：lane lane-deb190f7 已 closed，无需动作（queue=mq-978272ea；账本清理另行判定）
- `mq-1348914a` / `lane-8f8c539c`：# 历史项：lane lane-8f8c539c 已 closed，无需动作（queue=mq-1348914a；账本清理另行判定）
- `mq-7b46c9b9` / `lane-193be56b`：# 历史项：lane lane-193be56b 已 closed，无需动作（queue=mq-7b46c9b9；账本清理另行判定）
- `mq-5fad41e1` / `lane-09530407`：# 历史项：lane lane-09530407 已 closed，无需动作（queue=mq-5fad41e1；账本清理另行判定）
- `mq-9fc9e1ee` / `lane-240958be`：# 历史项：lane lane-240958be 已 merged，无需动作（queue=mq-9fc9e1ee；账本清理另行判定）
- `mq-ae7912f4` / `lane-6975c7b2`：# 历史项：lane lane-6975c7b2 已 merged，无需动作（queue=mq-ae7912f4；账本清理另行判定）
- `mq-6ded33ad` / `lane-2c4a5b39`：# 历史项：lane lane-2c4a5b39 已 closed，无需动作（queue=mq-6ded33ad；账本清理另行判定）
- `mq-4070d136` / `lane-1a2b434b`：# 历史项：lane lane-1a2b434b 已 merged，无需动作（queue=mq-4070d136；账本清理另行判定）
- `mq-586748ed` / `lane-94ae40f6`：# 历史项：lane lane-94ae40f6 已 merged，无需动作（queue=mq-586748ed；账本清理另行判定）
- `mq-9f343d0d` / `lane-e940db67`：# 历史项：lane lane-e940db67 已 merged，无需动作（queue=mq-9f343d0d；账本清理另行判定）
- `mq-e2eee3b1` / `lane-60a5c409`：# 历史项：lane lane-60a5c409 已 merged，无需动作（queue=mq-e2eee3b1；账本清理另行判定）
- `mq-98e2e173` / `lane-8c3901f4`：# 历史项：lane lane-8c3901f4 已 merged，无需动作（queue=mq-98e2e173；账本清理另行判定）
- `mq-b9870cd8` / `lane-46b6821c`：# 历史项：lane lane-46b6821c 已 merged，无需动作（queue=mq-b9870cd8；账本清理另行判定）
- `mq-edfdc57e` / `lane-81ce3a08`：# 历史项：lane lane-81ce3a08 已 merged，无需动作（queue=mq-edfdc57e；账本清理另行判定）
- `mq-6454de62` / `lane-203c50ed`：# 历史项：lane lane-203c50ed 已 merged，无需动作（queue=mq-6454de62；账本清理另行判定）
- `mq-34584dfc` / `lane-62cf7ccd`：# 历史项：lane lane-62cf7ccd 已 merged，无需动作（queue=mq-34584dfc；账本清理另行判定）
- `mq-f8fcee8f` / `lane-7b0a74eb`：# 历史项：lane lane-7b0a74eb 已 merged，无需动作（queue=mq-f8fcee8f；账本清理另行判定）
- `mq-6215877a` / `lane-1992b090`：# 历史项：lane lane-1992b090 已 merged，无需动作（queue=mq-6215877a；账本清理另行判定）
- `mq-c5257af5` / `lane-7c2cfa52`：# 历史项：lane lane-7c2cfa52 已 merged，无需动作（queue=mq-c5257af5；账本清理另行判定）
- `mq-5e46a136` / `lane-a9f0c5f3`：# 历史项：lane lane-a9f0c5f3 已 merged，无需动作（queue=mq-5e46a136；账本清理另行判定）
- `mq-0764a66d` / `lane-b0f58e32`：# 历史项：lane lane-b0f58e32 已 merged，无需动作（queue=mq-0764a66d；账本清理另行判定）
- `mq-2818782b` / `lane-757daa96`：# 历史项：lane lane-757daa96 已 merged，无需动作（queue=mq-2818782b；账本清理另行判定）
