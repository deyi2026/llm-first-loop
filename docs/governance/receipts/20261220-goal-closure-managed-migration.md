# 2026-12-20 Goal 收口受管迁移回执

- 生成时间：2026-12-20T01:46:58+08:00
- 授权：Owner 2026-12-20 00:29 批准（方案 §9.1）；当前指令要求 Phase 0 → 受管迁移 dry-run → Phase 1–4 → N5
- 执行会话：`bea95177-57fe-419f-b76a-e76435aa8bce`
- 脚本：`scripts/migrate_goal_closure_20261220.py` sha256=`b8525e95d1ce9921da926017fcde503f70668c8355973ef0897f0b282742dff0`（执行时版本）
- 注（交付前 lint 清理）：执行后为满足 R9 对变更 Python 文件的零诊断要求，脚本做了 3 处 lint-only 清理（删除 2 个未用局部变量、合并 1 处嵌套 if），无语义变化；交付版 sha256=`f9aea0671662c5d0cba4915fd9555867689edd9acd5c01322855f1d993b4f0b7`
- Preflight：`docs/governance/receipts/20261220-goal-closure-preflight.json` sha256=`8589526289586e62232cff5030fc7b92022e78dfd7cfb0e2c5d11a3bad6b006a`
- 备份：`data/backups/goal-closure-20261220-final-012100` manifest sha256=`2e11a1953306a123f7d4c6439ac30da278deca5c4abdc2a2297d46184307f6d6`
- 应用通道：Host edit_file exact staged output (sandboxed execute_command audit write denied; preflight+staged TaskStore validation, then exact live edits + read-only post-verify)
- 可见 Goal：before={'complete': 127, 'active': 65, 'blocked': 4} after={'complete': 189, 'blocked': 4, 'active': 3}
- 承接新增 Task：`TASK-10c9004a-007`（N7）

## Phase 0 复核改判（原 A→B，残余迁 N7）

- `GOAL-20261102-378b0956`：A→B，承接 `TASK-10c9004a-007`；cp(2026-11-02T11:07) 明载原 objective ④命令净检 payload 误判与 ⑤publish rehearsal 模式仍未做；当前 main 无 publish rehearsal 实现，不能按“仅缺证据”硬收口。
- `GOAL-20261116-6127c9ca`：A→B，承接 `TASK-10c9004a-007`；cp(2026-11-23T17:58) 明载 M0-A 候选 v3 终态 REVISE（P0-新1/P1-新1 未关），lane closed 但 Goal 保持 active 待用户裁决；不能按“已交付”收口。
- `GOAL-20261126-7aa7ee3e`：A→B，承接 `TASK-10c9004a-007`；cp(2026-11-27T04:09) 明载 EVO-20261125-120c7dd9 第2–5项未实施、Goal 保持 active、不登记 evolution_complete；当前源码缺 review_no_verdict/frozen_commits 等，残余迁 N7。
- `GOAL-20261218-3fb84f38`：A→B，承接 `TASK-10c9004a-007`；cp(2026-12-18) 明载原 objective 第3处门槛“分批冻结 diff 2.5M（与 Host 审查材料硬上限同源，需先判定可行性）”本轮未动仍待判定；不能按“只缺自报证据”收口。

## 逐 Goal 结果

