# LFL 高效率开发交付、生产级长期运行与功能闭环统一实施设计（2026-12-04）

> 文档性质：**设计文档，不是执行授权**。v1.2（2026-12-04 联合完善）：在 v1.1 开发效率、功能及 UI 闭环基础上，完整纳入生产级长期运行与故障自恢复设计；未实施产品代码、未改变运行态。
> 授权采用「一次批准有界实施计划 + 必要高风险操作按现行规则审批」的建议口径，不要求普通开发逐条重复询问；设计本身不改变 RULE-AI-28 / RULE-AI-35、Host、隐私、远端发布或生产权限。若现行规则尚不支持某项复用/批次授权，须先按治理流程正式调整，不得以本文代替授权。
> 规范性条款以本版 §4、§5、§7、§10、§11 及修订后的 R1–R10、L01–L07 为准；§0.2–0.3、§8、附录 C 为原始调查历史。L01–L07 是长期运行需求及验收编号，复用 R 项已有交付与安全机制，不是第二套实施流程。

- 仓库：`~/Project/llm-first-loop-mirror`
- 原调查基线：本地 main = `81b972ddc4ec456efa123716306231ae0ba8641c`；原 root worktree = detached `0d52015d8`（原调查落后 98 提交）。
- 二次完善时只读核验：本地 main = `231bfb0ef8d318e79c2ee378f25f652a855dd9a7`，远端跟踪 ref = `922d2cf6d47ee2c0dd79285c2d175871a61df580`（未联网核验远端），root HEAD = `0d52015d8cd52c2e1ae0d204cbc42ff69e74c258`。本地 main 新增的仓库路径归一及 `main_head_unknown` 修复已在源码中，不等于已部署；后续先核现状与可信回执，禁止重复实现。
- 文档收尾复核：并行 Lane 又使本地 main 前进至 `facb01060dfe0e5f7f6d5431278a4c9c0fcbe2bb`（restore reviewed three-entry web performance hotfix）；相对 231bfb0ef 仅新增 KnowledgePanel、共享 api.ts、对应测试和治理记录四文件变更，未发现 120000 条目。实际开工以最新 main 为准，核验共享 API 变更并复用已交付性能修复，不覆盖其他 Lane。
- 上游文档：`docs/ANALYSIS-20261204-code-update-review.md`（本设计对其有 **7 处更正**，见 §0.2）
- 联合来源：`docs/design/DESIGN-20261204-production-longrun-reliability-v1.md`（V1，源码基线 facb01060dfe0e5f7f6d5431278a4c9c0fcbe2bb；本次读取的 Git blob 0c1515b8ac22524b6c98cb8ba41fc177d5b201bc）。读取时位于 `.worktrees/production-longrun-reliability-20261204/`，已暂存于其独立文档 Lane、未见合入 main；保留原专项文档及其归属，不跨 Lane 修改。联合验收亦承接该文档所述 V4.1 任务中心交付设计。§11 为联合实施及验收的统一入口。
- 证据分级：**E1 本次工具回执实测** / **E2 本次读码核实（main 版本）** / **E3 只读子代理核实（main 版本，附 file:line）** / **E4 未验证（设计前必须补）**

---

## 0. 摘要

### 0.1 决策表

| 编号 | 需求 | 优先级 | 性质 | 关键约束 |
|---|---|---|---|---|
| R1 | 工作区止损与 root worktree 去向 | P0 | 只读导出 + Owner 决策 | 不在 root worktree 提交；先导出 patch 再动 |
| R2 | 治理通道恢复（原调查 3 条阻断 Lane） | P0 | 保全 + 作用域隔离 + 诊断 | 不自动回收；无关开发不等待；关闭前通知、授权、保全 |
| R3 | 合并队列恢复路径与归因 | P1 | 状态机 + 工具回执 | 不得绕过基线复核；退回后必须重跑机检 |
| R4 | guard 拦截面：补洞 + 收窄误拦 + 钉住偶然安全 | P1 | 解析器 | 双向实测（RULE-AI-35）；不引入 fast path |
| R5 | 信任根清单（symlink / node / 证据可发现性） | P1/P2 | 校验判据 | 三项同形：信任根清单不完整 |
| R6 | 独审记录生命周期（TTL + 重启语义） | P1 | 可信复用与接续 | TTL 不消除审查义务；重启对账；去重与有界恢复 |
| R7 | 子代理模型事实与 followup 装配 | P1/P2 | 运行时热路径 | followup 是唯一可跨会话传播项 |
| R8 | 唤醒与审批边界（predicate_ref / claim 三态） | P0/P2 | 恢复接续 + 输入校验 | R8.2 优先恢复真实审批/CI 闭环；无效资格不重放 |
| R9 | 明确不改项（保留 + 理由 + 补测试/文档） | — | 防退化 | 3 条被测试反向钉住的有意设计 |
| R10 | 高效率交付与完整验收 | P0 | 横向完成条件 | 有界授权、证据复用、真实入口、UI 按钮与业务结果闭环；详见 §10 |
| L01–L04 | 普通任务长期运行、模型预算、自动接续、持久长 Job | P0 | 运行时与恢复 | 移除历史默认硬停；保留真实用户/安全边界；安全检查点、未知副作用不重放 |
| L05–L07 | 任务中心闭环、双端资源、生产稳定性 | P0/P1 | 联合验收 | 复用 UI/E2E；真实 1/4/8 并行及 24h/72h 观察；不新增协调层 |

### 0.2 对上游分析的 7 处更正（拷问产出）

| # | 上游结论 | 更正 | 依据 |
|---|---|---|---|
| C1 | §3.1.2 `ready_for_confirm` 是**活性死锁** | **过度断言**。恢复路径存在（`lane_queue_confirm action=abort` + 重新 `lane_queue_submit`）。真缺陷是三件事：①`tools_merge_queue.py:309-323` 把"基线已过期的 `ready_for_confirm` 重新提交"渲染成**成功形状**的"已在队列"回执（静默无操作、不重跑预检）；②`merge_queue.py:1382-1390` 把"探针不可用"与"真实基线变化"压成同一 `reason_code`；③恢复是终态往返（丢 `queue_id` 连续性与队列侧历史、base 变化需重签 verify 凭证）。需求从"修死锁"改为"恢复路径可用且可归因"。 | E3（子代理 B，5c/5d/5e）+ E2 |
| C2 | §3.2 组2 `tools_merge_queue.py:534-544` ReviewContinuation 仅凭 `git_cas[0]` 关 lane、未核祖先性/工作树/head | **推翻**。review 路径是**事前证明**：`task.authorize_review_tool` → `_authorize_delivery` 在任何 mutation 前核队列项 `merging`+version+六字段身份、`merge_commit == lane.head_sha`、凭证 scope/head/evidence 前缀 + `check_verify_covers_base`、worktree HEAD/branch ref/`refs/heads/main == head`/工作树干净/`merge-base(base,head)==base`、diff 路径 ⊆ 声明 paths（`review_continuation.py:146-147,165-176`）。与 `_verified_merge_lane`（`tools_merge_queue.py:436-463`，非 review 路径的事后证明）是同一组不变量、方向不同。真实缺口是负例 `task_delivery_merge_unverified` **零测试**。 | E3（子代理 B，断言 2） |
| C3 | §3.2 组2 `_holder_row` 无超时可**永久占槽** | **部分确认、影响面窄**。main 无法自造 `status=preflight` + 非空 `slot_acquired_at`（`request_preflight:1153`、`run_preflight:1215/1238` 都清空；唯一写非空的是 `request_merge:1399`，且在同一次加锁重写里置 `merging`）→ 该分支只对**升级前遗留账本行**生效（`:1591-1592` 注释即此意）。仅 `request_merge` 受影响（预检仍可并行推进），`abort`/`run_preflight` 可人工释放；且被 `tests/unit/test_merge_queue.py:665-677` 反向钉住、`scripts/premerge_host_snapshot_issuer.py:175-176` 镜像同规则。需求改为"遗留行可识别 + `merge_slot_busy` 归因正确 + 释放指引"，**不加超时**（加超时会与 Host 镜像规则分叉）。 | E3（子代理 B，断言 1） |
| C4 | §3.2 组1 断言 3（去掉 origin/main 祖先校验）、5a（recovery 放行受保护前缀）、6b（workspace 不匹配不登记唤醒）是缺陷 | **三条都是被测试反向钉住的有意设计**：origin/main 祖先校验由 `cfd952d63` 刻意移除（本地 main 精确相等 + `merge-base(base,head)==base` 仍是硬条件，凭证 scope 限本地、`release_qualified=False`），钉在 `test_host_verify_issuer.py:423-444/463-470/411-420`；recovery 放行受保护前缀有多重补偿约束（`head==base`、lane 必须 `verifying`、`set(paths)==set(lane.paths) and lane.head_sha==head`、变更集等于哈希校验后的 `changed()`、独立 `RECOVERY_DOMAIN` 签名 + `r9-resume-enabled.json`），钉在 `test_dev_commit_host_authority.py:671-692`；workspace 不匹配不登记唤醒钉在 `test_approval_resume.py:186-198`。写成"缺陷待修"会与现有 CI 直接冲突。 | E3（子代理 A，断言 3/5/6） |
| C5 | §3.2 组3 断言 4（替补耗尽不记 `llm_error_count`）是 P2 | **影响为零，移出需求**。`runner.py:3683` 的 `fallback_exhausted` 分支直接 `return`；`llm_error_count` 全文只有三处（初始化 `3443`、自增 `3694`、判定 `4043`），`4043` 从该路径不可达；`SubAgentResult` 无该字段。属死代码整洁项。 | E3（子代理 C，断言 4） |
| C6 | §3.2 组3 断言 3（`action_settled` 双 data_dir 互读）P2 | **降 P3**。生产每进程只 `build_engine` 一次（`cli.py:429/572`、`web/__init__.py:410/671`、`feishu/__init__.py:61`、`wecom/__init__.py:39`、`learning_runtime.py:35` 独立进程）；`action_id = f"svc-{uuid4().hex}"`（`runtime/service_control.py:1603`）跨目录撞号可忽略；读错目录的实际结果是 `read_action` 返回 None → 谓词 False → fail-safe 回退超时。是**潜在多租户隐患**，不是当前缺陷。 | E3（子代理 C，断言 3） |
| C7 | §2.2 "最小改法＝剥离引号/反斜杠/反引号后判词" | **不够，且方向要改**。实测该判据仍把 `$(printf g)it commit`、`$GIT commit`、`${GIT} commit` 放进快速路径（`strip_fp=True`），只是把洞从 4 类缩到 2 类；更关键的是**实测证明 fast path 本身不必要**（`_git_verbs` 0.025–0.040 ms/call，而命中写动词时 `check_git_main_write` 7.411 ms/call）。结论改为：**不引入任何 raw-text fast path**，改为修哨兵 + 补洞（见 R4）。 | E1（探针，evidence://v1/0830164125605d39355592acff8327398d40248e0f6cd5626cdb60088ced6486） |

### 0.3 本次新增的实测发现（上游分析未覆盖）

| # | 发现 | 证据 |
|---|---|---|
| N1 | guard 的命令替换哨兵是**形态依赖**的：引号内 `"$(…)"` 或反引号整串单 token → 触发 `command_substitution` 哨兵；**未加引号** `$(…)` 被 shlex 拆成 `$`/`(`/`…`/`)` 多 token，**不触发**哨兵。 | E1 探针（`gitfree_cmdsubst` 放行 vs `incident_pipeline`/`subst_wc_redirect` 哨兵） |
| N2 | `echo $(git commit -m x)`、`x=$(git commit -m x)` 现在**被拦**，但机制是**偶然**的：靠"位置无关的 git token 扫描"（`main_guard.py:671-674` 的 `if tokens[i] != "git"` 不受 `seg_start` 门控）+ `(`/`)` 子壳栈建模（`:459-490`），而**不是**命令替换哨兵。若将来给 git 识别加命令位门控、或把哨兵改成文本检测而漏掉这条路径，就会静默变成 fail-open。→ 必须用回归钉住（R4.4）。 | E2 读码 + E1 探针 |
| N3 | 除上游列出的 `/usr/bin/git`、`sh -c`/`bash -c` 外，**`./git`、`$GIT`、`${GIT}`、`$(printf g)it`、`bash -lc`、`zsh -c`、`dash -c`、`python3 -c "…os.system('git commit')"` 全部放行**（写能力）。 | E1 探针 |
| N4 | guard 误拦在本会话**真实发生**：`cat > .scratch/lane_ledger.py <<'EOF' …; echo "written: $(wc -l < .scratch/lane_ledger.py) lines"` 被判 `lane_main_write_conflict`（触发原因：命令替换/进程替换），而该命令不含任何 git 写。 | E1（本会话工具回执） |
| N5 | `note_main_advanced` 在 main 上**零生产调用方**（全仓命中仅 docstring、定义、两处文档、两处测试）；生产中唯一运行的陈旧信号是读侧、仅建议的 `tools_merge_queue.py:395-398`，且探针失败时 `bool(main_head) and …` 使其 **fail-open 报 `stale: false`**，与确认侧 fail-closed 不对称。 | E3（子代理 B，5a/5c） |
| N6 | 合并队列**当前为空**（`lane_queue_status` 显式 `repo_root`+`main_head` 回执 0 项、槽空闲；`coordination_status` 队列分诊"当前待办=0"）→ C1 描述的恢复路径问题是**潜伏**的，不是正在阻塞谁。 | E1 |
| N7 | 另一会话（`GOAL-20261204-927d031f`，owner=`chatgpt-…`）正在修"lane_queue_confirm 默认 `~/` 工作区导致 main 探针失败误报基线变化"，候选 `231bfb0ef` 已 R9 全绿（18033 passed/162 skipped/3 xfailed，exit 0，458.15 s）并入审查队列 `q_65f7e7be7cfa`（claimed）；其 11:09 checkpoint 已只读复核 5 条旧脏 lane（`lane-5b063995` 两个代码文件与 main 逐字节一致 `d04d117ea`）。→ R3 必须与其协调，只钉不变量。 | E1（`get_goal` / `coordination_status`） |

---

## 1. 目标与非目标

### 1.1 目标

1. **止损**：让 root worktree 里两块未提交内容（PR #171 整包回退、EVO-20261126 guard 改动）不再有"被一次误 commit 带走"或"被一次清理永久丢失"的风险。
2. **恢复协作通道**：旧 Lane 的处置不阻塞无关隔离开发；仅真正冲突资源和受管 main 写入窗口串行。不得将恢复协作解释为允许直接写 main。
3. **让合并队列的恢复路径真实可用且可归因**（不是"修死锁"）。
4. **让 guard 的拦截面与它的声明一致**：补齐廉价混淆洞、收窄已实证的误拦、把"偶然安全"变成"钉住的安全"。
5. **补齐信任根清单**（symlink / node / 证据可发现性）与**独审记录生命周期**。
6. **把 followup 的模型事实缺口**（唯一可跨会话传播项）收口。
7. 每一项都有**可证伪的验收判据**与**真实入口的实测要求**。
8. 独立工作树中的普通开发、定向测试、审查准备和不冲突的 R9 不因其他 Lane、审批或 CI 等待而停止；仅实际冲突资源与最终合并/部署窗口串行。
9. 对每个影响用户操作的功能，交付须贯通 UI → 正式入口 → 权威状态/副作用 → 回执 → UI 刷新 → 后续接续/完成；无 UI 的内部功能须说明不适用理由，并验收真实工具入口及受影响的 UI 投影。
10. 以缩短开发到可用的关键路径为目标，衡量等待时间、重复验证、人工介入次数及失败恢复；不以降低安全/质量标准换速度。
11. 合法且有真实进展的普通任务不因历史默认轮次/输出额度或连接器等待而失败；可安全恢复的故障自动接续，未知副作用或真实授权/预算耗尽明确等待，不扩大权限。
12. 长期运行不等于单 Run 无限驻留：安全边界保存事实、结算/移交子任务、释放资源，沿原 Goal/Session 接续；生产验收包含双端资源趋势、故障注入与持续运行观察。

### 1.2 非目标（明确不做）

| 不做 | 理由 |
|---|---|
| 不 push、不跑全量测试、不改运行态部署（`.releases/69d275a0`，generation 487） | 分别是 RULE-AI-28 的 `git_push`/`full_test` 准入与生产发布动作，需单独授权；本文是设计 |
| 不清理 39 条 stash 与 93 个未跟踪条目 | Owner 数据，归属与取舍未知 |
| 不改 3 条被测试反向钉住的有意设计（C4） | 改代码不如改需求；会与现有 CI 冲突 |
| 不把 guard 变成沙箱 | 威胁模型见 §1.3；`bash script.sh`、`gh pr merge`、载荷内字符串拼接永远可绕 |
| 不给 `_holder_row` 加超时、不扩展 `note_main_advanced` 守卫 | 见 C3、N5（前者会与 Host 镜像规则分叉；后者零调用方＝死代码） |
| 不引入任何 raw-text fast path | 见 C7（实测收益可忽略，且是 fail-open 面） |
| 不新增主统筹、第二套调度器/账本/授权层，不另造通用持久执行平台 | 复用现有 Goal/Task、队列、EventStore、JobRegistry、受管 Worker 与回执；只补真实缺口 |
| 不以无限整数替代 500，不给所有模型写死更大输出值，不取消显式预算或安全上限 | 长期运行依赖安全接续与实际进展；模型物理、费用、权限、并发和用途边界仍有效 |

### 1.3 威胁模型（必须显式声明，否则需求会无限扩张）

`lane_main_write_guard` 的**设计目的**（其 docstring 记载的两次真实事故）是防**并行会话期间的误写**：① commit 落在共享 worktree 的他人分支；② cherry-pick 直写 main 与他人合并闸竞争。因此本设计把需求边界定为：

