# 代码更新审查与分析建议（2026-12-04）

- 仓库：`~/Project/llm-first-loop-mirror`
- 审查人：本次会话（自审 + 3 个只读子代理分区审查）
- 性质：**只读审查**。未修改任何仓库代码，未运行测试/门禁，未改 git 状态；仅新增本文件与 `.scratch/` 下的探针脚本。
- 所有结论均来自本次工具回执（git/diff/读码/探针实测），不依赖记忆。

---

## 0. 结论摘要

1. **暂存区里躺着一次"整包回退"**：6 个已暂存文件恰好是 PR #171（`b22043ff5` fix(web): bound agent tree topology display replay）的镜像撤销，含删除其回归测试与治理提交记录。在当前工作树直接 `git commit` 会把这次回退带走，而 main 已经在该修复之上继续演进。
2. **未暂存的 EVO-20261126-3215b169 与 main 上已合入的 EVO-20261125-dd29a9e1 是同源分叉**（同一 base blob `6090e4870`），功能重叠（都在做"哨兵可观测"）。不能直接合，需按 main 的 `_parse_git_verbs` 重做。
3. **该 EVO 的 "git 词前提" 经实测会放宽拦截面**：4 类混淆写法（`g\it`、`g"it"`、`gi''t`、反引号拼词）在 main/运行态能被识别或判哨兵，改动后全部放行；文档只承认了 `$(printf g)it` 一例。它同时确实修掉了两类真实误拦。**已实测存在"两者兼得"的最小改法**（见 §2.2）。
4. **main 未推送改动里有一个活性死锁（已独立读码核实）**：`merge_queue.request_merge` 新增"确认时复核预检基线"（`preflight_baseline_changed`），但 `ready_for_confirm` 只有 `merging`/`aborted` 两个出口，工具面没有"刷新基线/重新预检"动作。多 lane 并行下 main 前进后队列项无法确认。
5. **guard 仍有既有漏洞（main 与工作区同样，非本次引入）**：全路径 `/usr/bin/git`、裸 `sh -c`/`bash -c` 载荷、未加引号的 `$(git …)`、`gh pr merge` 远端写 main。
6. **治理状态在拖累所有人**：3 条 11-25~11-27 的 lane 仍被闸计为 live（idle 169–225h，reaper 判 suspect 不能自动收口），导致任何会话的 main 直写都被拒——本次会话两次被只读命令误拦即为实证。
7. **root worktree 处于 detached HEAD 且落后本地 main 98 个提交**，脏项 100+（93 未跟踪 + 9 已跟踪改动）、stash 39 条；运行态服务跑的是 `.releases/69d275a0` 快照，工作区改动不影响线上行为。

---

## 1. 审查范围与基线（事实）

| 项 | 值（工具回执） |
|---|---|
| root worktree HEAD | `0d52015d8`（detached，branch 记录为 `knowledge-flush-r7`，2026-12-03 21:06） |
| `origin/main` | `922d2cf6d`（2026-12-02 17:16） |
| 本地 `main` | `81b972ddc`（2026-12-04） |
| HEAD 落后 | `HEAD..origin/main` 69 提交；`HEAD..main` 98 提交；`main..HEAD` 120 文件 +788/−12891 |
| 未推送代码改动（B 区） | `origin/main..main` 29 提交，src/tests/scripts 共 64 文件 +3963/−589 |
| 工作区脏项 | 93 未跟踪 + 9 已跟踪改动（暂存 4 改 2 删，未暂存 3 改） |
| stash | 39 条（最早 11-22，标注 "owner may claim"） |
| 运行态 | `managed_service_deployment.json` generation 487，`code_root=.releases/69d275a0da…`（2026-12-04 00:17） |

审查对象分三块：

- **A. 工作区未提交代码改动**（9 个已跟踪文件 + 3 个未跟踪代码文件）——本会话自审 + 探针实测。
- **B. 本地 main 相对 origin/main 的未推送改动**（64 文件）——`lane_main_write_guard.py`、`merge_queue.py` 由我自审，其余分 3 组交只读子代理。
- **C. 仓库与治理状态风险**——自审。

---

## 2. A：工作区未提交改动

### 2.1 暂存区 = PR #171 的整包回退（最高优先）

**证据**：`git diff --cached --stat` 为 6 文件 `+11/−210`；`git show b22043ff5 --stat` 为同样 6 文件 `+210/−11`，文件集合完全一致：