| Goal | 处置 | 前→后 | 版本 | tasks |
|---|---|---|---|---|
| `GOAL-20261030-58720fba` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261030-6b1e292a` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261031-3352b7f7` | D | active→complete | 1→3 | done=0, cancel=4 |
| `GOAL-20261031-c5421218` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261101-53b9286c` | A | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261102-378b0956` | B | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261102-50b679be` | A | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261102-77b6b33b` | BLOCKED_NO_ACTION | blocked→(不动) | 2 | 0 |
| `GOAL-20261102-fff09257` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261106-4fcb90bc` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261106-6ea8061d` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261107-59104e61` | D | active→complete | 59→61 | done=0, cancel=0 |
| `GOAL-20261108-6144b502` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261111-0597c978` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261111-1e19d24f` | A | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261111-cf875a50` | A | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261112-8288c11b` | A | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261112-82e4668f` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261113-b6d17fa0` | D | active→complete | 16→18 | done=0, cancel=1 |
| `GOAL-20261115-8c6aa258` | A | active→complete | 19→21 | done=0, cancel=0 |
| `GOAL-20261116-6127c9ca` | B | active→complete | 5→7 | done=0, cancel=0 |
| `GOAL-20261116-a16212ac` | D | active→complete | 10→12 | done=0, cancel=6 |
| `GOAL-20261116-f0858d99` | D | active→complete | 49→51 | done=0, cancel=14 |
| `GOAL-20261117-94401f33` | D | active→complete | 11→13 | done=0, cancel=0 |
| `GOAL-20261118-2b167d44` | D | active→complete | 10→12 | done=0, cancel=0 |
| `GOAL-20261118-c7c2d01d` | D | active→complete | 1→3 | done=0, cancel=0 |
| `GOAL-20261119-93c0a1b3` | D | active→complete | 2→4 | done=0, cancel=0 |
| `GOAL-20261120-71ebeca1` | D | active→complete | 2→4 | done=0, cancel=1 |
| `GOAL-20261120-e22142cf` | D | active→complete | 3→5 | done=0, cancel=6 |
| `GOAL-20261123-01a562e5` | B | active→complete | 4→6 | done=0, cancel=2 |
| `GOAL-20261123-e9f14fe1` | D | active→complete | 10→12 | done=0, cancel=3 |
| `GOAL-20261124-b30ca19b` | D | active→complete | 68→70 | done=0, cancel=6 |
| `GOAL-20261125-0f6d9a2b` | A | active→complete | 2→4 | done=2, cancel=0 |
| `GOAL-20261125-2fe844f0` | B | active→complete | 2→4 | done=0, cancel=2 |
| `GOAL-20261125-3817b87b` | A | active→complete | 4→6 | done=2, cancel=0 |
| `GOAL-20261125-40677ea1` | A | active→complete | 2→4 | done=2, cancel=0 |
| `GOAL-20261125-563d91e0` | B | active→complete | 4→6 | done=0, cancel=1 |
| `GOAL-20261125-6b4c49e9` | A | active→complete | 2→4 | done=2, cancel=0 |
| `GOAL-20261125-f4c500e1` | BLOCKED_NO_ACTION | blocked→(不动) | 3 | 0 |
| `GOAL-20261126-7aa7ee3e` | B | active→complete | 3→5 | done=0, cancel=0 |
| `GOAL-20261126-be8d2942` | BLOCKED_NO_ACTION | blocked→(不动) | 3 | 0 |
| `GOAL-20261126-f5186702` | A | active→complete | 11→13 | done=0, cancel=2 |
| `GOAL-20261127-d199799b` | A | active→complete | 6→8 | done=1, cancel=0 |
| `GOAL-20261129-b96aa6b4` | D | active→complete | 10→12 | done=0, cancel=0 |
| `GOAL-20261201-30a7409d` | BLOCKED_NO_ACTION | blocked→(不动) | 7 | 0 |
| `GOAL-20261201-65487f48` | A | active→complete | 3→5 | done=0, cancel=0 |
| `GOAL-20261201-f4721292` | A | active→complete | 8→10 | done=0, cancel=0 |
| `GOAL-20261203-504b615f` | A | active→complete | 17→19 | done=1, cancel=0 |
| `GOAL-20261204-6c6cca3e` | D | active→complete | 13→15 | done=0, cancel=2 |
| `GOAL-20261204-b81fa931` | B | active→complete | 27→29 | done=0, cancel=3 |
| `GOAL-20261204-c45efff2` | B | active→complete | 30→32 | done=0, cancel=3 |
| `GOAL-20261204-d8868f9a` | B | active→complete | 44→46 | done=0, cancel=1 |
| `GOAL-20261205-75c4c59c` | A | active→complete | 14→16 | done=0, cancel=2 |
| `GOAL-20261206-5f9fcaa8` | B | active→complete | 54→56 | done=0, cancel=1 |
| `GOAL-20261206-e9faa4cc` | B | active→complete | 4→6 | done=0, cancel=1 |
| `GOAL-20261207-3559855f` | A | active→complete | 5→7 | done=1, cancel=0 |
| `GOAL-20261207-6546fb4f` | B | active→complete | 8→10 | done=0, cancel=3 |
| `GOAL-20261209-593475cd` | B | active→complete | 8→10 | done=0, cancel=2 |
| `GOAL-20261210-e45cd68b` | B | active→complete | 34→36 | done=0, cancel=4 |
| `GOAL-20261213-602f66a6` | B | active→complete | 9→11 | done=0, cancel=4 |
| `GOAL-20261215-490c0642` | C | active→complete | 1→3 | done=0, cancel=1 |
| `GOAL-20261215-6949dc14` | B | active→complete | 6→8 | done=1, cancel=1 |
| `GOAL-20261215-7660f060` | A | active→complete | 11→13 | done=1, cancel=0 |
| `GOAL-20261217-0e48c7e6` | A | active→complete | 5→7 | done=1, cancel=0 |
| `GOAL-20261217-be0e85d6` | A | active→complete | 8→10 | done=1, cancel=0 |
| `GOAL-20261218-3fb84f38` | B | active→complete | 2→4 | done=0, cancel=0 |

## Post-verify

```json
{
  "goals_parsed_equal_staged": true,
  "goals_lines": 452,
  "goals_sha256": "53b3d14b15739de292ea08f8ff6a5cb28e9d2705534ac2c0fd04f058bb632d04",
  "workspace_raw_equals_staged": false,
  "workspace_note": "goals.jsonl lines use last-wins duplicate keys for status/updated_at/completed_at/version; json.loads(last-wins) matches staged for all 452 lines; next GoalStore rewrite normalizes.",
  "task_files_final_state_equal_staged": true,
  "task_files_byte_equal_staged_count": 243,
  "task_files_total": 245,
  "task_files_with_extra_append_only_lines": [
    "GOAL-20261120-e22142cf.jsonl",
    "GOAL-20261124-b30ca19b.jsonl"
  ],
  "task_files_with_extra_note": "Two files contain extra append-only Task snapshot lines from the edit transport; final TaskStore replay states are identical to staged.",
  "evolution_suggestions_sha256": "6470e4a5c87b5408f3e778c726806c0a8e09445a4ed200f067ee39f4f7bfb1f0",
  "evolution_exec_log_sha256": "d3b718582fb1b0bc2e232c40383817bd4555c536ba23248516680a0273dd6794",
  "evolution_files_equal_staged": true,
  "visible_counts_after": {
    "complete": 189,
    "active": 3,
    "blocked": 4
  },
  "active_goal_ids": [
    "GOAL-20261220-0b619b4d",
    "GOAL-20261220-10c9004a",
    "GOAL-20261220-96cfffd2"
  ],
  "blocked_unchanged_4": [
    "GOAL-20261102-77b6b33b",
    "GOAL-20261125-f4c500e1",
    "GOAL-20261126-be8d2942",
    "GOAL-20261201-30a7409d"
  ],
  "carry_task_present": "TASK-10c9004a-007",
  "claims_events_note": "data/audit/claims/events.jsonl not updated by edit transport; no Goal/Task state depends on it."
}
```

## Caveats

- Owner 明确授权的一次性受管迁移；不是常规跨会话写入口。
- Phase 0 复核将 4 个原 A 类 Goal 改判 B 类并把残余验收迁入 N7（TASK-10c9004a-007）：7aa7ee3e、378b0956、6127c9ca、3fb84f38。
- A 类 evolution_complete 为受管代登记；86a9864e/20eace3f/dd29a9e1/dd37be50 的部署后真实入口复测未在本次迁移内重跑，note 已如实标注。
- 4 个 blocked Goal 保持终态未改。
- execute_command 对 data/audit 的写保护生效；真实应用经 Host edit_file 将已验证 staged 输出落到 data/audit，随后只读比对（goals 452 行解析等价、tasks 最终状态等价、evolution 文件字节等价）。
- 2 个 task JSONL 含额外 append-only 行但最终 TaskStore 重放状态与 staged 完全一致；claims/events.jsonl 未补写。