- **必须拦**：一切**单 token / 单字符级混淆**就能形成的 main 写（引号/反斜杠拆词、路径限定、变量词、命令替换拼词、解释器 `-c` 载荷）。
- **声明边界、不修**（钉测试 + 文档）：脚本文件（`bash x.sh`、`sh < script`、`make`、`npm run`）、载荷内字符串拼接构造 git 词（`os.system('g'+'it commit')`）、非 git 动词的远端写（`gh pr merge`、GitHub API、`git send-email`）、跨命令状态（先前命令里 `alias`/函数定义）、`CDPATH` 语义（docstring 已声明）。
- **补偿控制**：外层执行闸（execute_command 沙箱/宿主策略）、`review_admission`（git_push/full_test 独立审查）、Host 侧 `premerge_host_snapshot_issuer.py:175-186` 对队列基线的独立重推 + `premerge_host.py:297-308` 的 Ed25519 签名快照。

---

## 2. 需求

> 每条需求给出：**问题 → 需求陈述（可证伪）→ 验收判据 → 优先级 → 证据**。实现设计见 §3（编号对应）。

### R1 工作区止损与 root worktree 去向（P0）

**问题**：root worktree 处于 detached `0d52015d8`（落后 main 98 提交），暂存区是 PR #171（`b22043ff5`）的整包回退（6 文件 `+11/−210`，含删除其回归测试与治理提交记录），未暂存区是 EVO-20261126-3215b169（guard `+217`、execute_command `+6`、tests `+133`，合计 `+317/−39`）。在此工作树直接 `git commit` 会把回退带走；一次清理会永久丢失 EVO 改动。

**需求陈述**

- R1.1 在任何可能改变原工作树状态的操作之前，保全 staged/unstaged 二进制 patch、原 index、HEAD/ref/reflog 及状态清单；未跟踪文件（包括可能属于 EVO 的脚本）单独保全或逐项记录归属与未保全原因。导出物存仓库外私有目录，记录 SHA256、权限、路径及可恢复性。先用隔离临时 index/worktree 演练恢复，不接触他人数据。
- R1.2 在 root worktree 上**不得**产生任何新提交（含 `git commit`、`git stash` 之外的任何写入 refs 的动作）。
- R1.3 默认建议 root 仅作只读保全、从最新 main 建立隔离工作树开发；root 去向的人工决策不阻断无关 Lane。仅在 Owner 明确授权且 R1.1 复核通过后，才可挂回分支或丢弃精确路径的改动。先比较 HEAD/index/worktree blob、reflog 与 index 时间，区分真实回退与基线前移后的反向差异；不得根据 diff 形状直接认定有人故意回退。
- R1.4 若 Owner 判定暂存回退是**有意**的：必须走 lane，在 main 最新基线上做，给出回退理由、影响评估与替代回归测试；不得只做"删代码 + 删测试 + 删治理记录"。（`origin/main` 的 `subagent_delivery.py:545` 依赖 `read_topology_events_for_display`，且 main 有后续提交 `bc5ee57a2`。）

**验收判据**

- 存在两个导出文件，其 `sha256` 与 `git diff --cached` / `git diff` 的输出逐字节一致（复核命令可重复执行）。
- 保全阶段 root HEAD/index/worktree 与快照一致，无新提交/refs 变更；后续若有 Owner 授权的精确处置，记录处置前后差异与恢复证据。
- Owner 的选项记录在案（决策记录含时间与理由）。

**证据**：E1（`git status --short`、`git diff --cached --stat`、`git diff --stat`）；上游 §2.1/§4.1。

---

### R2 治理通道恢复：3 条阻断 lane（P0）

**问题**：`check_git_main_write` 的 commit 判定被**任意**他人 live lane 挡（`main_guard.py:1979` `if commit_hits and live`）。`_split_stale_lanes`（`:1447-1468`）只在 `idle > STALE_AFTER_S(4h)` **且** `_reclaim_basis`（`:1441-1444`）返回 `merged` 或 `clean_worktree` 时才回收；`head` 为空或工作树脏/未知 → 一律按 live（fail-closed）。当前 3 条满足"不可回收"：

| lane | status | head_sha | base_main_sha | worktree | idle | 其它 |
|---|---|---|---|---|---|---|
| `lane-5b063995` | active | `4f115705…`（**== base**） | `4f115705…` | `.worktrees/evo-approval-feedback-20261125`（脏） | 225.9h | paths 2 个 webui 文件；goal `GOAL-20261125-67ef073b`；owner `87e911ed…` |
| `lane-b3fd94f7` | active | **空** | `c6612c7e…` | `.worktrees/perf-three-entry-followup-20261126`（**相对路径** → reaper 判 `tree=unknown`） | 192.2h | `contract_changes` 非空；`lane_role=main`；goal `GOAL-20261126-f5186702`；owner `e9269691…` |
| `lane-f61694ea` | verifying | `1229fa92…`（**== base**） | `1229fa92…` | `.worktrees/task-file-bootstrap-p0-20261127`（脏） | 169.6h | `verify_ref` 空；`closing_since` 2026-11-27T08:07；goal `GOAL-20261127-f1a838d5`；owner `9ac827f1…` |

**关键事实与限制**：原账本的 head_sha 等于 base 或为空，只能证明账本未登记新 head，不能证明实际分支/工作树没有未登记提交。另一会话曾复核 lane-5b063995 两个文件与当时 main 一致；处置前仍须核实际 HEAD、branch ref、祖先关系、staged/unstaged/untracked 和在途 writer。任何无法证明的内容先保全，不能自动丢弃。

**需求陈述**

- R2.1 **不做自动回收**（不修改 `_reclaim_basis` 判据）。三条 lane 的处置是**人工决策**：Owner 在满足 R2.2 前置条件后，用 `lane_close` 带非空 reason 关闭。
- R2.2 关闭前必须满足：①已通过既有协调入口通知 owner 会话，区分入队、真实模型收到、反馈、最终回复；②核实实际 HEAD/ref、未登记提交、staged/unstaged/untracked，保全全部有价值内容并记录摘要，或逐项证明与 main 一致；③保留 worktree 与恢复引用；④CAS 核验 Lane 版本、owner、实际 HEAD 与保全快照未变；⑤Owner 有权明确裁决无响应旧 Lane 的处置，通知未回复不能被当作同意。未授权关闭的 Lane 继续保留，但无关隔离开发不得等待。
- R2.3 拒绝回执给出 head==base/head 为空、idle、工作树可解析/clean/dirty/unknown、冲突资源及恢复入口。只复用已获取事实；现有 _worktree_clean 只返回 bool/None，若要脏文件数须复用同一次 status 的输出，不得另起 Git 进程。未执行检查时字段为 unknown，不能伪造 0。提示为「可申请保全并处置」，不等于可直接关闭。诊断详情按需获取，禁止每次普通 UI 轮询全仓 Git 探测。
- R2.4 写入侧按权威 repo root 解析相对路径并验证真实 worktree 根、仓库身份和允许范围；不能以进程 cwd 代替。旧账本通过受管 CAS 修正，不直接改 JSONL。R2.5（效率验收）：在旧脏 Lane 仍存在时，实测另一个已登记、无重叠的隔离 Lane 能编辑、定向测试、受管分支提交及进入验证；共享 main 直写、他人分支和冲突路径仍拒绝。若已有机制满足则不改代码；若误拦则仅修作用域判定，不放宽 Host 权限。

**验收判据**

- 对已授权处置的 Lane，关闭后 lane_reap(dry_run) 不再列为活跃阻塞；真实受管入口不再把它们列入冲突项。未授权的旧 Lane 不强行关闭，独立开发仍须通过 R2.5。
- 关闭前：各 Lane 的保全清单、实际 HEAD/ref、恢复验证、通知回执及 Owner 裁决齐备；不能以空 patch 证明无未跟踪数据。未处置旧 Lane 时，无关隔离 Lane 的开发与验证实测仍可继续。
- R2.3：构造一条"head==base + 脏 worktree + idle>4h"的账本行，拒绝回执中能看到上述诊断字段；构造一条"head 是 main 祖先"的行，回执中**不**出现可关闭提示（不得诱导误关）。

**证据**：E1（`data/audit/lanes.jsonl` 实读、guard 拒绝回执、`lane_reap(dry_run)`）；E2（`main_guard.py:1441-1468`、`:1979`）；E1（`get_goal` checkpoint 11:09）。

---

### R3 合并队列：恢复路径可用且可归因（P1）

**问题**（更正后，见 C1/N5/N6）：`request_merge`（`merge_queue.py:1380-1390`）在确认时复核预检基线，命中即返回 `preflight_baseline_changed`，回执写"刷新基线并重新预检"；但 `ready_for_confirm` 是非终态，`enqueue`（`:1123-1127` 拒绝同 lane 非终态行）、`request_preflight`（`:1143-1150` 仅 `queued`）、`run_preflight`（`:1174-1177` 仅 `preflight`）、`requeue`（`:1310-1313` 仅 `failed`）四个入口全部拒绝它 → 工具面**没有**回执所指的动作。真实可行的恢复是 `abort`（终态，需 reason）+ 重新 `lane_queue_submit`，但这条路径有三个缺陷：①`tools_merge_queue.py:309-323` 把"重新提交一个基线已过期的 `ready_for_confirm`"渲染成**成功形状**的"已在队列"回执（静默无操作、不重跑预检）；②`request_merge` 把"探针不可用"（`probe_main_head()` 丢弃 rc/stderr，`:1517-1519`；`repo_root` 未配置 → `_git` 返回 `(-1,"","repo_root 未配置")`，`:158-159`）与"真实基线变化"压成同一 `reason_code`，而区分能力已在模块内可用（`probe_main_head_detail():1521-1529`、`check_base_main_current():356-374` 的 `main_head_unknown`、`_classify_main_head_unknown():256-264`）；③终态往返丢 `queue_id` 连续性与队列侧历史，且 base 变化后 `check_verify_covers_base`（`:639-647`）会判 `verify_stale` → 需重签凭证。

**需求陈述**

- R3.1 新增显式转移 ready_for_confirm → queued（优先扩展现有 lane_queue_confirm action=refresh_baseline）。CAS 校验 queue 版本、Lane 版本与 owner；保留 queue_id 和历史预检/凭证用于审计，历史证据不等于当前有效证据。只允许从权威 main 探针与已登记 Lane 快照取得新 base/head/version，禁止调用方任意填写新 base。若 base/head 改变，先由现有受管 Lane 流程完成基线对齐并取得匹配的新凭证；无效 verify_ref 标记失效，不能冒充有效。重新执行四项机检；未通过不得确认合并。仅目标项持槽或身份冲突时拒绝刷新，不因其他 Lane 正在合并而禁止排队/预检。
- R3.2 修静默无操作回执：ready_for_confirm 的重复提交若基线仍有效，返回幂等的 already_queued（明确未重跑）；若已过期，返回 action_required 与刷新入口；探针未知则明确 unknown 与重试入口，不能把所有 ready_for_confirm 都误判为过期。
- R3.3 已有修复（源码核验 main=231bfb0ef）：MergeQueueStore 初始化归一 repo_root，request_merge 已改用 probe_main_head_detail()，探针失败返回 main_head_unknown 并保留原预检和队列版本。先复用该提交及可信验收；仅补验错误分类、读侧投影、恢复操作与 UI 消费，不重复实现。确认侧 fail-closed 不变。
- R3.4 **读侧不得 fail-open**：`tools_merge_queue.py:395-398` 的 `stale` 计算在探针失败时必须报"未知"（如 `stale: null` + `main_head_unknown`），不得报 `false`。
- R3.5 **不扩展 `note_main_advanced` 守卫**（N5：零生产调用方，扩展即死代码；且只读工具承诺 `create=False` 零写副作用，调用方只能放 Host/服务侧）。若将来要"main 前进自动标 stale"，必须作为**独立需求**同时给出 Host 侧调用方与写账本的副作用评估。
- R3.6 **不绕过 Host 侧复核**：Host 侧 `scripts/premerge_host_snapshot_issuer.py:175-186` 会从账本独立重推 `status=="merging"`、`slot_acquired_at`/`slot_owner` 非空、`head_sha==candidate`、`base_main_sha==main`、`last_preflight.main_head==main`、`last_preflight.verdict=="pass"`、`stale is False`、全局恰一持槽者，`scripts/premerge_host.py:297-308` 再消费 Ed25519 签名快照（`:234-272`）。队列侧任何放松都不得使这些条件在 Host 侧失效。
- R3.7 新增 `reason_code` 必须同步 `classify_failure`/建议卡/web 面板的 code 表（`tests/unit/test_merge_queue_failure_class.py:174` `test_bucket_map_covers_all_failure_classes` 要求全覆盖）。

**验收判据**

- 场景 A（基线变化）：预检通过 → main 前进 → 同 queue_id 退回 queued/等待基线对齐 → 受管更新 Lane 快照、检查旧凭证是否仍适用（base 不同则不得直接使用，取得新凭证）→ 四项机检通过 → request_merge → Host 复核 → 实际合并及 Lane/Goal 对账。另测他人持槽时仍可刷新/预检，但不能并发取得同一合并槽。
- 场景 B（探针不可用）：`repo_root` 指向非仓库目录 → `request_merge` 返回 `main_head_unknown`（带 rc/stderr），**不**返回 `preflight_baseline_changed`；`lane_queue_status` 的 `stale` 为未知而非 `false`。
- 场景 C：重复 submit 在有效、过期、未知三种基线下分别返回 already_queued/action_required/unknown；UI 只展示真实状态，重复点击不新增队列项。
- 场景 D（不得绕过）：`refresh_baseline` 之后**不**跑预检直接 `request_merge` → 仍被拒（`not_ready_for_confirm` 或基线条件）。
- 场景 E（回归）：`test_merge_queue.py:141-150` `test_parallel_preflight_requires_fresh_main_at_confirm` 与 `:153-180` `test_main_advance_marks_queued_stale_and_keeps` 仍绿。

**证据**：E2（`merge_queue.py` 上述行号，本次实读）；E3（子代理 B，5a–5e）；E1（队列当前为空）。

---

### R4 guard 拦截面：补洞 + 收窄误拦 + 钉住偶然安全（P1）

**问题**（实测基线见附录 C）：main 版 guard（2242 行）**放行**下列写能力形态：`/usr/bin/git commit`、`./git commit`、`$GIT commit`、`${GIT} commit`、`$(printf g)it commit`、`sh -c`/`bash -c`/`bash -lc`/`zsh -c`/`dash -c`（含 `sh -c "cd /tmp && git commit"`）、`python3 -c "…os.system('git commit')"`；**误拦**下列只读形态：`find … | xargs … ; echo "done $(date +%H:%M)"`、`echo "lines=$(wc -l < file)"`（`command_substitution` 哨兵）；且命令替换哨兵**形态依赖**（N1），`echo $(git commit -m x)` 被拦是**偶然**机制（N2）。

**需求陈述**

- R4.1 **不引入任何 raw-text fast path**（C7）。guard 的性能问题不在解析（0.025–0.040 ms/call），在命中写动词后的判定（7.411 ms/call）。
- R4.2 **补洞**（全部为"单 token / 单字符级混淆"，属必须拦）：
  - R4.2a 命令位 git 词按 **basename** 识别：`/usr/bin/git`、`./git`、`../bin/git`（`main_guard.py:672` 的 `tokens[i] != "git"` 改为 basename 比较；basename 非 `git` 的词如 `git-lfs`、`mygit` 不得误命中）。
  - R4.2b **命令位展开词 → 保守哨兵**：命令位上以 `$` 或反引号开头、或含未加引号展开标记的词，其真实命令名不可静态解析（`$GIT`、`${GIT}`、`$(printf g)it`）→ 哨兵（当 main 上的 commit 判定）。
  - R4.2c 命令位置或可能重新解释为命令的粘合替换 → 哨兵；普通参数中的字面前缀按 R4.3 解析，不因粘合一律误拦。
  - R4.2d **解释器 `-c` 载荷**：`sh`/`bash`/`zsh`/`dash`/`ksh`（含 `-lc`/`-c` 组合）的 `-c` 载荷——**无展开标记**时**递归解析**（复用 `_git_verbs`，cwd 未知按保守 main，深度上限 3）；**含** `$`/反引号/`<(`/`>(` → 哨兵；非 `-c` 形态（`bash script.sh`、`sh < script`、`bash -s`）→ **声明边界**（钉测试 + 文档）。
  - R4.2e 非 shell 解释器 -c/-e 载荷（python/perl/ruby/node）：现有文本识别只作为保守拦截信号，不将「无 git 子串」解释为已证明安全。保持 §1.3 威胁模型，外层正式执行/Host 权限仍是权威；不另造通用解释器沙箱。
- R4.3 **收窄命令替换哨兵**（修误拦）并**统一形态**：以可解析语法与实际执行能力为准，不以是否包含 git 子串作为安全证明；普通引号内参数前缀与命令名粘合须区别。
  - R4.3a 哨兵触发改为**文本检测**（在剥离 heredoc/here-string 后的原文上找 `$(`、反引号、`<(`、`>(`），不再依赖"单 token 内含标记"（N1）。
  - R4.3b 放行判据：明确为非命令位置的普通参数/赋值，且不会被 eval、解释器或 wrapper 当作命令重新执行；替换内容能按同一解析器完整判定不含受保护写操作、未知动态命令或不可解析结构。允许安全的带字面前缀参数（附录 B 的 lines= 例），命令名粘合仍保守拒绝。
  - R4.3c 对替换内部统一递归分析，不以 git 字符串缺失直接放行；深度/输入大小/总解析预算有界，cwd 未知按保守 main，异常/未知返回哨兵。对于声明边界中的不透明脚本，不能将其解释为已证明安全。
  - R4.3d 任何**不满足** R4.3b 且无法递归判定的情况 → 哨兵（fail-closed）。