- 删除 `docs/governance/submissions/20261129-topology-display-projection.json`
- 回退 `src/llm_loop/core/subagent_topology.py`（删 `recover_for_display`）
- 回退 `src/llm_loop/event_log/store.py`（删 `read_topology_events_for_display` 与 `_topology_projection`）
- 回退 `src/llm_loop/event_log/usage_projection.py`（删 `TopologyEventProjection`）
- 回退 `src/llm_loop/subagent/runner.py`（`_durable_state` 去掉 `display_only` 分支）
- 删除 `tests/unit/test_topology_display_projection.py`（125 行回归测试）

**影响**：

- 工作树内部是自洽的（已 grep：`recover_for_display` / `read_topology_events_for_display` 在工作树内无任何调用方），所以不会立刻报错。
- 但 Web 代理树拓扑展示回到 `runner.topology_snapshot(display_only=True)` → `_durable_state` → `journal.recover` → `store.read(child_id)` 的**全量 transcript 回放**，即 PR #171 要收敛的 CPU 热点复发。
- main 已经在该修复之上继续演进：`origin/main` 的 `subagent_delivery.py:545` 依赖 `read_topology_events_for_display`，且有后续提交 `bc5ee57a2`（topology result display projection, CPU hot-path closure）。一旦把这次回退提交/合并，将与 main 冲突并回退已合入的修复。

**建议**：

- **不要在当前工作树提交**。若回退非有意：先 `git restore --staged`（保留工作树内容再决定丢弃或另存）。
- 若确实要回退 PR #171：必须走 lane，并在 main 最新基线上做（当前工作树落后 98 个提交），同时给出回退理由、影响评估与替代回归测试；不能只做"删代码 + 删测试 + 删治理记录"。

### 2.2 未暂存：EVO-20261126-3215b169（git 词前提 + 拒绝回执可观测性）

改动：`lane_main_write_guard.py`（+217 附近）、`execute_command.py`（回执改用 `format_denial_receipt`）、`tests/unit/test_lane_main_write_guard.py`（+133，含 RULE-AI-35 双向用例）。

**与 main 的关系（必须先处理）**：main 的 `44bde9dc8`（fix(r9): reduce collaboration governance overhead，12-03）已把 `lane_main_write_guard.py` 改了 +351 行，并引入**同类的哨兵可观测机制**（EVO-20261125-dd29a9e1）：`_Sentinel(code, fragment)`、`_parse_git_verbs`、`_sentinel_fragment`、`_wrapper_opaque`、三档拒绝回执与 `judgment`/`sentinel_code`/`trigger` 字段。两边 base 都是 blob `6090e4870`，属平行分叉。若照搬工作区版本，会出现两套哨兵原因通道（`sentinel_reason` vs `_sentinel_out`）和两套回执词汇（`matched`/`sentinel` vs `trigger`/`sentinel_code`）。

**探针实测**（`.scratch/probe_guard.py`，直接调用 `_git_verbs`，对比"工作区 src"与"运行快照 `.releases/69d275a0`"；后者即 main 的 guard）：

| 用例 | main / 运行态 | 工作区（含新前提） | 剥离 `' " \ \`` 后判词的最小改法 |
|---|---|---|---|
| `git commit -m x` | 识别 commit | 识别 commit | 不走快速路径 |
| `g\it commit -m x` | **识别 commit** | **放行** | 不走快速路径（保住） |
| `g"it" commit -m x` | **识别 commit** | **放行** | 不走快速路径（保住） |
| `gi''t commit -m x` | **识别 commit** | **放行** | 不走快速路径（保住） |
| `` `printf g`it commit -m x `` | **哨兵拒绝** | **放行** | 不走快速路径（保住） |
| `$(printf g)it commit -m x` | 放行 | 放行 | 放行（无变化） |
| 事件原命令 `find … \| xargs … ; echo "done $(date +%H:%M)"` | **哨兵拒绝（误拦）** | 放行 | 放行（修好） |
| `echo "lines=$(wc -l < file)"` | **哨兵拒绝（误拦）** | 放行 | 放行（修好） |
| `echo $(git rev-parse HEAD) && ls` | 放行（既有洞） | 放行 | 不走快速路径（无变化） |

结论：

