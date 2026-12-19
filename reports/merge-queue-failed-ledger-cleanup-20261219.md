# 合并队列历史 failed 账本清理记录（GOAL-20261219-6d4c2061 / TASK-6d4c2061-002）

- 执行时间：2026-12-19 19:00–19:01（Asia/Shanghai）
- 依据：`reports/merge-queue-failed-58-disposition-20261219.md`（TASK-6d4c2061-001，58 项逐项明细）
- 账本：`data/audit/merge_queue.jsonl`（248 行）；事件账本：`data/audit/merge_queue_events.jsonl`
- 仓库：`llm-first-loop-mirror`（本机 repo_root）

## 一、执行动作

1. **备份原始账本**（清理前逐字节快照）
   - `data/backups/merge_queue-20261219T190032-before-ledger-clean.jsonl`
   - sha256 `3fdd27dce48d1dfb1eadead24c658bd354591c6a69a1826dd855e2e745608f2b`（与清理前账本一致，501016 bytes）
2. **归档被清理的 58 条历史 failed 行原文**
   - `data/backups/merge_queue_failed_archive_20261219.jsonl`（58 行，sha256 `8f3e49de47f313e88618e3926fdd512eb06b461d346caddf7b3a5d31f1d4086e`）
   - 清单：`data/backups/merge_queue_failed_archive_20261219.manifest.json`（含原行号、queue_id 清单、计数、sha256）
3. **账本逐项落账（仅 58 条历史 failed 行；其余 190 行逐字节未动）**
   - `status`: `failed` → `aborted`（58 处，`replace_all` 精确文本替换）
   - `close_reason`: `preflight_failed` → `ledger_cleaned_history_failed_20261219`
   - 新增 `ledger_cleaned` 元数据：`{"goal":"GOAL-20261219-6d4c2061","task":"TASK-6d4c2061-002","disposition":"无需动作（lane 终态历史项）","original_status":"failed","original_close_reason":"preflight_failed","archive":"data/backups/merge_queue_failed_archive_20261219.jsonl"}`
4. **追加审计事件**（`data/audit/merge_queue_events.jsonl` 第 1111 行）
   - `{"event": "queue.ledger_cleaned", "ts": "2026-12-19T19:01:01+08:00", "count": 58, "buckets": {"rebase": 29, "verify": 13, "human": 16}, "original_status": "failed", "new_status": "aborted", ...}`

## 二、清理前后对账

| 指标 | 清理前 | 清理后 |
|---|---:|---:|
| 账本行数 | 248 | 248 |
| `merged` | 164 | 164 |
| `failed` | 58 | **0** |
| `aborted` | 26 | 84（+58 条历史 failed 清理项） |
| `ledger_cleaned` 标记行 | 0 | 58 |
| 在途队列（lane_queue_status include_terminal=false） | 0 | 0 |
| coordination_status 队列分诊 failed | 58（该 rebase 29 / 该补凭证 13 / 该人看 16） | **0**（0/0/0） |

清理后账本 sha256：`01bf6e481eb2d12718d6eb60ada66643c07d78f37c02eb2babee7b2a5e27fb0d`（518764 bytes）。
逐项一致性校验：58 条 original failed 行仅上述三处变化，其余字段与清理前逐字节等价；其余 190 行（164 merged + 26 aborted）解析后的 JSON 与清理前完全相等（error 0）。

## 三、边界与回滚

- 未新增/修改/删除任何 lane 记录；未触碰任何在途（非终态）队列项（清理前后 include_terminal=false 均为 0）。
- 回滚方式：将 `data/backups/merge_queue-20261219T190032-before-ledger-clean.jsonl` 覆盖回 `data/audit/merge_queue.jsonl`（并可按 manifest 还原事件账本）。
- 说明：写账本通过 `edit_file`（host 工具）完成，因为 execute_command 沙盒对 `data/audit` 有写保护（直接 shell 写会被 seatbelt 拒绝，未绕过）。