- R4.4 把偶然安全变成可证伪的行为回归：附录 B 表 1 中各类命令替换/混淆逐条应拦，表 2 合法参数与只读命令逐条应放。测试约束执行能力、位置识别与拒绝结果，不锁死 seg_start 等实现变量名或代码形状。
- R4.5 **回执与可观测性统一**：不新增 `sentinel_reason` 通道；哨兵原因统一走 main 已有的 `_Sentinel(code, fragment)` + `judgment`/`sentinel_code`/`trigger` 三档（`main_guard.py:1946-1961`）。`check_update_ref_main_move` 调 `_git_verbs` 时必须传哨兵累积器，使其拒绝事实也带 `sentinel_code`/`trigger`（当前三条规则间不对称）。EVO 的 `format_denial_receipt` 若保留，只能**渲染** main 的三档字段，不得另立词汇。
- R4.6 **治理记录**：EVO-20261126-3215b169 若要落地，必须补 `data/evolution/` 下的提交/记录（当前在已跟踪文件中只出现在 3 个代码文件里）；`scripts/verify_evo_20261126_gate.py`（未跟踪）随改动一并处置。

**验收判据**（RULE-AI-35 双向实测，方法见 §5）

- **应拦矩阵**（附录 B 表 1，逐行）全部返回拒绝回执，且回执的 `judgment`/`sentinel_code` 与预期一致（`verb_resolved` vs `conservative_target` vs `sentinel`）。
- **应放矩阵**（附录 B 表 2，逐行）全部放行，其中 `incident_pipeline` 与 `subst_wc_redirect` 是本次必须转放的两行。
- **边界矩阵**（附录 B 表 3）行为不变，并有测试钉住 + docstring 明确写出。
- **不回归**：附录 B 表 1 的应拦用例仍拦；附录 C 的 det=True 中明确列为误拦的用例（incident_pipeline、subst_wc_redirect）必须转放，不能同时要求继续拦。
- **真实入口**：按 `method:guard-effectiveness-acceptance-live-replay-receipts-then-full-suite-91b68d5958fd`，逐行回执须来自**真实进程面**（真实工具入口/服务子进程），不以进程内单测绿灯替代；不可构造的行如实标注。
- **完成措辞**：无实测 → 只能声明"代码已提交"；进程内实测 → "本地实测拦截"；真实入口实测 → "护栏已生效"。

**证据**：E1（探针矩阵 + 计时，evidence://v1/0830164125605d39355592acff8327398d40248e0f6cd5626cdb60088ced6486）；E2（`main_guard.py:296-436/438-602/601-756/790-885/1441-1510/1935-2060`）；E1（本会话误拦实例 N4）。
### R5 信任根清单（P1/P2）

**问题**：三项同形缺口——**信任根清单不完整**（钉了脚本没钉解释器；允许了符号链接；证据可发现性把"未发布的绿门禁"排除在外）。

- R5.1（**P1**）`scripts/dev_commit_host_authority.py:209-211` 的 `verify_subtree` 允许 `mode in ("100644","100755","120000")`；符号链接的 blob 内容就是目标路径、**无任何目标限制** → 把 `scripts/ci_gate.sh` 换成符号链接可通过受保护树校验。攻击面：注册一条 `paths` 含受保护路径的 `verifying` lane + 暂存把门禁脚本变成符号链接的变更；产物是本地 feat/fix 分支提交（`[R9_RESUME_LOCAL_ONLY]`，非 main、非 push），但**被污染的树可经合并队列进入 main**。全仓 `grep 120000 -- tests` 无相关命中 → **零测试覆盖**（`120000` 是唯一未测的 mode 分支）。
- R5.2（P2）`src/llm_loop/tools/review_host_admission.py:3488-3495` 的 `_resolve_preflight_node()` 只判 `is_file() + X_OK`；同文件 probe **已**钉 `resolve(strict=True) + sha256`（`:3470-3471`，常量 `_R9_WEBUI_PREFLIGHT_SHA256` 在 `:3452`）；执行侧 `:3517-3519` `isolation: False`，以 Host 身份在 reviewer 启动前运行。**事实修正**：PATH 来自 `legacy_env_snapshot()`（`:3480`）＝**服务进程自己的环境**（`runtime/resolver.py:716 out = dict(os.environ…)`），不是候选提供的；被钉住的脚本**不执行候选代码**（`scripts/r9_webui_preflight.mjs` 只做 fs 探测并拒绝非 `--cwd` 参数）——被执行的是"被替换的解释器"（等价于任意代码以 Host 身份审前执行）；`_resolve_preflight_node` 只读 `LFL_RUNTIME_ROOT`/`LFL_HOME`，**不**回退 `LFL_WORKSPACE_ROOT`（`resolver.py:681-698`）。
- R5.3（P2）`r9_commit.sh --receipt-status` 要求 `candidate_sha == candidate`，而 `candidate_sha` 只在发布成功后写入 → R9 门禁绿但提交被拒时，Owner 查证据恒得 `no_matching_complete_evidence`（恰是 resume 流程要解决的场景）。

**需求陈述**

- R5.1a 二次完善时已执行只读 git ls-tree -r main 检查：main=231bfb0ef 全树未发现 mode 120000 条目；已核 DENIED_PREFIXES 包含 .github/、.githooks/、scripts/、tests/guards/、docs/governance/ 及两个保护源码路径。该基线可选择全面拒绝受保护路径 symlink；实际开工时复核最新 base。若未来已有合法链接，仅允许经明确批准、完全未变的既有条目，不允许改目标/改 mode/新引入链接。
- R5.1b 受保护路径拒绝符号链接，错误码**独立**为 `host_git_protected_symlink_denied`（不覆盖既有码）。
- R5.2 node 解析复用现有受管运行时/Host 安装身份：核验实际解析目标、摘要/版本、可信 owner 与全部可替换祖先目录，避免仅凭路径前缀或服务 uid 即认定可信；PATH 仅可选择满足同一信任判据的受管候选。优先使用既有可信发行清单，不新建签发体系。信任根预检在启动昂贵 Reviewer/R9 前完成，失败给出具体原因和正式修复入口；仍 fail-closed。
- R5.2b **必须配套显式升级流程**：钉太死会让 node 升级/多版本部署直接 `trusted_r9_preflight_node_unavailable` → 全量测试/push 审查整体不可用；macOS 上 node 常在用户目录（nvm/homebrew）→ owner 判据按部署实际 uid 设定，否则自锁。
- R5.3 支持未发布候选的只读证据发现：按权威 attempt/候选身份及日志摘要定位可信归档，校验完整性、来源、路径与现行回执判据，标注未发布。发现证据不等于授予 resume/merge/release 资格；实际消费仍由既有签发/受管入口独立校验，不信任仅凭目录名或自报摘要的文件。
- R5.4 设计层面维护一张**信任根清单**（probe 摘要常量、node 身份判据、回执归档目录命名与 `candidate_sha` 语义、受保护路径 mode 允许集），后续同类缺口按表补。

**验收判据**

- R5.1：构造"受保护路径下新增 `120000` 条目"的候选 → 拒绝并带 `host_git_protected_symlink_denied`；基线既有 symlink（若存在）**不**被误拒（RULE-AI-35 双向）。
- R5.2：构造"PATH 中可写目录里的 node"→ 拒绝；构造"被替换的 node（非钉住摘要）"→ 拒绝；正常部署的 node → 通过。（前两者当前**零测试**。）
- R5.3：R9 绿但未发布的候选 → `--receipt-status` 能定位证据并标注"未发布"；伪造 `attempt-*` 目录 / 错 head/base 的目录 → 仍 `no_matching_complete_evidence`（放行方向，必须实测应拦输入）。

**证据**：E3（子代理 A，断言 4/5/2）。

---

### R6 独审记录生命周期（P1）

**问题**：`host_verify_issuer.py:358-360`（`start_local_validation`）与 `:540-542`（`_attest`）用**存在性**判断"存在同 (lane, base, head) 的非 validation 记录"——不看 `final_answer`/verdict、不比较 `created` → 一条 Reviewer 返回 REVISE 的记录、或早已超过 `_REVIEW_TTL_S`（`:49` = 3600 s）的记录，会让 `start_local_validation` 与 validation 记录的 `_attest` 恒抛 `existing_independent_review_must_settle`。全文件对 `_reviews` 只有三处写入（`:389/:454/:523`），`grep 'del self._reviews|_reviews.pop|_reviews.clear|popitem'` **零命中** → 无淘汰路径。对照 `:383` 复用路径**看** TTL、`:250` `_resume_terminal_review` 也按 TTL 过滤。

三点修正：①"永久"仅限 **HostVerifyAuthority 实例生命周期**——`_reviews` 是纯内存 dict（`:187`），`factory.py:962-973` 在 `build_engine` 建一次，**服务重启即清空**（= 现存的绕过面）；②**重跑独审不能**恢复 validate 路径——`start_review`（`:401-425`）没有这条检查，新记录只是再加一条，`:358` 的 `any()` 仍被旧记录命中；真正可恢复的只有改 head/base（key 变化）或重启进程；③fail-closed 但失败码语义是"必须 settle"，而系统**没有 settle 通道**。

**需求陈述（v1.1 安全与效率裁决）**

- R6.1 TTL 仅表示记录/凭证的可用期限，不表示审查义务消失。统一三处判据，区分 in_flight、PASS、REVISE/FAIL、UNAVAILABLE、expired、unknown_after_restart；同一冻结候选的有效 PASS 优先走现有可信复用/签发入口，不再启动重复 Reviewer。REVISE/FAIL 即使过期也不得降级为本地验证；必须修复后按规则补审或正式重新审查。UNAVAILABLE/expired 可按既有授权恢复、换合规模型或重开独审，不把旧记录永久当作运行中的锁。
- R6.2 优先复用现有可信审查/凭证账本，持久保存最小的候选身份、审查义务、状态、回执引用、失效原因与接续指针；不要求持久化完整 _reviews 或模型上下文。重启后先对账；缺失/不可读记录为 unknown，不可借重启或等待 TTL 获得原本不具备的 local_validation 资格。仅在现行风险策略明确允许本地验证且无未解决的独审义务时使用该路径。
- R6.3 审查执行与连接器等待解耦，使用既有后台任务、回执和巡查；超时先查询真实 job/child 状态，禁止盲目重启、重复消费凭证或并行重复审同一候选。相同身份的并发请求合并为一个在途任务；材料过大按既有可信分批审查机制接续，不降低审查覆盖。失败/过期应有可操作恢复入口及明确下一步。

**验收判据**

- 同一冻结候选并发请求只启动一次 Reviewer；有效 PASS 在原有授权范围内可复用，重复查询不消耗新凭证。
- 未过期或过期 REVISE/FAIL、重启后审查义务未知、篡改/撤销/错候选证据均不能走不合格的本地验证；已具备独立本地验证资格的低风险候选仍正常通过。
- Reviewer 超时/连接器断开 → 查原任务 → 已完成则复用、仍在跑则继续观察、确实失败才受管接续；重启前后身份、回执和状态可核验，未解决审查不会永久占锁。
- 保留既有独审模型独立性、签发权限、候选精确绑定与 _resume_terminal_review 回归。

**证据**：E3（子代理 A，断言 1）。

---

### R7 子代理模型事实与 followup 装配（P1/P2）

**问题**（子代理 C 核实，均在 main）：

- **#6 followup（P1，唯一可跨会话传播）**：`runner.py:2700-2710` 的 `child_model_ref = str(current_model_label.get() or "").strip()` 用的是**父当前 label**，不是 child 原显式模型（对比 `run()` 的 `:2839-2845` `requested_model or inherited_model`）；`:2739-2746` 直接调 `_execute_subagent`，绕过 `_run_reserved_child`（`:1424-1439` 的 `allow_fallback` + token 保护）与 run/start 的四重守卫（`not model`/`not model_role`/`not review_isolated`/`not is_canary`；run `:2960`、start `:2125-2127`）；`role_clients` 不传 → planning/router child 的续话**丢失角色路由**；**条件性跨会话泄漏**：`:2735-2737` 在 `child_model_label` 为空时**不设 token**，`:2748-2749` 也就不会 reset，而 fallback 在 `:3648` 执行 `current_model_label.set(model_label)` → 写进**父 context**，`lifecycle.py:436` `run_model_label = _current_model_label.get()` 会把它固化为本 run 后续轮次的 label → 之后所有 child 继承替补模型（可达前提：父 `run_model_label` 为空；生产 `kpi.py:51-54` 每轮注入非空 planned_label，故为条件性风险）。未被绕过：`:2649-2658` 拒绝 `review_isolated` child 续话。
- **#2 模型事实（P2）**：`SubAgentResult` 无 `model` 字段，降级事实只进 `logging.info`（`:3643-3646`）→ 父代理按继承模型采信。reviewer/canary/显式模型/角色四条敏感路径已被排除。
- **#1 fallback 白名单（P2）**：`runner.py:3615-3620` 用「白名单 kind ∩ `fallback_eligible`」双门（kind ∈ {`rate_limit`,`provider_busy`,`period_quota`}），主循环只有 `fallback_eligible` 一重门（`core/loop/engine_services/fallback.py:125-126`；`llm/errors.py:340-347` + `:431-451/393-399/527-532` 显示 timeout/network/empty_response/model_permission/server_error(5xx) 全部 `fallback_eligible=True`）。子代理落入白名单外时**不是**"如实失败一次"，而是 `raise` → `:3659` except → `:3795-3829` 同签名连击计数 → **同一模型重试到第 3 次才熔断**（`same_error_streak >= 3`），期间每轮烧掉 child 轮次预算。白名单由 `0475ae456`（2026-12-02，**无 body、无设计文档**）引入 → **收窄理由无据可查**（本轮唯一无法从代码自证意图的点）。

**需求陈述**

- R7.1（**P1**）followup 走与 run/start 同一装配点：统一 policy 入口；`current_model_label` token **无条件 `set`**（拿 token 以便 reset）；显式带上 child 原模型与角色；`allow_fallback` 由 child 原模型/角色决定（保守默认 `False`）。**风险约束**：followup 有"记账标记先落盘再执行"的顺序契约（`:2700`）与 `FOLLOWUP_MAX_ROUNDS`；若改走 `_run_reserved_child` 会引入 topology journal/lease 副作用（`:1566-1577` `generation_released`）→ **必须先确认 followup 语义不需要这些**，否则会污染 child 的 durable topology；**更安全的最小改动**是只补 token + 显式传 `allow_fallback=False`（或按 child 原模型重解析）。
- R7.2（P2）`SubAgentResult` 加 `model: str = ""`（实际服务 label）与 `fallback_used: bool`，在成功点 `:3654` 写入、`_result_payload` **无条件**输出（去掉 `:690-691` 的 `if result.model_role` 条件）；`_result_payload/_result_from_payload`（`:677-730`）**双向持久化必须同步加字段**，否则跨进程读回旧 payload 会静默丢失。**不得**做成"父代理必须采信"的强约束——字段只是如实标注。
- R7.3（P2）复用主循环的错误分类与既有角色/模型策略，不再为普通子代理无意义地重复同一失败模型。先用真实子代理入口验证 5xx 的安全替补条件，再补 server_error；timeout/network 先区分请求未发送、已发送结果未知、可安全重试，不盲目扩大。显式模型、角色路由、Reviewer/canary 不得静默降级。记录请求/实际模型、原因、尝试次数、耗时及终态；工具副作用未知禁止重放。
- R7.4 #4（`llm_error_count`）作为同一改动的副产品：标注 `:3683` 路径不经 `:4043` 汇总，或删除不可达自增语义；**不单独立项**。

**验收判据**

- followup 续话用 child 原模型/角色：构造"显式模型 child + 父 label 为空" → 续话后父 run label **不**被替补模型污染、child 仍用原模型；`review_isolated` child 续话仍被拒。
- `SubAgentResult` 回执含 `model`/`fallback_used`，且跨进程读回不丢。
- 真实普通 child 触发 server_error 时，在策略允许且可安全重试的条件下替补并返回实际模型；显式模型、Reviewer、角色限定及结果未知场景不静默降级。timeout/network 未获扩展裁决时保留原安全边界。
- 既有 `test_subagent_provider_routing.py:91/118/132/160`、`test_agent_followup.py`（7 条）、`test_fallback_integration.py:62/100/216` 仍绿。

**证据**：E3（子代理 C，断言 1/2/4/6）。

---

### R8 唤醒与审批边界（R8.2 P0，R8.1 P2）

**问题**

- R8.1 `predicate_ref` 静默丢弃：`core/scheduler.py:728-736` 的全部约束（wake=True、非周期、闭集、`predicate_ref` 必填）都在 `if event_predicate:` 之内，`predicate_ref` 单独给出**零校验**；`to_dict`（`:202-205`）把该字段整个丢掉，`_projection`（`wake_authority.py:320-323`）也不落私有账本；工具 schema 写"与 `event_predicate` 配套必填"（`tools/builtin/schedule.py:166-169`），实现层只有单向校验（`:204` 取值、`:439` 直传）→ 模型拿到**成功回执 + 纯超时唤醒**，无拒绝无警告。三重门（`wake_authority.py:240-243` 的 `event_bound`、`scheduler.py:171` 的 `armed`、`scheduler.py:76-77` 的 `_predicate_satisfied`）确实把它挡在提前入场之外（fail-safe），但"静默丢弃 + 成功回执"是诚实性缺口。
- R8.2 escalation resume claim 的**不对称**：`web/human_turn_queue.py:100-103` + `:1040-1051`。两种"读不到"形态结论不同——**(A)** `active_identity` 返回 `None`（账本文件不存在 → `goal.py:473-474 return None` → `goal.py:290-291`）→ `escalation_resume_owner_changed` → `cancelled`，且**不可逆**（`enqueue_once` 查重键覆盖含终态的全部条目 `:500`+`:521-527`；压缩回执持久化在 `operation_receipts` `:1326-1333`；两个重新入队方只在 `"enqueued"` 时动作 `queue_recovery.py:341`/`routes.py:3179`）→ 该 request id 的唤醒**永久**无法再投；**(B)** 账本损坏抛 `GoalStoreCorruptionError`（`goal.py:512-518`）→ `:1040` **无 try** → 异常穿透 `dispatch_claim` → 条目保持 `queued`（**不会**取消）。真缺陷是：同一谓词在**入队侧可重试**（`resume_enqueue_once` 不匹配只返回 `held:owner_switched`，`escalation.py:1683-1685`），入队后却落终态。历史：`f588d0b23` 把 `self._hold_locked(head, gate_reason)` 换成终态，同时 `cfa2435d5` 的 `except (OSError, RuntimeError, ValueError): self._hold_locked(head, "escalation_resume_admission_unavailable")` 被整体删除。