- **收益真实**：两类只读命令的误拦被修掉。本次会话在运行态上两次被同类形态误拦（命令里只是 `$(wc -l < file)` 之类），说明这不是理论问题。
- **代价被低估**：注释只承认 `$(printf g)it` 一类"动态拼词"，但实际只要在 `git` 中间插一个反斜杠或引号就能绕过——这是 1 个字符的混淆，且 main 现在能拦住。
- **最小改法（已实测）**：把快速路径条件从"原文无 `\bgit\b`"改为"**剥离单引号、双引号、反斜杠、反引号之后仍无 `\bgit\b`**"。上表最后一列显示：4 类混淆全部保住，两类误拦仍然修好。误判方向安全（剥离后多出来的 `git` 只会让命令回到正常解析，等同 main 行为）。

**其他观察**：

- `format_denial_receipt` 本身是改进（规则 id 显式出现在回执里），但与 main 的 `judgment`/`sentinel_code`/`trigger` 重复；建议改为渲染 main 的三档字段，而不是新增一套。
- `check_update_ref_main_move` 调 `_git_verbs` 时未传哨兵累积器，其拒绝事实没有 `matched`/`sentinel`/`command_sha256_12`（实测回执只到 `reason/reason_code`）。可观测性在三条规则间不对称。
- 新增测试双向覆盖了"零 git 词必须放行 / 含 git 不可解析必须哨兵"，但**没有**把上面 4 类混淆写成"应拦"回归——这正是回退没被挡住的原因。

**建议**：

1. 不要按现状合入。按"剥离引号/反斜杠/反引号后判词"重做前提，并补 4 个"应拦"用例 + update-ref 回执用例。
2. 在 main 最新 guard 上重做，复用 `_parse_git_verbs`/`_Sentinel`，删除重复的 `sentinel_reason` 通道。
3. 走 lane + R9；验证脚本 `scripts/verify_evo_20261126_gate.py` 目前未跟踪，需要一并处置。
4. 治理记录缺失：`EVO-20261126-3215b169` 在已跟踪文件中只出现在这 3 个代码文件里，`data/evolution/` 下也搜不到——若要落地，先补提交/记录。

### 2.3 未跟踪代码残留

- `src/llm_loop/introspection/session_wake.py`（11-23，约 12KB）+ `tests/unit/test_session_wake.py`：全仓库无任何引用（已 grep `src/tests/scripts`）。实现的是"help_request wake"通道，但未接线；未跟踪意味着一次清理就永久丢失。
- `scripts/verify_evo_20261126_gate.py`（11-26）：EVO 落地验证脚本（显式把工作区 src 插到 `sys.path` 首位，因为运行宿主指向 `.releases` 快照）——未跟踪。

**建议**：二选一（接线落地走 lane / 删除），不要长期停在未跟踪状态。

---

## 3. B：本地 main 未推送改动（29 提交 / 64 文件 / +3963 −589）

### 3.1 自审关键项

#### 3.1.1 `lane_main_write_guard.py`（+351，main）

方向正确、偏严：

- 拒绝回执分三档如实表述（确定命中 / 目标不可解析保守按 main / 未解析出动词的哨兵），哨兵档给原因码与触发片段——修掉了"把哨兵误报成'命令含 git commit 目标 main'"的表述问题。
- wrapper 后载荷扫描豁免 fd 重定向算子（`2>&1`、`&>log`），减少误拦。
- 失效回收收紧：`_worktree_clean` 要求路径是精确 worktree 根、`--untracked-files=all`、并核对 `HEAD` 与账本一致——避免"账本说 merged、工作树其实已改"被当成可回收。

**但拦截面仍有既有洞（main 与工作区同样，非本次引入；已实测）**：

| 形态 | 结果 | 机制 |
|---|---|---|
| `/usr/bin/git commit -m x` | 放行 | 动词识别是精确比较 `tokens[i] != "git"`（`main_guard.py:672`），不认路径形式 |
| `sh -c 'git commit -m x'` / `bash -c '…'` | 放行 | wrapper 集 `_CMD_POS_CWD_UNKNOWABLE`（`main_guard.py:857-864`）不含 `sh`/`bash`，裸 `sh -c` 的引号折叠载荷不在命令位、不触发不透明词哨兵 |
| `echo $(git rev-parse HEAD) && ls` | 放行 | 分词后没有 token 含 `$(`，命令替换哨兵不触发 |
| `gh pr merge 12 --squash` | 放行 | 闸只看 git 动词，远端写 main 不在范围内 |

**建议**：把这 4 类要么补成"应拦"回归（至少前两类），要么在 guard 头部文档里写成明确已知边界——现在文档里"含空白的不透明载荷（`sh -c 'cd x && git commit'`）仍是哨兵"的表述容易被读成已覆盖，而实测只有"wrapper 之后的载荷"才被覆盖。

#### 3.1.2 `merge_queue.py`：确认阶段基线复核造成活性死锁（P1，已独立读码核实）

- `request_merge`（`main` 的 `merge_queue.py:1382-1390`，由 `44bde9dc8` 引入）新增：当前 main 与通过的预检基线不一致时返回 `preflight_baseline_changed`，回执写"刷新基线并重新预检"。
- 状态机实际出口（`entry["status"]` 写入点与守卫）：`queued→preflight`（守卫 1143）、`preflight→ready_for_confirm|failed`（1174/1214/1226）、`failed→queued`（1310/1328 requeue）、`ready_for_confirm→merging`（1357/1398）、`merging→merged`（1422/1427、1489/1494）、任意非终态→`aborted`（1446-1459）。
- 工具面（`tools_merge_queue.py`）只有：`enqueue`（301）→ `request_preflight`（328）→ `run_preflight`（342）、`confirm`（519→`request_merge`）、`done`（528）、`abort`（555）。**没有**从 `ready_for_confirm` 回到 `queued`/`preflight` 的动作；`note_main_advanced` 只标记 `queued` 项（守卫 1271）；`enqueue` 拒绝同 lane 的非终态行（1124）。

**后果**：任何 lane 合并使 main 前进后，其它已过预检的队列项 `confirm` 恒失败，而回执指示的操作不存在；唯一出路是 `abort`（终态，需 reason）+ 重新 `submit`（重跑 S0 预检，丢失队列项身份与历史）。多 lane 并行下这是常态路径而非异常路径（今天 main 就前进过：`81b972ddc`）。

**建议**：给 `ready_for_confirm` 增加显式"刷新基线 → 回到 queued"转移（工具动作），或在 `request_merge` 命中基线变化时把项降回 `queued` 并保留 `verify_ref`；在修好之前，至少把回执改成真实可行路径（"abort + 重新 submit"）。补回归：预检通过后 main 前进 → 项可恢复。

### 3.2 子代理分区审查（转述；除 3.1.2 外我未逐条复核）

三个子代理均只读、未改文件与 git 状态；均未读测试文件（因此**本节不对测试覆盖下结论**），且无 `search_records` 工具。

**组 1：审查/R9/Host 凭证/提权/脚本**（`host_verify_issuer.py`、`review_risk.py`、`review_host_admission.py`、`review_gate.py`、`escalation.py`、`dev_commit_host_authority.py`、`r9_commit.sh` 等）

- 无 P0。授权面（Host 签发、grant 一次性消费、receipt 与 base/head/tree 绑定）未见 fail-open。
- **P1-1** `host_verify_issuer.py:357-360,543-547`：`existing_independent_review_must_settle` 只查是否存在同 `(lane, base, head)` 的非 validation 记录，不看结论与 TTL，全文件也没有淘汰 `_reviews` 的代码。场景：Reviewer 返 REVISE 或记录早已过期后，该候选的 `validate`/`_attest` 永久拒绝，只能改 head 或重跑独审——fail-closed 但没有恢复路径。
- **P1-2** `r9_commit.sh:75` 与 `:434`：`--receipt-status` 要求 `candidate_sha == candidate`，而 `candidate_sha` 只在发布成功后写入。场景：R9 门禁绿但提交被拒时，Owner 查证据恒得 `no_matching_complete_evidence`——恰是 resume 流程要解决的场景。
- P2：`host_verify_issuer.py:210-216` 去掉了"origin/main 跟踪引用须为 base 祖先"的校验（本地 main 落后/分叉时仍可签 `merge` 凭证）；`review_host_admission.py:3478-3495` `_resolve_preflight_node()` 仅 `is_file()+X_OK`（PATH 中任一可写目录即可在审前以 Host 身份执行候选代码，却命名为 `trusted_*`）；`dev_commit_host_authority.py:473-475,209` recovery 模式放行受保护前缀改动且 `verify_subtree` 接受 `120000`（`scripts` 可变符号链接）；`escalation.py:392-395,463-465` 幂等键新增 `origin_goal_generation/origin_workspace` 全等（旧 pending 不再复用→同命令出现第二张卡；workspace 根变化→无法登记唤醒）。
- 措辞：`review_gate.py:17,197,205` 新增"仅对应动作等待，不阻断其他开发"，与 RULE-AI-28 义务表述有出入，建议对齐原文。
- 未读：`scripts/ci_terminal_wait.py`、`scripts/premerge_host_snapshot_issuer.py` 与 13 个测试文件。