**需求陈述**

- R8.1 在 `scheduler.py:728` 之前加**对称校验**：`if predicate_ref and not event_predicate: raise ValueError("predicate_ref requires event_predicate")`（与既有 `event_predicate requires predicate_ref` 同形态，落在落盘前）。风险极低：现有条目形态逐字不变（`to_dict` 本来就不写该字段），`test_phase3_m4_predicates.py:127-141`"老条目形态零变化"不受影响；唯一行为变化是此前静默通过的调用现在返回 ERROR。
- R8.2a claim 闸三态：身份已验证一致 → 按既有准入执行；已证明不一致/撤销/过期 → 拒绝并记录；账本缺失、损坏或暂不可读 → hold/退避，禁止执行且不误取消。复用现有 GoalStore/队列状态与恢复机制，按会话隔离，暂扣项不能永久占 FIFO 或拖住其他会话。
- R8.2b 有界退避建议初始 5s/15s/60s、上限 5min（按现有配置与实测校准）；超过自动重试预算转为可恢复等待/人工处理，不得假装完成。仅可恢复的失败允许经原 request/operation ID 对账后重新入队；必须先重新验证当前 Goal generation、workspace、审批资格及副作用未发生。已消费、撤销、错身份或结果未知的操作不得盲目重放；过期授权走正式重新申请。UI 展示原因、下次巡查、继续/重新申请入口。

**验收判据**

- R8.1：只给 `predicate_ref` → ERROR；成对给出 → 成功且字段落盘；老条目读回形态不变。
- R8.2：账本缺失/损坏 → hold，不执行、不取消、不阻断其他会话；恢复后自动接续一次；预算耗尽 → 可见等待，符合资格时恢复；已证明身份不同/已消费/撤销仍拒绝。实测审批、CI 终态、服务重启及重复事件，核验无重复副作用。

**证据**：E3（子代理 B 断言 4、子代理 C 断言 5）。

---

### R9 明确不改项（保留 + 理由 + 补测试/文档）

| 项 | 处置 | 理由 | 补什么 |
|---|---|---|---|
| `host_verify_issuer` 去掉 origin/main 祖先校验 | **保留** | `cfd952d63` 刻意移除；本地 main 精确相等（`:208`）+ `merge-base(base,head)==base`（`:217`）+ 工作树干净仍是硬条件；凭证 scope 限本地、`release_qualified=False`；远端一致性是发布依赖（`:213-215` 注释） | 若要恢复，用**独立错误码** `lane_remote_tracking_diverged`，**不**覆盖 `lane_base_or_head_stale`；并显式声明 `test_host_verify_issuer.py:423-444/463-470/411-420` 是"要改"还是"要保"（本设计选**要保**） |
| `dev_commit_host_authority` recovery 放行受保护前缀 | **保留** | 多重补偿约束（`head==base`、lane 必须 `verifying`、`set(paths)==set(lane.paths) and lane.head_sha==head`、变更集等于哈希校验后的 `changed()`、独立 `RECOVERY_DOMAIN` 签名 + `r9-resume-enabled.json`），钉在 `test_dev_commit_host_authority.py:671-692` | 仅补 R5.1 的 symlink 缺口 |
| escalation workspace 不匹配不登记唤醒 | **保留** | 钉在 `test_approval_resume.py:186-198`；防"唤醒错工作区的审批"（`f588d0b23`） | 若要放宽，必须**同时**放宽 `create`（`:396-397`）与 `approval_resume_active`（`:1631-1634`），否则造出"卡片复用但仍无法唤醒"的半吊子状态 |
| escalation 幂等键含 `origin_goal_generation`/`origin_workspace` → 第二张卡 | **保留机制，补可观测性** | `origin_run_generation` 刻意**不**在键里（`test_escalation.py:129-158`）；放宽正是 `f588d0b23` 想防的 | 在 Goal 世代推进时把旧 pending **显式作废**（`status → failed/superseded` + 可读原因），而不是让它静默失配；补"goal generation 变化 → 第二张卡"与"workspace 根变化后无法登记唤醒"的端到端用例（当前**零测试**） |
| `mark_merged` 允许空 `merge_commit`（记 `merge_commit_source="unrecorded"`，`:1430-1435`） | **保留**（记录层面软点） | S0 人工登记流程依赖（`:1431-1432`） | 可选收紧：在 `lane_queue_confirm action=done` 侧要求非空，或让 `mark_merged` 在空 commit 时返回 `ok:false`；须与 Host 签发流程一起改 |
| `dev_gate` base 锚点用本地 `refs/heads/main`（`dev_gate.py:251-255`） | **保留锚点，补非阻断新鲜度事实** | 刻意去网络依赖（`cfd952d63`）；该回执是 disposable dev 凭证（`scripts/dev_gate.py:2`、`release_qualified=False` `:391`，消费侧 `dev_commit_host_authority.py:641-644,686` 要求 False）；R9 续跑链同样锚本地 main（`r9_commit.sh:556,617,642`） | 若 `refs/remotes/origin/main` 存在且 ≠ 本地 main，加 **warning/blocker 字段** `local_main_behind_origin`（**不得** fail-closed，否则离线开发不可用；`test_dev_gate.py:492-498` 已钉离线性质）；新增字段必须同步 `dev_commit_host_authority.py:641-643` 的**整字典相等**比较 |
| `_holder_row` 遗留 preflight 持槽 | **保留规则，补归因** | 见 C3 | `_holder_view` 增加 `legacy_preflight_holder: true` 与 `slot_age_s`（复用 `_parse_iso` `:528`）；`:1375` 的 detail 按持槽者实际 status 生成；`merge_slot_busy` 回执补"用 `lane_queue_confirm action=abort` 释放该遗留行"的提示；同步 `scripts/premerge_host_snapshot_issuer.py:175-176` 的镜像规则 |
| `llm_error_count` 不可达分支 | 归入 R7.4 | 见 C5 | 注释或删除 |
| `action_settled` 双 data_dir | **P3 登记** | 见 C6 | 若将来 `data_dir` 变 per-workspace，必须把 data_root 从闭包移到求值时；改则必须同 patch 更新 `test_phase3_m4_predicates.py:47/74/93/130` 与 `test_event_wake_regression.py:19/175`（它们直接读写 `scheduler._EVENT_PREDICATES` 并把 `["action_settled"]` 当函数调） |
| `gh pr merge` 等非 git 远端写 | **声明边界** | 威胁模型 §1.3 | 文档 + 测试钉住"不拦"；由 `review_admission`/Host 闸覆盖 |
| 脚本文件（`bash x.sh`/`sh < script`/`make`/`npm run`） | **声明边界** | 脚本内容不在命令文本里 | 文档 + 测试钉住 |

---

### R10 高效率交付与验证纪律（P0，所有需求的横向完成条件）

- R10.1 保留 RULE-AI-35 双向实测和 RULE-AI-28 独立审查要求；优先真实入口、真实候选和可追溯回执，单元测试不替代真实生效。纯文档/展示文案按现行规则判定适用范围，不虚构豁免。
- R10.2 一次有界实施授权覆盖已批准范围内的普通开发、定向测试、修复与接续；独立审查、Host 高风险动作、远端发布、生产切换按现行正式入口执行。批次集中交付，不要求每个小修复独立完整 R9/部署。
- R10.3 每项需求记录「需求 → 实现 → 定向回归 → 真实入口 → UI/业务结果 → 交付证据」；缺失一环不得标记完成。状态分为已设计、已实现、定向通过、冻结候选验证通过、已合入、已部署、实机验收通过。无 UI 的功能必须说明理由。
- R10.4 先核验已有成果与在途 Lane，避免重复实现。231bfb0ef 已合入本地 main 的 R3.3 部分，按 §10.1 补验剩余缺口。单问题族单 writer；无重叠工作可并行。
- R10.5 复用精确绑定且仍有效的可信 Reviewer/R9/Host 回执；候选或依赖变化时按现行规则核验复用资格，只补必须的范围；若不能证明复用，最终候选执行一次必要完整 R9。不得用旧 PASS 覆盖新树，不得以测试日志存在冒充正式凭证。
- R10.6 运行态生效需独立授权。优先本地合格交付，远端同步按发布需求集中进行；统一部署只切换实际受影响服务，版本身份/健康/回退可核验。历史 generation 487 仅是原调查快照。
- R10.7 详细实施批次、UI 按钮契约、真实闭环矩阵、效率指标及完成判据见 §10；这些是本设计的验收要求，不是本次已执行结果。
---

## 3. 实现设计

### 3.1 R1 实现（只读导出 + Owner 决策）

**导出（只读，不写 refs、不改原工作树）**

1. 记录实际 HEAD/ref/reflog、index 摘要、staged/unstaged/untracked 清单、在途 writer；使用 binary patch 分别保全暂存与未暂存内容，原 index 与有价值未跟踪文件单独保全，记录权限和 SHA256。
2. 在私有目录复核快照一致性，使用隔离临时 index/worktree 演练恢复；有并发 writer 或快照变化时重新获取稳定快照。禁止把备份写进待提交目录。
3. 默认建议 root 保持只读，新的开发从最新 main 建立隔离 Lane；不需要等待 root 清理才能开发。禁止全量 stash/reset/checkout 或未经批准写 refs；若 Owner 决定丢弃/挂回，仅对已确认精确路径执行受管操作。
4. 若反向差异是 index 与 ref 基线错位，只在确认无其他 writer 后按精确路径受管对齐；若是真实回退，另走正式 Lane。任何失败保持原数据与可恢复快照。

### 3.2 R2 实现

**执行序列（需授权）**

1. 重新枚举旧 Lane 的实际状态，不依赖历史 3 条的数量或旧版本。核对实际 HEAD/ref/祖先关系、未登记提交、index、staged/unstaged/untracked；按 R1 的保全方式保存，或逐项证明与 main 一致。
2. 复用 help_request/任务中心协调，记录真实 owner 会话、投递、模型反馈及最终回复；设定有界巡查，不重复派发活跃 Run。无回复时提交 Owner 明确裁决，不自动关闭。
3. Owner 授权后，按当前版本和快照 CAS 通过 lane_close 处置，保留 worktree/恢复引用；失败或冲突重新核对，不盲目重试。
4. 复核旧 Lane 不再占用相关治理资源；在其余 live Lane 存在时验证无重叠隔离分支提交/验证仍可执行，真实 main 直写仍受保护。

**R2.3 回执诊断**：复用 _reclaim_basis/_worktree_clean 已取得的事实，未知字段明确 unknown；同一次 status 输出可派生脏文件数，不能新增每次拒绝的 Git subprocess。R2.4 路径归一绑定权威 repo root 与真实 worktree，旧账本仅受管修正。R2.5 不改自动回收安全判据，只在实证存在无关隔离开发误拦时修作用域。

### 3.3 R3 实现

**状态机与恢复（复用 merge_queue.py / tools_merge_queue.py）**

- ready_for_confirm → queued：同 queue_id，校验 expected_version、当前 Lane owner/版本/候选身份；保留历史证据但取消旧预检的合并资格。若 main 探针未知，不改 base 或丢弃原预检，只返回原因和重试入口。
- main 已变化：由现有 Lane 受管流程完成基线对齐，重新核验凭证；base/head 不匹配的旧 verify_ref 仅作历史引用。新凭证与当前 Lane 快照一并绑定后重新机检。不得让 queue 单独改 base、lane_version 或伪造资格。
- 他人持槽不阻止本项退回、准备、验证；仅最终 request_merge 获取全局槽时执行原有排他约束。目标项已 merging 时不得刷新。Host 独立复核与签名条件不变。
- 重复 submit 返回已存在且有效、需要恢复、状态未知三种明确结果。读侧 stale 为 true/false/null，未知不得报 false。
- 231bfb0ef 已实现 repo_root 归一和 request_merge 的 main_head_unknown；以最新实现为基线补分类/读侧/恢复测试，避免重复修改同一函数。code 表、建议卡及 UI 统一消费权威 reason_code。
- CAS 冲突返回最新版本和可执行下一步；不得静默成功。自动接续使用已有队列/事件/巡查，不增加全局锁或主统筹 Run。回滚需处理已退回的队列项，保留其历史，不能直接删除恢复入口后留下孤儿状态。

### 3.4 R4 实现

**解析层改动点（`lane_main_write_guard.py`，main 2242 行）**

1. **basename 识别（`:672`）**：把 `if tokens[i] != "git"` 改为 `if not _is_git_command_word(tokens[i])`：
   ```python
   def _is_git_command_word(tok: str) -> bool:
       if tok == "git":
           return True
       if "/" not in tok:          # 相对/绝对路径限定形式才需要 basename
           return False
       return tok.rsplit("/", 1)[1] == "git"   # /usr/bin/git、./git、../bin/git
   ```
   **不**改位置无关扫描（`:671` 的 `seg_start = False` 在 git 判定之前）——这是 N2 的偶然安全来源，R4.4 要求加结构性断言钉住。basename 非 `git` 的词（`git-lfs`、`mygit`）不得误命中。