**组 2：lane/合并队列/Goal/任务中心/Web**（`merge_queue.py`、`tools_lane.py`、`tools_merge_queue.py`、`goal_coordination.py`、`plan_goal_gate.py`、`task_center_projection.py`、`dev_gate.py`、web 若干）

- **P1** = §3.1.2 的 `ready_for_confirm` 死锁（我已独立核实）。
- P2：`merge_queue.py:1591-1596` `_holder_row` 以 `slot_acquired_at != ""` 判持槽且无超时（升级前崩溃遗留的 preflight 行可永久占槽，全体 `request_merge` 返 `merge_slot_busy`）；`tools_merge_queue.py:534-544` ReviewContinuation 分支仅凭 `task.git_cas[0]` CAS 关 lane，不走新增 `_verified_merge_lane`（merge_commit 取自 args，祖先性/工作树/head 绑定未核）；`dev_gate.py:248-256` base 锚点由 `origin/main` 改为本地 `refs/heads/main`（本地落后时以陈旧基线放行）；`web/human_turn_queue.py:89-102,1039-1050` claim 闸失败由 hold 改为 `cancelled` 终态，且 `active_identity` 读不到即判 `owner_changed`（账本瞬时不可读 → 永久取消已批准的 resume）。
- P3：`merge_queue.py:653-665` `host-local-validation:` 凭证只校验 scope/reviewer 与正则形状，未绑定 ESC 记录或审批人（子代理标注"仅据 diff 推断"）。
- 未读任何测试文件。

**组 3：运行时核心**（`scheduler.py`、`run_context.py`、`wake_authority.py`、`engine*.py`、`factory.py`、`pool.py`、`subagent/runner.py`、`execute_command.py`、`host_access.py`、`schedule.py`）

- 无 P0/P1。
- P2：`runner.py:3617` 子代理 fallback 仅限 rate_limit/provider_busy/period_quota，而主循环 `_is_fallback_eligible_error` 还含 timeout/network/5xx（父子口径不一致）；`runner.py:3647` 降级后余下轮次恒用替补模型且 `SubAgentResult`（:215）无 model 字段（父代理按继承模型采信）；`factory.py:283`+`scheduler.py:64` `action_settled` 注册到进程级全局表、闭包绑定最后一次 `build_engine` 的 data_dir（同进程双 data_dir 引擎会互读 action 终态）；`runner.py:3683` 替补耗尽即终止且不记 `llm_error_count`；`wake_authority.py:320/83/242` 只有 `predicate_ref` 的条目不能提前入场（退化为纯超时，fail-safe）。
- 唤醒授权已核对无越权：旧定时凭据不可升级为事件授权（`wake_authority.py:282`）、提前入场复检 pending+谓词（`scheduler.py:819`）、二次唤醒被 `wake_started_at` 阻止（`scheduler.py:836`），均有回归测试。
- 未核实：`runner.py:2745` followup 路径（若在父上下文执行，显式模型 child 续跑也可能获得 fallback）。

### 3.3 测试与验证观察

- B 区新增测试量很大（`test_host_verify_issuer.py` +278、`test_lane_main_write_guard.py` +311、`test_event_wake_regression.py` +232 等），但三个子代理都没读测试文件，**本次审查不对新增测试的覆盖度下结论**。
- 建议：Owner 会话在全量 R9 前，把 §3.1.2（队列活性）与 §2.2（guard 混淆用例）写成回归用例再跑。

---

## 4. C：仓库与治理状态风险