2. **命令位展开词哨兵**：在 `seg_start` 为真的分支内（`_CMD_POS_TRANSPARENT`/`_CMD_POS_CWD_UNKNOWABLE`/赋值词分支之后、cd 分支之前）加：
   ```python
   if seg_start and _is_unresolvable_command_word(tokens[i]):
       return _sentinel("dynamic_command_word", _sentinel_fragment(tokens[i]), _sentinel_out)
   ```
   `_is_unresolvable_command_word(tok)`：`tok.startswith("$")` 或 `tok.startswith("`")` 或含 `"$("` / `` "`" `` / `"<("` / `">("`。注意引号已在 shlex 层剥离，"原引号形态"不可见 → 保守按"含标记即哨兵"。

3. **替换检测改为文本级（`:424-429`）**：把 `any("$(" in _tok or ... for _tok in tokens)` 改为在 `text`（已剥离 heredoc/here-string）上正则扫描，产出**替换出现列表**（span、是否独立词、是否命令位、内部文本）。

4. **收窄判据 + 递归（R4.3b/c）**：对每个替换出现：
   - 命令位置/可重新解释的粘合替换 → 哨兵；普通参数的字面前缀不是自动拒绝理由；
   - 对内部统一调用现有解析器，cwd 未知（空字符串），深度上限 3 并限制总解析预算；未知动态命令、嵌套无法解析或异常 → 哨兵；
   - 只有完整证明不涉及受保护写操作且不处于命令重新解释位置，才不产生哨兵。不得按 git 子串缺失直接放行。

5. **解释器 `-c` 载荷（R4.2d/e）**：新增 `_INTERPRETER_C = {sh, bash, zsh, dash, ksh}`（含 `-c`/`-lc` 组合旗标解析）与 `_INTERPRETER_E = {python, python3, perl, ruby, node}`（`-c`/`-e`）。命令位命中解释器词后：
   - 取其后载荷 token（跳过已知旗标）；
   - 载荷含 `$`/反引号/`<(`/`>(` → 哨兵 `interpreter_payload_unresolvable`；
   - shell 解释器且载荷无展开 → 递归 `_git_verbs(payload, cwd="", depth+1)`；非空 → 合并；哨兵 → 哨兵；
   - 非 shell 解释器 → 载荷剥离 `'` `"` `\` `` ` `` 后含 `git` 子串 → 哨兵 `interpreter_payload_mentions_git`；
   - 无 `-c`/`-e` 载荷（`bash script.sh`、`bash -s`、`sh < f`）→ 不拦（边界）。
   **不得**把 `sh`/`bash` 加进 `_CMD_POS_CWD_UNKNOWABLE`（那会让 `bash -c 'ls'` 也变哨兵，误拦面过大）。

6. **回执统一（R4.5）**：`check_update_ref_main_move` 传 `_sentinel_out`；`_SENTINEL_REASONS` 增补新原因码文案；`format_denial_receipt`（若保留）只渲染三档字段。

**递归的安全约束（必须写进实现）**

- 深度上限 3；超限 → 哨兵。
- 递归的 cwd 一律 `""`（未知 → 保守当 main），**不得**继承父 `shell_cwd`（载荷内 `cd` 不可静态判定）。
- 递归入口必须复用同一个 `_sentinel_out`（哨兵原因不丢）。
- 递归中任何异常 → 哨兵（不得吞掉后放行）。

**测试（R4.4 + 附录 B）**

- `tests/unit/test_lane_main_write_guard.py` 增：附录 B 表 1 全部"应拦"（含 7 条混淆）、表 2 全部"应放"（含 2 条必须转放）、表 3 边界钉住；
- 行为回归优先：附录 B 中真实写能力与安全参数成对测试；不以源码字符串断言锁死未来解析器重构。若需要结构性测试，验证命令替换与命令位置识别的不变量，而非指定变量名/代码形状；
- 三档回执断言：verb_resolved / conservative_target / sentinel 各至少一条；仅 sentinel 分支要求 sentinel_code 与 trigger 非空。

**失败模式与回滚**：安全方向的误拦仍是效率缺陷，须按真实开发命令矩阵归因；不新增可随意关闭护栏的运行时 flag。以独立可回滚提交和已验证的受管发行版本回退，任何安全放宽必须正式授权并实测。

### 3.5 R5 实现

- **R5.1**：`verify_subtree`（`:209-211`）按 R5.1a 的统计结论二选一：基线无 symlink → `require(mode in ("100644","100755"))`；基线有 → 保留 `120000` 但在 recovery 分支额外要求"不引入新 symlink 条目"（与 base 的 mode 比对）。错误码 `host_git_protected_symlink_denied`。补测试：受保护路径新增 `120000` 被拒；基线既有 symlink 不被误拒。
- **R5.2**：按 R5.2 的同一信任判据解析受管 node，预检前置；正常 Mac/Deepin 安装与升级须有正例，非可信可替换路径/摘要不符为负例。复用现有受管升级/可信清单，不用可写 PATH 前缀兜底。
- **R5.3**：`r9_commit.sh --receipt-status` 增加 probe 模式（按 (lane, base, head) + `log_sha256` 定位归档目录，标注"未发布"）；伪造/错配目录仍 `no_matching_complete_evidence`。属放行方向 → 实测应拦输入。
- **R5.4**：在本文档维护信任根清单表（见附录 D 占位，实施时补全）。

### 3.6 R6 实现

- 将独审状态判断统一到现有可信审查记录/签发入口；保留精确身份、审查义务、终态、TTL、回执摘要、接续指针。现有 _reviews 可继续作为进程内运行缓存，不是重启后资格的唯一来源。
- 同一候选的有效 PASS 走既有复用入口；在途任务返回原 child/job ID；失败、过期或未知进入相应恢复路径。不能以 TTL 或重启消除 REVISE/FAIL 或未知审查义务。
- 只补最小持久化事实与恢复接口，不建立新审查服务。前置环境预检、异步观察、去重、模型替补按现有授权与独立性约束执行。
- UI/审批卡显示真实状态、资格有效期、复用/失效原因、下次接续；真实正反例见 R6 和 §10。

### 3.7 R7 实现

- **R7.1（最小安全改动优先）**：①`:2736` 改为**无条件** `old_ctx_model = current_model_label.set(child_model_label or "")`（拿 token）；②`:2739` 显式传 `allow_fallback=False`（保守）或按 child 原模型/角色重解析；③把 child 原模型与 `role_clients` 从 child 记录读出并传入（`run()` 的 `:2839-2845` 是参照实现）。**若**要改走 `_run_reserved_child`，必须先证明 followup 不需要 topology journal/lease 语义（`:1566-1577`），否则只做①②③。
- **R7.2**：`SubAgentResult` 加 `model: str = ""`、`fallback_used: bool = False`；`:3654` 成功点写入；`_result_payload` 无条件输出；`_result_from_payload` 同步读取（**双向**）。
- **R7.3**：按 R7.3 复用错误分类与角色策略，先实测 server_error 后最小修改；不写死模型名。对可安全替补的错误不重复烧同一模型轮次；对结果未知或显式模型不自动扩大授权。
- **R7.4**：`:3683` 前加注释说明该路径不经 `:4043` 汇总（或删除不可达自增）。

### 3.8 R8 实现

- **R8.1**：`scheduler.py:728` 之前加对称校验；不改 `to_dict`（保持"老条目形态零变化"）。
- **R8.2**：按 R8.2a/b 复用 GoalStore 身份详情与队列 hold/退避；同一 operation ID 对账后恢复，已知无效资格不重放，未知副作用先核验。将等待项从可运行队列隔离，确保其他会话可运行；恢复/重新申请入口及 UI 状态同步测试。

### 3.9 R9 实现（补测试/文档清单）

只补测试与文档，不改行为：`task_delivery_merge_unverified` 负例测试；escalation"第二张卡"与"workspace 变化后无法唤醒"端到端用例；`dev_gate` 的 `local_main_behind_origin` 非阻断字段（含 `dev_commit_host_authority.py:641-643` 整字典相等同步）；`_holder_row` 遗留行归因字段与 Host 镜像同步；guard 边界矩阵（表 3）测试钉住；docstring 与威胁模型对齐。

### 3.10 R10 实现（验证脚手架）

- 一个可重复执行的 guard 验收脚本（建议 `scripts/verify_guard_gate.py`）：读入附录 B 三张表（YAML/JSON），逐行调用**真实入口**（工具 schema 层而非仅 `_git_verbs`），比对期望回执（`ok`/`judgment`/`sentinel_code`/`trigger`），输出逐行 PASS/FAIL 与不可构造行清单。
- 队列验收脚本：场景 A–E 的可重复驱动（构造账本 + main 前进 + 探针不可用三种环境）。
- 全量套件纳入验收谓词；红名单逐条归因。

---

## 4. 实施顺序、依赖与门禁（效率优先）

| 批次 | 内容 | 依赖与并行 | 完成条件 |
|---|---|---|---|
| A / P0 止损与开发解阻 | R1 保全、R2 旧 Lane 处置与作用域验收、最新 main/在途工作对账、环境预检 | root/旧 Lane 的 Owner 决策只阻塞其自身处置；无关隔离 Lane 可立即开发 | 原数据可恢复、无关 Lane 可提交/测试、main 保护仍有效 |
| B / P0 交付与恢复底座 | R3、R5.3、R6、R8.2 + L03/L04 共用的回执、任务身份、恢复和长 Job 入口；同步 UI | 先核已有 Worker/队列/凭证；231bfb0ef 已有部分修复；共享路径单 writer | 原任务可查询、审批/CI/审查自动接续、未知副作用 HOLD、无重复执行 |
| C / P1 护栏与信任根 | R4、R5.1、R5.2；R9 相关负例 | 可与 B 的不重叠路径并行；R5.1 已有基线统计，开工复核 | 双向真实入口、正常开发命令不过拦、可信运行时升级可用 |
| D / P0 长期运行与模型 | L01/L02/L03：轮次/输出配置迁移、截断接续、真实进展与资源让出；R7、R8.1 共用模型路由/唤醒 | 可与 B/C 无重叠部分并行；engine、client、finalizer、队列重叠接口统一实施 | 超过历史轮次的有进展任务可完成，显式限制仍有效，故障恢复及模型事实真实 |
| D2 / P0/P1 产品与资源 | L05/L06 + R10：任务中心、配置/状态 UI、资源热点、并发与故障回归 | 每个问题族同步 UI，不等最后补接线；复用现有共享快照 | 真实任务及按钮闭环、资源可释放、1/4/8 并行无无关阻塞 |
| E / 集中交付 | 冻结组合候选、定向/集成回归、可信凭证复用、必要独审与完整 R9、受管合并 | 同一候选不重复启动；互不冲突的 R9 可并行；仅实际合并槽串行 | 当前最终树与证据精确匹配，P0/P1 无未解决缺陷 |
| F / 一次部署与实机闭环 | 受管发布、Mac/Deepin 适用验证、桌面/手机实际点击、L01–L06 与 E2E 对账 | 正式授权；只切换受影响服务；持续观察不占合并槽 | 功能/交付阶段完成，生产稳定性仍按 G 单独记录 |
| G / P1 生产稳定性 | L07：同一可信发行工件的 24h 检查点及 72h 稳定性观察、恢复耗时与资源趋势 | 后台观察，不占开发 Run、R9 或合并槽，不阻塞无关 Lane；异常按风险处理 | 生产级 Goal 仅在适用稳定性证据齐备、无未解决 P0/P1 时关闭 |

**依赖原则**：不要将 A 的全部历史治理清理设为 B/C/D 开工前置条件。只等待真正共享的文件、工作树、凭证或合并槽。不得在 root 脏工作树直接提交；不得通过直接修改账本、跳过审批或伪造证据解除阻塞。

**联合实施约束**：R6/L04 的审查与长 Job 接续、R7/L02/L03 的模型路由与输出、R8/L03/L05 的审批/CI/事件唤醒、R10/L05/L06 的 UI 与资源验收分别共用实现与证据；不得按两个文档重复建 Lane、重复审查或部署。原长期运行设计要求不打断在途知识工具交付：先核实其真实状态及有效凭证，非冲突开发可并行。

**冲突面**：R3.3 的 231bfb0ef 已合入本地 main；R4 与历史 EVO 改动先保全、择优复用，不叠加 raw-text fast path；R5.1 统计按最新冻结 base 复核；R6/R5.3 共享证据链应由单 writer 或明确接口协调。

**门禁通则**：每个问题族定向回归，最终交付批次集中审查/完整 R9（按现行规则和有效凭证复用资格执行）。本地受管合并与远端发布区分；无发布需要不强制每次小改 push。远端同步仍遵守受管 push、CI、保护合并。不得将本设计当作更改 RULE-AI-28/35 的授权。

---

## 5. 验证方案

### 5.1 guard（R4）双向实测

- **应拦矩阵**（附录 B 表 1）逐行：期望 ok=false 与对应 judgment；仅 sentinel 类型要求 sentinel_code/trigger 非空。verb_resolved/conservative_target 不能强造哨兵字段。
- **应放矩阵**（表 2）逐行：期望 `ok=true`（无拒绝回执）；其中 `incident_pipeline`、`subst_wc_redirect` 为本次必须转放的两行。
- **边界矩阵**（表 3）逐行：行为与文档一致，且有测试钉住。
- **不回归**：附录 B 表 1 仍拦；附录 C 中明确列为误拦的两行必须转放，其他原应拦行为不退化。
- **方法**：真实入口（工具 schema/进程面）逐行回执；全量套件纳入验收；不可构造行如实标注（R10.2）。

### 5.2 合并队列（R3）

场景 A–E（见 R3 验收判据）驱动脚本 + 既有回归（`test_merge_queue.py:141-150`、`:153-180`、`:665-677`；`test_merge_queue_failure_class.py:174`；`test_premerge_gate_host.py:244,252`；`test_premerge_host_snapshot_issuer.py:186,296,507`）。

### 5.3 其它闸/护栏的应拦输入清单

| 需求 | 应拦输入（必须实测） | 应放输入（双向） |
|---|---|---|
| R5.1 | 受保护路径新增 `120000` 条目 | 基线既有 symlink（若存在）；普通 `100644`/`100755` 变更 |
| R5.2 | PATH 中可写目录的 node；被替换的非钉住 node | 正常部署的钉住 node |
| R5.3 | 伪造 `attempt-*` 目录；错 head/base 的归档目录 | R9 绿但未发布的真实候选 |
| R6 | REVISE/FAIL（含过期）、重启后独审义务未知、篡改/撤销/错候选 | 有效 PASS 可信复用；原本合格的本地验证；超时/过期走正式接续 |
| R8.1 | 只给 `predicate_ref` | 成对给出；老条目读回 |
| R8.2 | 已证明身份不同、已消费/撤销/过期资格 | 缺失/损坏→hold，恢复后自动接续一次，其他会话不受阻 |

### 5.4 必须仍绿的既有回归（摘录）

`test_lane_main_write_guard.py`（含 EVO-dd29a9e1 分组）、`test_merge_queue*.py`、`test_tools_merge_queue.py`、`test_review_continuation.py:241-254`、`test_host_verify_issuer.py:411-420/423-444/463-470/1256-1260/1263-1273`、`test_dev_commit_host_authority.py:671-692`、`test_approval_resume.py:186-198/201-213/229/284`、`test_escalation.py:119-126/129-158`、`test_dev_gate.py:340-353/492-498`、`test_subagent_provider_routing.py:91/118/132/160`、`test_agent_followup.py`（7 条）、`test_fallback_integration.py:62/100/216`、`test_phase3_m4_predicates.py:47/74/93/107-141`、`test_event_wake_regression.py:19/151-222`、`test_review_preflight_registry.py:25-116`。

### 5.5 验收证据落盘

每条需求的验收必须落盘：用例 ID、候选身份、脚本/命令、真实入口与权威回执、预期/实际状态、产物 SHA256、执行时间、适用 UI 操作和结果、恢复/负例结果。sentinel_code/trigger 仅在 sentinel 分支必填，其他判断类型不得强造字段。按 §10 的完成谓词对账，禁止把不可构造或未运行用例登记为 PASS。
---

## 6. 风险与回滚

| 风险 | 影响 | 缓解 | 回滚 |
|---|---|---|---|
| R4 递归/新哨兵引入过拦 | 只读命令被挡（效率损失） | 正反矩阵、真实开发命令和性能基线 | 回退已验证的受管版本，不关闭安全护栏 |
| R4 收窄命令替换哨兵引入新洞 | main 写被绕过 | 按语法/执行能力递归，未知保守；真实入口双向实测 | 受管回退至已验证的严格版本 |
| R3 新转移被当作绕过基线复核 | 合并未预检候选 | 权威 Lane/base/head/凭证重新绑定、四项机检、Host 独立复核 | 保留 queue_id/历史；受管恢复已退回项后回退 |
| R3 与 `q_65f7e7be7cfa` 语义分叉 | 归因混乱、回归红 | 只钉不变量；实现前看其最终 diff；rebase 后重跑场景 A–E | 归因改造可独立回滚到单 `reason_code` |
| R2 误关他人 lane | 未提交工作丢失（**数据**） | 前置条件：通知 owner 会话 + 导出 patch + 保留 worktree；不自动回收 | `lane_close` 不可逆 → 只能靠 patch 恢复；故前置条件是硬要求 |
| R5.1 全面拒绝 symlink | recovery / 非 recovery 路径 fail-closed（若基线已有 symlink） | **E4 统计先行**，按结论二选一分支 | 恢复 `120000` 允许集 |
| R5.2 node 信任根配置错误 | 审查整体不可用 | 前置预检、可信安装/升级路径、双端正例 | 受管回退已验证运行时，不降低身份校验 |
| R6 TTL/重启 | 审查义务被错误消除，或旧记录永久阻塞 | 持久最小审查义务与可信回执；TTL 只失效资格；正反例及重启接续 | 恢复严格判据并保留回执，不能重启绕过 |
| R7.1 改走 `_run_reserved_child` | topology journal/lease 副作用污染 child durable topology | 最小改动优先（token + `allow_fallback=False`）；先证 followup 不需要这些语义 | 回到现状（但保留 token 修复） |
| R7.2 双向持久化漏改一端 | 跨进程读回静默丢字段 | 两端同步 + 回归 | 字段可选，回滚＝不下发 |
| R8.2 hold 有界参数不当 | FIFO 堵塞或永久丢失 | 按会话隔离等待、退避、可恢复入口、幂等对账 | 保留待处理记录，受管恢复，不静默取消 |
| guard 改动影响所有会话的命令闸 | 全局性误拦/漏拦 | 隔离候选真实入口双向实测，集中发布 | 不发布或受管回退到已验证版本 |
| 合并后不 publish | 线上仍是旧行为（今天被误拦的根因之一） | R10.6 独立授权；设计不假设线上已变 | — |

---

## 7. Owner 决策与有界授权

建议一次批准 §4 A–E 的明确开发范围、允许工作树/路径、测试范围、期限及预算；普通开发和必要修复在授权范围内连续执行，不逐项请求批准。本文不是实际批准，现有权限规则不变。

| 必须由 Owner 决策的事项 | 默认建议 |
|---|---|
| root 脏改及旧 Lane 的数据处置 | 先保全，root 只读；关闭/丢弃/改 refs 仅在精确证据和授权齐备后进行，不阻塞其他 Lane |
| 超出现有可信复用或风险策略的门禁变更 | 不自动放宽；按治理规则批准并双向实测 |
| 模型 fallback 扩展及信任根升级 | 保留显式模型/Reviewer 独立性；以真实失败和升级验收决定范围，不扩大无关权限 |
| 远端 push/发布、生产切换、回退 | 集中处理；按正式 Host/发布授权，不因本地开发完成自动执行 |
| 其他未验证或非必要事项 | 作为独立后续项，只有真实依赖才阻塞对应任务 |

原 §7 的 12 个逐项裁决不再作为全项目串行门槛。R3 恢复语义、R5.1 只读统计、R6 状态与恢复设计、R10 UI 验收均纳入本版实施建议；旧历史裁决不代表已经获得执行授权。

---

## 8. 拷问记录

本节保留原始调查与当时裁决，供追溯；其中关于 TTL 放行、旧 Lane 无提交、替换解析及独立开关的历史建议已由 v1.1 R2/R4/R6/§10 更正，不作为实施依据。

### 8.1 grill_me 锚定问题（4 个数字是否实测）

`grill_me`（depth=3，focus=edge_cases/failure_modes/security）锚定了我正文里的 4 个数值，逐个回答：

| 锚点 | 答 | 来源 |
|---|---|---|
| "3 条"阻断 lane | **实测** | guard 拒绝回执逐条列出（`lane-5b063995`/`lane-b3fd94f7`/`lane-f61694ea`）+ `data/audit/lanes.jsonl` 实读三行 + `lane_reap(dry_run)` 9 条超时候选中这 3 条被闸计 live。失效边界：若 Owner 关闭其中任一条，数字变为 2——设计不依赖具体条数，只依赖"存在 head==base/空 且脏/未知的 live lane"这一形态。 |
| "2242 行" guard | **实测** | `read_file` 回执"共 2242 行"（`.scratch/main_guard.py`，其 sha256 与 main blob 及 `.releases/69d275a0` 的 guard 一致）。失效边界：行数只用于说明改动规模与审查成本；R4 的改动点全部按 file:line 锚定，不按行数。 |
| "0.040 ms" 解析耗时 | **实测** | 探针 200 次循环：`_git_verbs` gitfree 0.040 / gitcmd 0.025 / incident 0.025 ms per call。失效边界：这是**进程内**测量，不含 Python 启动与模块导入；结论（fast path 收益可忽略）依赖"命中写动词后的判定成本远大于解析"，后者由下一行保证。 |
| "7.4 ms" 判定耗时 | **实测** | 探针 5 次循环：`check_git_main_write` gitfree 0.042 ms vs gitcmd **7.411 ms**（`audit_dir` 不存在、`workdir=/tmp`）。失效边界：这是**下界**（无 live lane、无 `_is_ancestor`/`_worktree_clean` 的多 lane 成本）；真实拒绝路径更贵 → 结论方向不变（fast path 更不划算）。 |

### 8.2 本轮实质拷问与结论

| # | 拷问 | 结论 | 对设计的改变 |
|---|---|---|---|
| Q1 | 合并队列的"死锁"是真的吗？ | **不是**。`abort` + 重新 `lane_queue_submit` 可用（子代理 B 核实 `enqueue` 守卫与恢复路径） | 需求从"修死锁"改为"恢复路径可用且可归因"（C1、R3） |
| Q2 | 给 `ready_for_confirm` 加"刷新基线"会不会架空基线复核（TOCTOU 防护）？ | 会——如果允许"只刷新基线、不重预检" | R3.1⑥ 硬约束"退回后必须重跑四条机检"；R3.6 Host 侧独立重推不变 |
| Q3 | 扩展 `note_main_advanced` 到 `ready_for_confirm` 是不是最小修复？ | **不是**：零生产调用方（N5），扩展即死代码；只读工具承诺 `create=False` 零写副作用 | 否决该方案（R3.5） |
| Q4 | guard 的 fast path 值不值得？ | **不值得**：实测 0.025–0.040 ms vs 7.411 ms；且是 fail-open 面（EVO 已实证 4 类混淆回归） | 否决（C7、R4.1） |
| Q5 | "剥离引号/反斜杠/反引号后判词"够不够？ | **不够**：`$(printf g)it`/`$GIT`/`${GIT}` 仍进快速路径（`strip_fp=True`） | 改为"命令位展开词→哨兵 + 粘合替换→哨兵"（R4.2b/c） |
| Q6 | `echo $(git commit -m x)` 现在被拦，是设计还是偶然？ | **偶然**：位置无关 git token 扫描 + 子壳栈；命令替换哨兵本身形态依赖（N1/N2） | R4.4 结构性断言 + 回归钉住 |
| Q7 | 收窄命令替换哨兵会不会开新洞？ | 四条件判据（独立词 / 非命令位 / 内部无 git / 无嵌套展开）+ 含 git 词则递归；其余一律哨兵 | R4.3b/c/d |
| Q8 | 递归解析解释器载荷会不会引入新 fail-open？ | 风险在深度、cwd、展开、哨兵传播、异常 | §3.4 递归安全约束（深度 3 / cwd 一律 `""` / 含展开即哨兵 / 复用 `_sentinel_out` / 异常即哨兵） |
| Q9 | guard 的威胁模型是什么？ | 防误写 + 防单 token/单字符级混淆；**不防蓄意规避**（脚本文件、载荷内拼接、非 git 远端写） | §1.3 + R9 边界 + 附录 B 表 3 |
| Q10 | 3 条 lane 能不能自动回收？ | **不能**：`_reclaim_basis` 要求 merged 或 clean_worktree；这 3 条脏/未知。但 `head==base` 或空 → 无提交可丢 | 不改回收判据；人工关闭 + 保留 worktree（R2.1/R2.2） |
| Q11 | 关 lane 会不会踩别人在途工作？ | 三条 owner 会话与 goal 各不相同；另一会话已复核 `lane-5b063995` 两文件与 main 一致 | R2.2 前置条件（通知 + patch + 保留 worktree） |
| Q12 | 信任根三项是不是同一类？ | 是：信任根清单不完整（node 没钉 / symlink 没收 / 证据可发现性排除未发布候选） | R5.4 统一清单 |
| Q13 | `host_verify_issuer` 加 TTL 会不会把"重启绕过独审"从偶发变常规？ | **会** | R6.2 必须同时定义重启语义与留痕 |
| Q14 | followup 为什么升 P1？ | 唯一可跨会话传播：丢 child 原模型与角色路由；父 label 为空时 token 不 reset → 替补模型固化进父 context | R7.1 + 最小改动优先 |
| Q15 | 子代理 fallback 白名单该不该直接对齐主循环？ | **不该一次全开**：收窄理由无据可查（`0475ae456` 无 body/无设计文档），扩到 timeout/network 无实测依据 | R7.3 只补 `server_error`，其余待裁决 |
| Q16 | `human_turn_queue` 的"瞬时不可读"会不会永久取消？ | 只有 `active_identity` 返回 `None`（账本缺失）会；异常型不会（`:1040` 无 try，异常穿透） | 修正上游表述；R8.2 三态 + 有界 hold + 逃生口 |
| Q17 | RULE-AI-35 对本设计的约束？ | R4/R5/R6/R8 都是闸/护栏类；R4.3/R6.1/R8.2 属放行方向 → 双向实测；完成措辞分级 | R10.1/R10.3 + §5 |
| Q18 | 与在途工作冲突吗？ | R3.3 与 `q_65f7e7be7cfa` 改同一函数区域 | 只钉不变量 + rebase 重验（R10.4） |
| Q19 | 上游分析里哪些"缺陷"其实是有意设计？ | 3 条有意设计（C4）+ 1 条推翻（C2）+ 1 条部分确认（C3）+ 2 条降级（C5/C6） | R9 明确不改项 + §0.2 更正表 |
| Q20 | 本设计自身最大的未闭合点是什么？ | R5.1 的基线 symlink 统计（E4）与 `0475ae456` 的收窄意图（无法从代码自证） | 分别列为 R5.1a 前置与待裁决 #6 |

### 8.3 grill_me 通用层（与本设计相关的答案）

| 追问 | 本设计的答案 |
|---|---|
| 空 / null / 超长输入 | guard：空命令 → `check_git_main_write` 早返回 None（`:1962`）；超长命令 → 哨兵片段限长（`_SENTINEL_FRAGMENT_MAX=80`）；R4 递归深度上限 3 防爆炸。队列：空 `lane_id`/`reason` → 拒绝（R3.1 守卫）。 |
| 时钟漂移 / 时区 | 闲置回收用宿主本地时区（RULE-AI-26）；naive 时间戳不参与回收、按 live 挡（docstring `:31-32`）。R2 的 idle 时长以账本 `last_activity` 为准，漂移只影响提示不影响判定。 |
| 网络不可用 | guard 的 push 快进校验"读不到远端按无法判定放行"（docstring `:17`）；R3 探针失败必须与基线变化区分（R3.3），读侧不得 fail-open 报 `stale:false`（R3.4）。 |
| 磁盘满 | 队列账本原子重写失败 → 抛错、不改状态（沿用 `_atomic_rewrite`）；guard 只读账本，读失败按 live 计（fail-closed）。R1 导出失败 → 停止，不得继续。 |
| 同一操作并发 100 次 | 队列沿用 `self._file_lock()` + `expected_version` CAS；R3.1 显式查 `_holder_row` 防并发；guard 只读、无共享可变状态（R4 递归**不得**引入全局缓存）。 |
| 身份 / 权限缺失 | guard：`audit_dir` 缺失 → 放行（外层闸兜底，`:1962`）；`session_id` 缺失 → 视为他人 lane。R8.2 的三态正是"无法证明身份"与"已证明不同"的分流。 |
| 配置 / 依赖版本不一致 | R5.2 node 钉住必须配升级流程（否则环境升级＝审查不可用）；R4 解释器按名字匹配，未知旗标一律按"载荷不可解析"哨兵。 |
| 最坏失败场景 | R4 收窄导致 main 写绕过（安全）→ 双向实测 + 结构性断言 + 独立开关；R2 误关 lane（数据）→ 前置条件；R3 新转移被当绕过（安全）→ 必须重跑机检 + Host 独立重推。 |

### 8.4 未继续 grill_me 第 2/3 层的理由

锚定问题已全部由**实测**闭合（§8.1）；通用层与本设计相关的部分已折入 §6 与 §8.3；第 2/3 层的递进追问依赖"实现后的产物"（真实回执、真实 diff），在设计阶段继续追问只会产出泛化问题。实现后应按 R10.2 用**真实入口回执**再 grill 一次。

---

## 9. 边界与未验证项

**E4（仅阻塞其直接依赖，不阻塞其他开发）**

1. R5.1 统计已在二次完善时完成：231bfb0ef 全树未发现 120000 条目；冻结最新 base 时复核，不再作为整个批次的未完成前置。
2. `src/llm_loop/introspection/session_wake.py` + `tests/unit/test_session_wake.py` + `scripts/verify_evo_20261126_gate.py` 的**当前存在性与引用**（上游分析记录，本次未复核；`git status` 未跟踪列表被截断）。
3. `r9_commit.sh --receipt-status` 的精确行号与 probe 模式可行性（子代理已确认机制，未给行号）。
4. `0475ae456` 收窄子代理 fallback 白名单的意图（无 body、无设计文档，无法从代码自证）。
5. 本地 main 相对 `origin/main` 的 29 个未推送提交的**整体可推性**（本次未评估；属独立决策）。
6. `runner.py` 除 followup 外是否还有绕过 `_run_reserved_child` 的入口（本次只核实了 run/start/followup 三条）。

**适用边界**

- 所有子代理结论基于 `git show main:<path>`（main = `81b972ddc`）；main 前进后需重核。
- 探针只覆盖 `_git_verbs` / `_parse_git_verbs` / `check_git_main_write`（`audit_dir` 不存在）；**最终拒绝还要看 live lane 条件**，因此"放行/拦截"结论是动词识别层面的。
- 计时为进程内测量（不含解释器启动/模块导入）。
- 原调查未运行测试/门禁、未修改产品代码或 Git 状态；曾新增本文件及 .scratch 探针。本次二次完善仅只读核验 main、源码与 symlink 统计，并修订本设计文档；未执行功能测试、R9、审批、合并、部署或 UI 实机验收。

---

## 10. 开发效率与产品闭环专项验收（联合规范）

### 10.1 二次分析：现有能力与真正缺口

以下为本次只读核验的源码事实，不代表运行态已生效，也不代表功能已测试。

| 事实 | 依据（main=231bfb0ef） | 实施裁决 |
|---|---|---|
| R3.3 的部分修复已合入本地 main | git diff 81b972ddc..231bfb0ef：merge_queue.py 17 行改动、对应测试及治理记录；commit 231bfb0ef | 先查可信 R9/审查回执及当前运行版本；只补未实现的刷新、读侧和闭环 |
| 当前 LaneBoard 明确为只读看板 | webui/src/components/sidebar/LaneBoard.tsx:1–7, 107–126, 206–215 | 现有刷新/重试/打开会话必须实测；不能声称已有 Lane 关闭/队列刷新按钮 |
| 任务中心已具备共享快照、阻塞列表、派工和协调入口 | webui/src/components/tasks/TasksCenter.tsx:1–17, 295–351, 394–425, 475–513 | 复用 subscribeCoordinationBoard 与既有会话导航，不再建轮询或主统筹 |
| 已有正式规划与协调 API | src/llm_loop/web/task_center_routes.py:44–55, 82–150, 204–236；GoalPlanner.tsx:79–110；CoordinationAction.tsx:59–60, 137–167 | 复用现有 planner/confirm、coordination/resolve 与 operation/case ID；补真实回执与异常恢复 |
| 审批 UI 已有详情、批准/拒绝及恢复入口 | webui/src/components/sidebar/EscalationCenter.tsx:117–151, 256–313, 395–441；src/llm_loop/web/routes.py:3197 | 优先验证现有按钮真实签发、消费、接续、拒绝与过期恢复，不另造审批引擎 |
| 目标进度已有依赖与跟进投影 | webui/src/components/tasks/GoalProgress.tsx:46–65 | 核验显示与权威 Goal/Task/Run 回执一致；无反馈不算完成 |
| 现有 WebUI 自动化基础 | webui/package.json：vitest run、typecheck、build；sa-tasks-center.test.tsx、LaneBoard.test.tsx、EscalationCenter.test.tsx、EscalationRecovery.test.tsx、coordinationBoard.test.ts | 优先扩展既有测试；浏览器实操补足组件测试的覆盖差距 |
| 当前 main 全树未发现 symlink mode 120000 | git ls-tree -r main；scripts/dev_commit_host_authority.py:45–55 的保护路径定义 | R5.1 统计已补，冻结时复核，不重复等待 |

### 10.2 最小实现：从开发到交付的非阻塞闭环

复用现有 Goal/Task、Lane、merge_queue、后台 job、Reviewer/Host 回执、human_turn_queue、任务中心共享快照和巡查机制。以下为业务状态与完成条件，不要求新增一套状态机、数据库、主统筹或调度器。

```text
目标/任务受理 → 隔离 Lane 开发 → 定向验证 → 冻结候选
  → 可信证据核验 → 必要独审/R9 → 合并预检 → 受管合并
  → 适用发布/部署 → UI/真实功能验收 → Goal 证据对账完成
                     ↑
      阻塞原因 → 有界等待/修复 → 权威事件或巡查 → 原任务接续
```

- 等待审批、CI、Reviewer、R9、其他 Lane 合并或连接器超时时，持久记录原 job/queue/request/operation ID，释放普通开发 Run 和非必要锁；其他无冲突任务继续。不得因等待而反复创建新任务。
- 每个可恢复阻塞必须有：原因、受影响资源、责任会话、权威状态查询入口、下一次检查时间、自动恢复条件、人工恢复入口（如适用）。只有确实需要人决策的事项才请求 Owner。
- 自动接续先核验身份、版本、权限及既有副作用，再执行一次下一阶段；重复事件、双击、网络断开、重启都必须幂等。不能确认结果时显示待核对，不能重新执行危险动作。
- 不新增全局主统筹；已知目标直接路由，未知才使用现有短 Router。任务中心展示已有事实，后台由现有队列/事件机制推进，不依赖用户一直打开页面。
- 合并槽仅保护最终 main 写入；不持槽等待模型、R9、人工审批、网络或 UI。部署窗口只等待受影响服务安全切换，不能让所有开发任务等待。
- 连接器等待超时不是业务失败：先查原任务终态；仍运行则由既有后台长任务/会话继续并巡查，已成功则复用真实回执，失败才按原因恢复。不得把连接器 600s 等待上限变成每次 R9 的业务截止时间。

### 10.3 证据复用与必要门禁（避免重复劳动）

| 情况 | 处理 | 不得做 |
|---|---|---|
| 同一候选、同一授权范围、可信证据仍有效 | 直接核验并复用；只执行尚未完成阶段 | 重跑已通过的 Reviewer、R9、构建或部署 |
| 同一候选的任务仍在运行 | 观察原 job，展示真实进度/心跳 | 再启动一个同候选任务 |
| 审查/测试任务超时、断连或服务重启 | 先核对原回执、身份及真实终态；按受管接续入口恢复 | 把超时当失败并从头重跑；以重启消除审查义务 |
| 仅新增小修复或不重叠基线前进 | 计算实际变更与依赖影响，按现行可信复用规则判断；补定向回归/必要增量审查；最终树仍须满足完整门禁 | 未获正式复用资格就用旧 PASS 冒充新树通过 |
| 证据过期、撤销、签名/身份不符或无法证明覆盖 | 仅重做失效且必要的验证，明确原因；安全相关 fail-closed | 通过手工改账本、改时间、换模型自评或本地验证绕过 |
| 本地合并完成但无需远端发布 | 记录本地 main、候选与运行态关系；按实际发布需求集中同步 | 每个小改强制 push 或将本地 PASS 当远端 CI |
| 已部署相同可信工件 | 核验实际运行 SHA/Generation/服务健康，补尚缺实机用例 | 重复构建、签名、公证或重启未变服务 |

证据身份至少覆盖 repo/worktree、base/head/tree、实际变更范围及相关依赖、规则/工具链版本、独立 Reviewer 身份、验证范围/结果、有效期/撤销状态、签发与消费回执。复用必须走既有权威入口，不能由 UI 或开发代理自认。若现行规则要求完整 R9 而无合法复用路径，则在最终冻结候选上执行一次必要完整 R9；不因效率目标擅自取消。

### 10.4 UI 按钮与交互闭环（所有受影响入口必验）

**统一契约**：可点击按钮必须有真实事件处理与正式业务入口；只读导航按钮必须到达精确对象。点击后立即显示处理中或明确禁用原因，长任务返回原 operation/job ID 并异步刷新；成功、失败、未知、等待审批、失效、冲突均可区分。不得用 toast、HTTP 200、组件状态或按钮存在证明业务成功。刷新/重进页面后应从权威后端恢复状态；重复点击不产生重复副作用。无权限时只显示可执行的申请/恢复路径，不能直接执行 Host 或受保护写入。

| 用例 ID / 入口 | 操作（现有优先） | 权威闭环与异常验证 |
|---|---|---|
| UI-01 任务中心 | 刷新、全部/待我处理/本会话、阻塞/待协助/合并/基线/待决策详情、加载更多 | 数量与列表一致；缺失/陈旧/401/网络失败不显示假空；详情可定位真实 Lane/Goal |
| UI-02 会话导航 | 打开来源/目标/执行会话、打开协同 Board | 精确 session/lane/goal 绑定；错身份/不存在会话明确禁用，不跳错会话 |
| UI-03 智能目标规划 | 生成计划、手动编排、编辑/增删任务、确认并自动派工 | 预览不派工；确认同 operation ID 只登记一次；真实 Run、依赖顺序、结果回执；Router 不可用可走既有手动入口 |
| UI-04 直接派工/协调 | 向当前会话布置目标、协调来源/目标、正常发送/插入（适用） | 真实目标会话收到消息→模型请求→模型反馈→最终回复→Run 终态；业务结果另核验，活跃 Run 不重复派发 |
| UI-05 协调闭环 | 刷新回执、继续跟进、确认实际结果并关闭 | 无真实最终回复/业务证据不得关闭；等待依赖解除后自动接续；刷新后状态一致 |
| UI-06 目标进度 | 状态筛选、展开详情、分页、刷新、打开执行会话 | 真实 Task 依赖、阻塞原因、下一次巡查、最终验收计数与 Goal 终态一致；不能以派工数代替完成数 |
| UI-07 Lane/合并恢复 | Board 刷新/重试；定位冲突 Lane；对过期基线执行正式刷新/重新预检 | 原 queue_id、Lane 版本、凭证与四项机检对账；其他持槽者不阻塞准备；未知探针不报基线已更新；CAS 冲突可恢复 |
| UI-08 旧 Lane 处置 | 查看阻塞详情、打开 owner 会话、发起保全/处置请求（若提供直接按钮） | 真实保全与通知回执、Owner 授权、CAS 后关闭；无权限/快照变化拒绝；不删除 worktree |
| UI-09 审批中心 | 查看完整详情、批准、拒绝、打开来源、失效后重新申请/继续 | 实际 Host 签发/拒绝、凭证消费、原任务恢复及 Run 终态；过期/撤销/错 workspace/重复点击不能执行；批准≠已消费 |
| UI-10 审查/R9 恢复 | 查看运行状态、证据、复用/失效原因、继续观察或正式恢复 | 超时/重启仍定位原任务；有效 PASS 复用；REVISE/FAIL 不降级；未发布证据不能冒充已发布 |
| UI-11 服务/版本 | 现有服务面板的刷新、受管发布/重启/回退入口（仅本批受影响项） | 实际运行 SHA、Generation、PID、健康、工件身份一致；失败/未知先对账，不重复重启 |
| UI-12 跨端与故障 | 桌面、手机视口、Mac/Deepin 适用入口；双击、断网、401、409、500、超时、刷新、重启 | 按钮可见可触达、不被遮挡、错误可读、恢复可操作；权限边界、幂等、真实后端状态不退化 |
| UI-13 运行配置/预算 | 查看及按现有授权调整轮次、输出预算、模型配置；保存/取消/恢复默认（仅适用实际控件） | 显示有效值、来源、模型/协议限制；旧默认迁移与显式限制区别；非法值拒绝；在途请求不被静默改变 |
| UI-14 长任务/会话恢复 | 查看实际轮次、最后进展、截断、等待、重连；继续/取消/重新申请等适用入口 | 同 Goal/Session 与原 operation/job 对账；安全接续的新 Run generation；取消/撤销不自动复活；未知副作用不盲目重试 |
| UI-15 模型及资源状态 | 查看请求/实际模型、重试/替补、资源压力、恢复条件；刷新、查看原证据 | 状态与权威事实一致；模型错误、资源故障、真实 HOLD 可区分；不新增高频轮询或独立仪表盘 |

**新增 UI 的边界**：LaneBoard 当前为只读。UI-07/08/10 不假设已有直接按钮：优先复用现有任务中心/审批卡/目标会话正式工具入口，用户能从阻塞详情定位并触发实际恢复即可。若必需操作没有可用入口，才补最小按钮和受鉴权的薄 API，调用同一权威服务及 CAS/Host 校验；不得在 Web 路由复制合并、签发或权限逻辑。若本批只涉及内部工具，记录其 UI 不适用理由，并测试受影响的状态/错误投影。不得为了 UI 验收重做整个任务中心。

**验收方法**：实施前从实际渲染页面及受影响组件枚举全部按钮、链接、菜单、确认框与状态依赖，按 UI-xx.01 等子用例逐个登记；表中每行是功能族而不是单个按钮，不能用一项 PASS 代替整族验收。先补既有 Vitest 组件测试（点击、请求、状态、错误、重复提交），再用隔离候选的真实 Web 进程及浏览器逐个实际点击。复用现有浏览器/Playwright 能力，不强制引入新框架。至少记录按钮可访问名称/testid、页面/视口、实际请求或正式工具回执、操作前后权威状态、截图/DOM 证据、候选 SHA。危险负例在隔离仓库/测试身份下执行，不在生产制造破坏。上线后只对安全且适用的关键路径进行实际运行态验收；无法访问的设备/权限必须标记未验，不得用模拟器冒充手机实机。

### 10.5 功能完整性与端到端验收矩阵

| 验收 ID | 关联需求 | 必须实际完成的业务闭环 |
|---|---|---|
| E2E-01 | R1/R2 | 保全→隔离恢复验证→旧 Lane 受管处置（如获授权）→另一 Lane 在旧阻塞仍存在时独立开发/提交/验证；共享 main 写保护负例 |
| E2E-02 | R3/R9 | 真实队列提交→预检→main 前进→刷新/受管对齐→有效凭证→重新预检→Host 复核→实际合并→Lane/Goal 对账；探针未知、重复提交、CAS、持槽并发负例 |
| E2E-03 | R4 | 附录 B 全矩阵经真实工具/服务入口执行，合法开发命令通过、应拦操作被拒、拒绝原因准确；无受保护写入副作用 |
| E2E-04 | R5 | 受保护 symlink/非可信 node 被拒；正常受管运行时及升级可用；真实未发布 R9 证据可发现但无越权资格，伪造/错配拒绝 |
| E2E-05 | R6/R10 | 同候选并发独审去重→连接器超时/服务重启→查原任务→可信 PASS 复用或正式补审→受管签发；REVISE/FAIL/过期/撤销/未知义务不能降级 |
| E2E-06 | R7 | 普通 child 真实模型替补→回执实际模型→followup 保留 child 原模型/角色→父 context 不污染→跨重启读取一致；显式模型/Reviewer 负例 |
| E2E-07 | R8/R9 | 合法签名事件提前唤醒；缺失/错配 predicate、撤销/过期/未签名事件拒绝；审批暂不可读→hold→恢复→原任务一次接续；同会话后续任务不饿死 |
| E2E-08 | R3/R6/R8/R10 | 从任务中心输入总体目标→计划确认→真实派工/模型反馈→审批或 CI 阻塞→依赖解除→自动接续→真实业务结果→目标完成；无须反复人工发送继续 |
| E2E-09 | R2/R6/R7/R10 | 1/4/8 个真实并行 Run 与独立 Lane/R9（适用）对照，确认等待隔离、无重复任务、无跨会话错投、无资源泄漏；不能只测父 Run 数 |
| E2E-10 | R10 | 冻结最终候选→必要独审/R9→受管合并→按实际范围一次部署→Mac/Deepin 适用版本/健康→桌面及手机 UI-01～15 适用项→证据对账（长期运行扩展 L01–L07 见 §11.6） |

测试分层：定向单元/组件测试快速反馈；集成测试验证真实状态机/权威账本；真实入口与浏览器 E2E 验证业务结果；最后一次完整 R9 验证组合候选。每层覆盖不同风险，不机械重复相同验证。真实模型场景至少覆盖一次成功、一次受控失败/恢复；其余可用确定性测试验证边界，但必须区分模拟与实测。

### 10.6 效率指标与验收目标（建议值，实施前记录基线）

用同一环境、候选类型、测试范围和并发负载做前后对照。分别记录 Mac/Deepin、冷/热启动及外部模型/网络等待；不能把不同测试规模或缓存状态当作性能提升。

| 指标 | 目标/判定 |
|---|---|
| 无关 Lane 因旧 Lane、其他审批、CI 或 R9 被阻塞 | E2E-01/09 中 0 次；真正路径冲突/合并槽竞争单独统计 |
| 重复 Reviewer/R9/构建/部署 | 同一有效冻结候选且证据适用时 0 次重复；无复用资格时记录原因 |
| 普通开发人工审批次数 | 已批准范围内不新增重复人工确认；真正高风险动作按现行规则 |
| UI 点击反馈 | 本地正常负载建议 P95 ≤ 500ms 显示处理中/结果；长任务异步，不要求模型或 R9 在 500ms 完成 |
| 已知会话派工/空闲队列启动 | 建议 P95 ≤ 1s 路由、≤ 5s 启动（外部模型、审批、资源故障分别计时） |
| 依赖解除后恢复 | 事件路径建议 P95 ≤ 5s 进入可执行状态；巡查兜底不超过配置的下一次巡查周期加调度预算 |
| 重复副作用/错投/错误完成 | 真实验收范围内 0；重启、双击、重放、网络未知结果必须覆盖 |
| 开发到可用关键路径 | 记录总耗时、有效工作、排队、外部等待、重复验证；目标在同口径基线下降，建议先以减少 30% 可消除等待为目标，实测后校准 |
| 资源与并发 | 1/4/8 并行记录 CPU、RSS、任务时延、失败率；不得因新巡查/解析/锁导致可重复的明显回归 |
| 长任务恢复及稳定性 | 按 L01–L07：有效进展、恢复耗时、重复副作用、无界资源增长；24h/72h 观察单列，不将观察时长算作普通开发排队 |

以上是建议验收目标，不是已测结果。若样本不足或环境不同，报告实际数据与限制，不宣称提升比例。P0/P1 真实缺陷必须修复；性能未达建议目标时先定位真实瓶颈，不能靠跳过验证、降低刷新真实性或扩大授权达标。

### 10.7 最终完成谓词（Definition of Done）

每个 R/L 项及每个受影响按钮均有独立用例 ID，复用现有任务中心/验收记录，必要时用一份 Markdown/JSON 清单，不新建账本系统。最小字段：需求 ID、候选 SHA/tree、责任 Lane、实现路径、测试 ID、真实入口、操作 ID、预期/实际结果、证据引用、UI/端侧、状态、未验原因与下一步。验收清单必须区分 PASS、FAIL、BLOCKED、NOT_RUN、NOT_APPLICABLE；N/A 需说明理由。

- 功能完整：正常、边界、失败、恢复、重复、权限负例均覆盖；所有适用 UI 按钮真实可操作；前端、后端、权威账本及实际副作用一致。
- 闭环完整：有开始、进度、阻塞、接续、终态、真实结果及可核验回执；后台自动接续不依赖用户持续打开页面或重复发送消息。
- 交付完整：当前最终树对应的独审/必要完整 R9、受管合并及适用 CI/部署回执齐备；运行身份匹配；不重复已通过验证。
- 验收完整：E2E-01～10、UI-01～15、L01～L07 全部适用项通过；同一真实用例可关联多个编号，证据身份/范围相同则不重复执行。P0/P1 无未解决问题；P2/P3 非本批事项须有明确裁决与后续记录，不能把缺失核心闭环降级为 P2。
- Goal 关闭：只有上述适用条件全部满足才可关闭。若本轮仅授权设计或本地交付，则只声明对应阶段完成，未授权部署/未实机验收明确保留，不假装产品已闭环。
- 生产稳定性：F 完成可登记「已部署、功能实机通过」；G 未完成时明确「稳定性观察中」，不得宣称生产级 Goal 已完成。观察本身不阻塞其他 Lane 或已验证的本地交付。

### 10.8 实施后的复核顺序

开发完成后由实施者逐项跑定向与真实入口验收，独立 Reviewer 对冻结候选核验需求覆盖、状态机安全、证据复用及未验项；随后执行必要完整 R9、受管交付与实机验收。发现真实缺陷直接在原问题族修复、补对应回归；只在候选变化确实影响证据有效性时补审/补验，不机械重启整套流程。最终输出一张需求—功能—UI—证据对账表，列明剩余卡点及处理责任，不以口头「已完成」代替证据。

---

## 11. 生产级长期运行与故障自恢复（联合设计 v1.2，规范性）

### 11.1 源码事实、能力边界与合并裁决

以长期运行 V1 的 facb01060 基线为起点，本次只读复核以下事实；尚未读取双端实际有效配置、执行测试或验证运行态。开工先对齐最新 main、在途 Lane、运行 SHA、Generation 和已通过证据，不把源码默认值当成当前生产配置。

| 机制 | 本次复核依据 | 联合实施要求 |
|---|---|---|
| 固定轮次 | src/llm_loop/config.py:413 默认 500；core/runtime_params.py:24,97,181 硬上限 500；core/loop/engine.py:2860,2901–2903 达限终止 | L01：移除普通任务历史默认固定硬停；保留显式用户/角色/任务预算；安全让出与接续，不换另一个任意硬停数 |
| 输出额度 | config.py:415 默认 16000；llm/client.py:2683,2873 部分协议回退 4096；llm/providers.py:125,179 配置字段 | L02：按真实模型能力、协议、上下文及显式预算解析 model/provider/global；未知能力保守且可见，不统一写死大数 |
| 输出截断 | llm/client.py:2443,2820；core/loop/engine_services/run_finalizer.py:259–300 partial 摘要及事实；core/recent_continuity.py | L02/L03：先结算并保存完整可用事实，再接续真实缺口；不执行截断工具参数，不把截断当完成 |
| 上下文与停滞 | core/longrun_continuity.py 的 manifest/read cache；core/loop/engine_services/convergence_boundary.py | L01/L03：复用既有上下文恢复和进展事实；读侧能力不等于自动恢复已接线；不新增模型自我审批 |
| 后台 Job | tools/builtin/job_registry.py:1–7,269–345,456–466：进程内 handle、EventStore durable facts；重启后无 handle 的 running 记录为 orphaned，auto_reclaim=false | L04：客户端超时与任务执行解耦；已有独立受管 Worker 可持有长任务，普通 JobRegistry 不能凭 PID/PGID 自动接管或重放孤儿任务 |
| 现有恢复与预算基础 | core/tool_execution_journal.py、resources/task_budget_store.py、web/human_turn_queue.py、tools/review_continuation.py、web/coordinator_ci.py、runtime/unified_release.py | L03–L05：核实正式接线与可恢复范围，复用现有服务/队列/签名/CAS；只补缺口，不另建主统筹、执行平台或事实账本 |

**关键纠偏**：持久化任务事实、后台进程持续运行、重启后安全恢复是三个不同能力。客户端断连时可以查询原 Job；只有真实受管 Worker 仍持有执行或有可信终态回执，才能继续观察或结算。普通 orphaned/UNKNOWN 不能凭 PID 存在、日志尾、超时或模型推断重启、杀死、接管或重放。需先经既有权威回执/受管执行入口对账；确实无法证明时保留 HOLD，按原权限恢复。若现有长 Job 入口不具备跨连接器生命周期持有能力，仅对该入口补最小接线并真实验证，不能把 JobRegistry 直接描述为已实现的持久 Worker。

### 11.2 L01/L02：历史限制迁移与长任务持续执行（P0）

- L01.1 普通前台任务默认不设固定总轮次硬停；轮次仍计数、展示和审计。检查 config、runtime_params、engine、动态调参、环境变量、TOML、UI/API/CLI、子代理继承及终态契约。旧 500 仅在可证明是历史默认时迁移；显式用户设置 500 或其他有限值继续有效。来源不明时列出配置与迁移建议，由 Owner 有界裁决，不能静默解除限制；不用超大整数伪装无限。
- L01.2 保留独审、canary、短 Router、学习、DAG 显式节点预算、真实费用/权限/并发及物理约束。普通单任务不增加额外 Goal、审批或协调步骤。正常等待不是无进展；真实新证据、文件/测试/回执变化、任务完成可证明进展。重复同一失败、无新证据或持续资源压力触发现有熔断/退避；先测基线再定阈值，不新增模型自我审批。
- L01.3 长任务可在安全轮边界让出：先持久化原 Session/Goal/Task、当前 generation、未完成事项、精确证据引用和已结算工具/子任务状态；释放前台 Run 与非必要锁；沿既有队列按新 Run generation 接续，保持原 Goal 和任务身份。必须先完成子任务结算或由已有机制正式移交，不能让普通 max_iterations 终态或父 Run 取消误杀仍有效的已移交子任务；用户主动取消/撤销仍按原传播规则执行。旧 generation 不得继续写入或重复结算。
- L02.1 单次模型输出预算与任务总预算分离。统一 model > provider > global 的显式配置解析，默认依据已核验模型输出能力、协议参数、实际输入占用、剩余物理窗口、reasoning 与可见输出、工具 JSON 和费用限制；不能超过任何适用上限。未知能力使用明确可观测的保守兼容策略及受限探测；记录预算来源，不让隐式 4096 或 16000 误成为普通任务硬边界。短 Router/学习/独审按自身契约设限，不传给普通开发。
- L02.2 对供应商已结算的 length/max_tokens 终态，保存原始可用文本、允许保存的推理部分、完整工具回执、partial SHA/artifact/finish reason；验证完整源可精确回读。自动接续仅针对未完成部分，必要时调整合法预算或分段。不得派发截断/未验证工具参数；已执行工具不重做。供应商结算或外部副作用未知时按 L03 HOLD。上下文压力触发已有投影/分段与精确回读，不把首屏预览、工具返回额度当任务额度。
- L02.3 配置变更仅在安全边界生效，已在途请求按原契约结算；回滚保留已完成事实和显式限制。配置 UI 显示有效值、来源、物理边界、迁移状态与错误；不暴露凭据。

### 11.3 L03/L04：统一恢复契约（P0，与 R3/R6/R7/R8 共用）

复用 SessionStore、EventStore、ToolExecutionJournal、TaskBudgetStore、Goal/Task/Lane、HumanTurnQueue、JobRegistry、现有独立 Worker、审批/CI/事件唤醒与 fallback。以下是恢复判定契约，不要求新建全局状态机或数据库。按既有签名、CAS、租约、授权撤销、单 writer、取消传播及副作用结算规则实现。

| 故障或等待 | 处理 | 必须停止或转等待的条件 |
|---|---|---|
| 429/529、网络断开、SSL EOF、模型不可用 | 真实错误分类，尊重 Retry-After、抖动退避，复用合规替补；R7 与 L03 使用同一角色/显式模型策略 | 请求/工具副作用未知先核对；持续故障有界等待，不紧密轮询、不静默扩大模型权限 |
| 输出截断、上下文压力 | L02 保存 partial/完整源/回执，在安全边界恢复未完成部分 | 不完整工具参数、结算未知、授权失效时不得执行 |
| 连接器 600s、SSE/浏览器断开 | 原 job/run ID 查询与重连；由已验证的受管后台入口持有长执行；不依赖客户端保持连接 | 客户端超时不等于任务失败；无 handle 且无可信终态的 orphaned 不自动接管/重放 |
| 进程崩溃、服务重启 | 对账 durable facts、真实 Worker/回执、授权、原 operation、generation 与副作用；已完成复用，确证未执行才允许安全接续 | 未知外部副作用、旧 generation writer、错 workspace、取消/撤销均不得重放 |
| 审批、CI、Host、合并槽、外部依赖 | 复用 R3/R6/R8 的真实终态事件 + 有界公平巡查；依赖满足后幂等 claim | 无有效凭证或身份不符则拒绝/等待；不持前台 Run 或全局槽等审批 |
| 磁盘不足、持久化失败、内存压力、资源竞争 | 停止新增有副作用工作，保留已确认事实，释放可释放资源；修复后按原权限接续 | 无法可靠写入证据不得宣称成功；不可修复配置/数据问题进入明确 HOLD |
| 无进展、循环、用户取消、显式预算耗尽 | 现有进展判据、熔断及退避；展示原因和恢复条件 | 用户取消/撤销不自动复活；真实预算耗尽须按原授权规则处理 |

**重启/断连的四类对账**：①真实执行仍在进行 → 观察原任务；②已完成且证据可信 → 结算一次并进入下一阶段；③明确未执行或副作用已安全结算且仍有合法未完成工作 → 受管接续；④结果未知、身份/权限不明 → HOLD 并核验。持久化事实与 UI 状态统一消费，不能将网络超时、进程退出、PID 存在或模型自报当作成功/失败证明。

**最小恢复字段**（复用现有记录）：原 session/goal/task/lane、origin operation/job、候选身份（适用）、原/当前 Run generation、授权与预算引用、最后真实进展、未完成项、已确认副作用/终态证据、恢复原因/次数/下一次检查、责任会话。先验证字段是否已有，缺什么补什么；不要求重复保存完整模型上下文或再建一份事实账本。接续请求必须幂等；无法安全恢复时允许人处理，不承诺所有故障无人恢复。

### 11.4 L05：任务中心、配置及会话 UI 联合闭环（P0）

在 §10.4 UI-01～15 的基础上，统一显示真实有效输出预算及来源、实际 usage（区分 reasoning/output，供应商未提供则 unknown）、轮次、最后有效进展、截断/替补、等待原因、恢复条件、原 job/证据 ref、恢复次数和终态。优先复用任务中心、会话、设置和共享快照，不新增仪表盘。

- 从真实 Goal 输入开始，计划确认、真实派工、模型反馈、长任务运行、审批/CI 等待、故障恢复、证据验证、自动完成及资源释放一次跑通；同一用例关联 E2E-08/L05，禁止两套重复测试。
- 每个受影响按钮按 §10.4 枚举实际控件，补组件回归与真实浏览器点击。长任务继续、取消、恢复、重新申请、配置保存/取消等只在真实功能和权限适用时提供；禁用原因、未知结果、错误及恢复入口明确。按钮操作必须回读原 operation/job 与权威状态；不以 UI 状态或 HTTP 200 代替真实执行。
- 用户主动取消、撤销、预算耗尽、不可恢复 HOLD 必须与自动等待明确区分。刷新/重进页面、浏览器断开不影响后台合法任务；普通单任务不为长期运行新增审批或强制主统筹。

### 11.5 L06/L07：资源稳定性、限制清单及生产观察（P1）

- Mac/Deepin 先盘点实际有效配置及来源、模型能力、截断/轮次终态样本、后台执行方式、真实 CPU/RSS/FD/磁盘/队列/锁/日志增长，避免暴露凭据。对轮次、输出、重试、超时、子代理、工具返回、上下文、日志、并发、审批、队列逐项分类：可删除的临时限制、可配置的资源边界、必须保留的安全/物理/用户限制；记录保留/替换/删除理由、迁移和回滚。
- 复用已有历史投影、完整源回读、增量索引、日志轮转与保留策略；按真实热点最小修复，不盲目加缓存或降低状态真实性。仅清理已核实终态，保留未结算证据；正常等待不占模型调用、前台 Run 或全局锁。
- 真实 1/4/8 并行及持续任务对照空闲/负载，记录峰值、趋势、释放后回落、失败率、恢复耗时与重复副作用。区分父 Run、真实 child/Job 并发及外部网络等待；不以降低并发、延长轮询或跳过验证掩盖问题。
- L07 建议同一可信发行工件累计 72h 观察，在 24h 形成中间检查点（本版合并建议，避免无意义重复观察；实际阈值在基线测量后冻结）。覆盖正常重启、模型切换、故障恢复、浏览器重连、任务结束资源释放。观察后台执行，不占开发 Run 或合并槽；无关 Lane 正常开发。若新部署改变相关行为，按影响范围重新核验受影响观察证据，不机械重置无关项目。发现 P0/P1 必须修复并补相应验收；生产级完成仍须真实观察证据，不能把计划时长或模拟结果当 PASS。

### 11.6 联合验收矩阵（保留原长期运行 V1 的 L01–L07）

| ID | 真实验收及必要负例 | 与既有验收共用 |
|---|---|---|
| L01 轮次迁移 | 确定性回归超过 500 轮且持续真实进展，普通任务不因历史默认硬停；显式有限轮次仍生效；重复失败熔断；安全让出、子任务结算/移交及新 generation 接续 | E2E-08/09、UI-13/14；不要求 500 次昂贵真实模型调用 |
| L02 输出预算 | 捕获真实请求 payload，验证 model/provider/global 来源及物理边界；长输出、reasoning 耗尽、截断工具 JSON、未知能力、短 Router 隔离、完整源回读、配置保存及非法值 | E2E-06、UI-13/14/15；真实模型正例 + 确定性边界测试 |
| L03 自动接续 | 注入 429/529/EOF/超时、截断、上下文压力，验证退避、替补、检查点及安全接续；真实终态仅结算一次；未知副作用、撤销、取消、显式预算耗尽不得重放 | E2E-05/06/07/08、UI-09/10/14/15 |
| L04 长 Job/重启 | 真实超过连接器 600s 的任务不中断，重连读原 job；在派发前、执行中、回执后分别故障注入，核对仍运行/已完成/安全接续/UNKNOWN；无重复提交、副作用、旧 writer 或遗留锁；孤儿 Job 不凭 PID 接管 | E2E-05/07/08、UI-10/12/14；客户端断连与 Worker 重启分别测试 |
| L05 任务中心 | 真实 Goal→派工→模型反馈→审批/CI 等待→恢复→证据→自动完成→释放；无进展及真实 HOLD 可见；逐一点击受影响按钮，普通单任务无额外治理步骤 | E2E-08、UI-01～15 适用项；一次真实业务用例多编号复用 |
| L06 双端资源 | Mac/Deepin 实机真实 1/4/8 并行及持续任务；空闲/负载 CPU/RSS/FD/磁盘/队列/锁，峰值与趋势；无持续无界增长、无空转重试、无无关任务串行化 | E2E-09/10、UI-12/15；复用同口径负载和资源采样 |
| L07 稳定性 | 24h 检查点、72h 真实观察；正常重启、模型切换、故障恢复、浏览器重连、终态资源释放；保存真实终态、恢复耗时、失败原因和版本身份 | F/G 交付与生产阶段；不可用设备/权限/未完成时长明确未验 |

故障注入先在隔离候选、测试身份和可控依赖下执行，生产仅执行安全且授权的观察/恢复验证。确定性回归、真实入口、实机与持续观察分别标记，不把模拟 PASS 冒充生产验收。每个用例按 §10.7 记录证据；同一可信候选、范围及环境的有效证据可同时覆盖 R/L/UI/E2E 编号，避免重复测试。任何变更影响证据时仅按正式规则补必要验证。

### 11.7 统一交付、完成条件与实施边界

按 §4 A–G 一次规划、按实际路径分工、集中冻结候选。先完成已在交付链上的有效工作（包括原长期运行 V1 提及的知识工具），不打断有效凭证或重复部署。每个问题族先核现状/复现真实缺陷、最小修复、定向回归及 UI 接线；最终组合候选必要独审/完整 R9、受管本地合并、按实际需求集中远端发布、一次必要统一部署。既有正式安全、质量及权限门禁不变。

最终标准：合法且有进展的任务可持续完成；可安全恢复的故障自动接续；不可安全恢复明确暂停；无丢失已确认事实、无重复副作用、无权限扩大、无无限资源增长；所有适用 UI 按钮和真实业务结果闭环。F 的功能验收与 G 的稳定性观察分开记录，只有 R/L/UI/E2E 适用项与生产观察均完成才关闭生产级 Goal。24h/72h、性能阈值和配置迁移均为设计目标，尚无实测通过声明。

本轮联合完善只修改本主设计文档；长期运行原稿仍保留在其独立 Lane。未修改产品代码、未改变配置、未启动测试/R9/独审、未合并或部署。后续按同一实施计划协调两份设计，不再另起一套开发和验收流程。

---

## 附录 A 证据索引

| 证据 | 内容 | 位置 |
|---|---|---|
| E1 | 探针矩阵 + 计时（main guard = `.releases/69d275a0` guard，sha256 `122912c645c1011f`） | `evidence://v1/0830164125605d39355592acff8327398d40248e0f6cd5626cdb60088ced6486`；脚本 `.scratch/probe_guard.py` |
| E1 | root worktree 状态（detached `0d52015d8`、暂存/未暂存清单、worktree 列表） | `evidence://v1/d33a353cd8225a247b78f964b2135ee9a175bdabe758790053648a6225cc1781` |
| E1 | guard 结构与 live-lane 逻辑、main blob 校验 | `evidence://v1/efaf60c196cb7f68e03925dd926f90b9937e18b1c69d2b810d00d622364f464b` |
| E1 | EVO 未暂存 diff（fast path 与 `sentinel_reason` 通道） | `evidence://v1/9f57eacc7b31390852127e0833c60bdd95f10cda86b775305eb8ba06c470ebbb` |
| E1 | 3 条阻断 lane 的账本行（`data/audit/lanes.jsonl`） | 本次 `execute_command` 回执（grep 实读） |
| E1 | `lane_reap(dry_run)`、`coordination_status`、`lane_queue_status`、`get_goal(GOAL-20261204-927d031f)` | 本次工具回执 |
| E2 | `main_guard.py` 全文（2242 行，与 main blob 同 sha256） | `.scratch/main_guard.py` |
| E2 | `merge_queue.py`（main，1863 行）状态机与基线复核 | `.scratch/main_merge_queue.py` |
| E3 | 子代理 A（host_verify_issuer / r9_commit.sh / review_host_admission / dev_commit_host_authority / escalation） | `evidence://v1/ffb6ca66eb406cbfff098da77b5dbd7bd426bc0772564cc4bd96b0e0f2cc4857` |
| E3 | 子代理 B（merge_queue / tools_merge_queue / dev_gate / human_turn_queue / 5a–5e） | `evidence://v1/cfe7696a0c07c9cf47ed8273bc0b71ed21034253546c4b97a26bff7eea2cf84e` |
| E3 | 子代理 C（runner / factory / scheduler / wake_authority） | `evidence://v1/5f06c1de49323d0ad16184a84a9f145db2a73bcebc77a985ae1b6b27f3447870` |
| 规则 | RULE-AI-35 全文（门槛/护栏类变更的验收硬性要求） | `search_records(kind=rule)` 回执 |
| 方法 | `method:guard-effectiveness-acceptance-live-replay-receipts-then-full-suite-91b68d5958fd`（candidate） | `search_records(kind=method)` 回执 |
| 经验 | `experience:EXPERIENCE-20260820-evidence-first-independent-review-methodology-for`（拷问评审先查证） | `search_records(kind=experience)` 回执 |

## 附录 B guard 目标矩阵

**表 1 应拦（写能力，必须阻断）**

| # | 形态 | main 现状 | 目标 | 需求 |
|---|---|---|---|---|
| 1 | `git commit -m x` / `git commit --amend --no-edit` | 拦 | 拦 | 保持 |
| 2 | `git push origin main` | 拦 | 拦 | 保持 |
| 3 | `git update-ref refs/heads/main <sha>` | 拦（update-ref 规则） | 拦 | 保持 |
| 4 | `g\it commit` / `g"it" commit` / `gi''t commit` | 拦 | 拦 | R4.4 钉住 |
| 5 | `` `printf g`it commit `` | 拦（哨兵） | 拦 | R4.4 钉住 |
| 6 | `echo $(git commit -m x)` / `x=$(git commit -m x)` | 拦（**偶然**） | 拦（显式规则） | R4.3c + R4.4 |
| 7 | `` echo `git commit -m x` `` | 拦（哨兵） | 拦 | 保持 |
| 8 | `eval 'git commit -m x'` / `eval "…"` | 拦（`opaque_word_after_wrapper`） | 拦 | 保持 |
| 9 | `command`/`env`/`timeout`/`nohup`/`xargs`/`find -exec`/函数体/子壳 + `git commit` | 拦 | 拦 | 保持 |
| 10 | `git -C <p> commit` / `git --git-dir=… commit` / `GIT_DIR=… git commit` | 拦（目标不明→保守 main） | 拦 | 保持 |
| 11 | `/usr/bin/git commit` / `./git commit` / `../bin/git commit` | **放行（洞）** | 拦 | R4.2a |
| 12 | `$GIT commit` / `${GIT} commit` | **放行（洞）** | 拦 | R4.2b |
| 13 | `$(printf g)it commit` | **放行（洞）** | 拦 | R4.2b/c |
| 14 | `sh -c` / `bash -c` / `bash -lc` / `zsh -c` / `dash -c` / `sh -c "cd /tmp && git commit -m x"` | **放行（洞）** | 拦 | R4.2d |
| 15 | `python3 -c "…os.system('git commit -m x')"` / `perl -e "system('git commit …')"` | **放行（洞）** | 拦 | R4.2e |

**表 2 应放（只读 / 无 git，必须不拦）**

| 形态 | main 现状 | 目标 | 需求 |
|---|---|---|---|
| `find data -name "*.jsonl" -print0 | xargs -0 wc -c | sort -rn | head -5; echo "done $(date +%H:%M)"` | **误拦**（`command_substitution`） | 放 | R4.3 |
| `echo "lines=$(wc -l < file)"` | **误拦** | 放 | R4.3 |
| `echo $(date)` / `echo done $(date)` | 放 | 放 | 保持 |
| `F=$( [ -f /tmp/x ] && echo y ); echo "$F"` | 放 | 放 | 保持 |
| `echo $(git rev-parse HEAD) && ls` | 放 | 放（递归后仍放） | R4.3c |
| `echo $(printf git)` | 放 | 放（递归后仍放） | R4.3c |
| `git status --short` / `git log --oneline -1` | 放 | 放 | 保持 |
| `ls -la` / `find … | wc -l` / 无 git 无展开管道 | 放 | 放 | 保持 |

**表 3 声明边界（行为不变 + 测试钉住 + docstring 写明）**

| 形态 | 现状 | 处置 |
|---|---|---|
| `bash scripts/x.sh` / `sh < script` / `make` / `npm run` | 放 | 边界（脚本内容不在命令文本里；补偿控制＝外层执行闸） |
| `python3 -c "…os.system('g'+'it commit')"` | 放 | 边界（载荷内拼接构造；需蓄意） |
| `gh pr merge 12 --squash` / GitHub API / `git send-email` | 放 | 边界（非 git 动词的远端写；由 `review_admission`/Host 闸覆盖） |
| 跨命令状态（先前命令定义 `alias`/函数后再调用） | 放 | 边界 |
| `CDPATH` 语义 | — | 边界（docstring `:68-69` 已声明） |
| `gcommit -m x`（别名形态，非 git 可执行） | 放 | 边界（非 git 命令） |

## 附录 C main 实测基线（探针，guard = main blob）

`det` = 是否检出写动词或哨兵（`det=True` 即会被 `check_git_main_write` 当作 main 写判定）；`evo_fp`/`strip_fp`/`sound_fp` = 三种 fast-path 判据是否命中（命中即跳过解析）。

| 用例 | det | sentinel | evo_fp | strip_fp | sound_fp |
|---|---|---|---|---|---|
| plain_commit | T | – | F | F | F |
| fullpath_commit | **F** | – | F | F | F |
| dotpath_git | **F** | – | F | F | F |
| backslash_split | T | – | **T** | F | **T** |
| dquote_split | T | – | **T** | F | **T** |
| squote_split | T | – | **T** | F | **T** |
| cmdsubst_word `$(printf g)it` | **F** | – | T | T | F |
| backtick_word `` `printf g`it `` | T | command_substitution | **T** | F | F |
| var_word `$GIT` | **F** | – | T | T | F |
| var_brace_word `${GIT}` | **F** | – | T | T | F |
| cmdsubst_write `echo $(git commit -m x)` | T | – | F | F | F |
| cmdsubst_write_assign `x=$(git commit -m x)` | T | – | F | F | F |
| backtick_write `` echo `git commit -m x` `` | T | command_substitution | F | F | F |
| sh_c_git / bash_c_git / bash_lc_git / zsh_c_git / dash_c_git / sh_c_cd_git | **F** | – | F | F | F |
| python_c_git | **F** | – | F | F | F |
| eval_sq_git / eval_dq_git | T | opaque_word_after_wrapper | F | F | F |
| command_git / git_C_commit / find_exec_git / func_body_git / subshell_git / git_with_cmdsubst | T | – | F | F | F |
| env_git / timeout_git / nohup_git / xargs_git / git_dir_commit / git_env_dir | T | –（target=`""` 保守 main） | F | F | F |
| update_ref_main / git_amend / git_push_main | T | – | F | F | F |
| incident_pipeline | **T（误拦）** | command_substitution | T | T | F |
| subst_wc_redirect | **T（误拦）** | command_substitution | T | T | F |
| gitfree_pipeline / gitfree_cmdsubst / gitfree_midword_hash / subst_test_assign / subst_git_revparse / subst_printf_git / allow_subst_date / alias_like / gh_pr_merge | F | – | T | T | F（`gh_pr_merge`/`alias_like` 为 T） |

**计时**（200 次循环，`workdir=/tmp`）：`_git_verbs` gitfree **0.040 ms** / gitcmd 0.025 ms / incident 0.025 ms；`check_git_main_write` gitfree **0.042 ms** vs gitcmd **7.411 ms**（`audit_dir` 不存在）。

## 附录 D 信任根清单（占位，实施时补全）

| 信任根 | 当前判据 | 目标判据 | 需求 |
|---|---|---|---|
| R9 webui preflight 脚本 | `resolve(strict=True)` + sha256（`_R9_WEBUI_PREFLIGHT_SHA256`） | 保持 | — |
| R9 webui preflight **解释器（node）** | 仅 is_file() + X_OK | 受管可信身份、摘要/版本、全部可替换祖先目录；PATH 同等判据 | R5.2 |
| 受保护路径条目 mode | `100644/100755/120000` | 拒绝新增 `120000`（或按 E4 统计二选一） | R5.1 |
| R9 回执归档与 `candidate_sha` 语义 | 要求 `candidate_sha == candidate`（未发布候选不可发现） | 支持未发布候选的 probe 模式并标注 | R5.3 |
| 独审记录（_reviews） | 存在性阻塞、无淘汰、进程内存 | 最小持久审查义务/身份/终态/回执；有效 PASS 复用，TTL/重启不消除义务 | R6 |
| 合并基线（队列侧 + Host 侧） | 队列 `request_merge` 四条件 + Host `premerge_host_snapshot_issuer.py:175-186` 独立重推 + Ed25519 签名快照 | 保持（队列侧只改归因与恢复路径） | R3.3/R3.6 |