1. **detached HEAD + 大幅落后**：root worktree 停在 `0d52015d8`，落后本地 main 98 个提交（`main..HEAD` 120 文件 +788/−12891）。在这里做的任何提交都容易丢失或与 main 冲突。建议明确该工作树用途：挂回分支、只读、或丢弃脏改。
2. **暂存区已含回退**（§2.1）：任何一次 `git commit` 都会带上它。
3. **运行态与工作区脱钩**：服务跑 `.releases/69d275a0`（generation 487）。工作区里 EVO 的误拦修复不会生效，需 publish；这也是今天仍被旧行为误拦的原因。
4. **僵尸 live lane 阻塞全员**：`lane_reap(dry_run)` 显示 16 条在途、9 条超时候选全部 `suspect`（不能自动收口）；其中闸计为 live 的 3 条是 `lane-5b063995`（idle 225.6h，tree=dirty）、`lane-b3fd94f7`（191.9h，tree=unknown）、`lane-f61694ea`（169.3h，tree=dirty）。它们使所有会话的 main 直写被判"存在他人 live lane"。建议 owner 人工核：清理/关闭（`lane_close` 带 reason），或把 worktree 处置干净后让 reaper 判定。
5. **stash 39 条**（最早 11-22，多条标 "owner may claim"）未处置。
6. **93 个未跟踪条目**（`data/methods/`、`docs/`、`experiences/`、`ctp/` 等）：知识资产入库流程的产物散在 root 工作区，需要明确哪些该入库、哪些该忽略，避免长期污染状态。

---

## 5. 建议动作（按优先级）

**P0（今天，防损失）**

1. 不要在 root worktree 提交；先 `git restore --staged`（或明确"有意回退 PR #171"并改走 lane）。
2. 决定 root worktree 去向（挂回分支 / 只读 / 丢弃脏改），避免 detached HEAD 上继续堆改动。

**P1（本周）**

3. 修 `merge_queue` 的 `ready_for_confirm` 活性死锁：补"刷新基线"转移或自动降回 `queued`；补回归（预检后 main 前进 → 可恢复）。
4. guard 前提按"剥离引号/反斜杠/反引号后判词"重做，补 4 个"应拦"混淆用例；在 main 最新 guard 上与 `_parse_git_verbs` 合并，去掉重复哨兵通道；回执改为渲染 main 的三档字段。
5. 处置 3 条僵尸 live lane，恢复 main 直写可用性。
6. `host_verify_issuer` 独审记录无淘汰（REVISE/过期后永久拒绝）与 `r9_commit.sh --receipt-status` 取证缺口：补恢复路径。

**P2**

7. guard 既有洞：全路径 `git`、`sh -c`/`bash -c`、未加引号 `$(git …)`、`gh pr merge` —— 补"应拦"回归或写进已知边界文档。
8. `review_host_admission` 的 node 解析加属主/哈希校验；`dev_commit_host_authority` recovery 的受保护前缀与符号链接；`escalation` 幂等键兼容旧 pending；`dev_gate` base 锚点回到 `origin/main` 或双锚；`human_turn_queue` claim 闸瞬时失败不要落终态。
9. `session_wake.py`（含测试）与 `verify_evo_20261126_gate.py`：落地或删除；补 EVO-20261126-3215b169 的治理记录。
10. 处置 39 条 stash 与 93 个未跟踪条目。

---

## 6. 本次审查的边界与未验证项

- 未运行任何测试、门禁或 R9；未修改仓库代码；未改 git 状态。
- 子代理均未读测试文件，组 1 另有两个脚本未读 → B 区测试覆盖度与这两个脚本未判定。
- 除 §3.1.2（merge_queue 死锁）与 guard 相关结论（探针实测）外，§3.2 的条目为子代理读码结论，我未逐条复核，按"待 Owner 复核"对待。
- 探针只调用 `_git_verbs`（不含 `audit_dir`/lane 账本维度），因此"放行/拦截"的结论是动词识别层面的；最终拒绝还要看 live lane 条件。
- 组 3 标注 `runner.py:2745` followup 路径未读。

---

## 附录：探针与证据位置

- 探针脚本：`.scratch/probe_guard.py`（只读；用法 `.venv/bin/python .scratch/probe_guard.py <src_dir>`）。
- main 版 guard 全文与 diff：`.scratch/main_guard.py`、`.scratch/main_guard.diff`；main 版 merge_queue：`.scratch/main_merge_queue.py`、`.scratch/mq.diff`。
- 关键行号（main 版）：`lane_main_write_guard.py:672`（`tokens[i] != "git"`）、`:857-864`（wrapper 集 `_CMD_POS_CWD_UNKNOWABLE`）、`:1862-1950`（`_SENTINEL_REASONS` / `_commit_denial` 三档回执）；`merge_queue.py:1143/1174/1310/1357/1382-1390/1446-1459`（状态守卫、基线复核、abort）。

