# LFL 任务规划、进展反馈与交付总结

**源码核验与最小实施方案 · 2026-12-21 · 设计评审稿**

优先修复两件事。第一，只有刚刚通过验收的那一版任务图可以完成。第二，写入完成状态失败时，要能说明目标现在由谁接手，或为什么暂停。之后再补接续上下文与用户可见的总结。保留现有 Goal、Task、队列、授权和证据体系。

## 1. 核验范围

| 对象 | 本次核验 |
|---|---|
| 本地 main | `4709c15c2f8b1c507717ca1cb1e7cb83ec87d360`，12 月 21 日 22:41:57（北京时间） |
| 远端 main | `git ls-remote origin refs/heads/main` 返回 `54a9f2838735f1c24d5622a84abf1fa628ddc2b8`。本地包含此提交，另有 12 个提交，涉及运行准入与队列恢复等 |
| 读取方式 | 以固定提交和独立 main 工作树交叉检查，跳过默认工作目录的 detached HEAD `2e069558d` 及未提交内容。未合入的成本仪表与 reasoning-only 分支不计入主线 |
| 验证层次 | 项目 Python 3.13.13，20 个测试文件共 269 项通过。Vitest 4 个文件共 35 项通过。另有临时目录故障注入与输入可见性实验，不计入 304 项 |
| 边界 | 用替身模型、真实 GoalStore、TaskStore、EventStore、授权账本和队列做隔离实验。没有调用生产模型、改生产会话、触发部署或运行全量 R9。未核定 Mac 与 Deepin 实际加载版本及现场配置 |

本文路径中，后端以 `src/llm_loop/` 为根，前端以 `webui/src/` 为根。编号是固定提交的行号。后续提交以函数名定位。下文区分代码能力、可复现实验和待验证假设。

## 2. 逐项核验与取舍

| 上一轮设想 | 主线已有实现 | 裁决 |
|---|---|---|
| 核心行为与专门提示词 | `core/prompt.py` 1–38 已规定事实、计划和交付边界，保持前缀稳定。`core/prompt_build/stages/base_assembly.py` 149 起跟踪前缀变化。派工和自主接续各有短指令 | 保留通用契约。撤回四份常驻提示词建议，只在特定路径经验证有缺口时调整现有短指令 |
| 动态规划 | `introspection/tools_task.py` 221、293、379、432 已有创建、更新、查看可执行任务及读取单项详情。`task_store.py` 622、746 支持依赖与收口判断 | 不加 update_plan 和第二套可写进度表。单会话沿用任务图，简单问答不创建 Goal |
| 多会话规划 | `web/short_router.py` 152、`web/task_center_routes.py` 114、170 支持预览与确认，`web/plan_dispatch.py` 217、337 支持分批派工、依赖推进、补证和汇总。已有 GoalPlanner、GoalProgress | 预览依赖 Router，确认后调度独立。对明确确认的验收图保留约束，常规步骤更新在子任务内完成。跨会话范围变化不能静默改写 |
| 消息与任务终态 | `core/loop/engine.py` 4469–4582 处理无工具答复、晚到插话和子任务，4691 调自主收尾。`run_finalizer.py` 426–447 区分程序反馈、模型回答和截断状态 | Run 与 Goal 已分离。普通答复可结束，只有有效自主授权等既有路径可接续。不要用“下一步”“阶段完成”等词触发新 Run |
| Goal 完成 | `introspection/goal_gates.py` 14–143 查验计划、任务、证据和固定需求范围。`tools_goal.py` 617–750 另处理 spec 归档。`plan_goal_gate.py` 46–145 与 `goal.py` 195–243 汇总已确认的子目标 | 证据要求随任务声明和范围变化。普通 Task 默认 evidence_required=false，不能把普通 done 解释为每个交付条件都有独立证据。补普通 Goal 的写入一致性 |
| 中间进度 | `components/conversation/MessageItem.tsx` 324 起已有执行、重试、重连和工具状态。`introspection/task_center_projection.py` 31–49 及 `components/tasks/GoalProgress.tsx` 121–123 已展示最近里程碑与下一步 | 将真实里程碑用于可读进展。任务中心、会话底部和回答旁的状态应一致。保留已有工具细节折叠，不从原始推理生成用户报告 |
| 接续上下文 | `introspection/goal.py` 301–379 存 what、evidence、path、next。`tools/builtin/task_state.py` 16 起支持模型自写状态、历史版本、来源索引和分页回读。`core/longrun_continuity.py` 91–124 保存压力场景的读取锚点及任务概况 | 复用这些来源。优先补已有字段的读侧缺口，避免再写一份摘要。历史压缩、任务接续、用户汇报各用各的来源 |
| 上下文压缩与摘要 | `core/loop/build.py` 589–607 恢复模型工作状态和压力交接。`core/loop/engine_services/archive.py` 43–44、164 与 `memory/summarize.py` 218 做存档摘要，支持回填 | 存档摘要供检索，不能用来判定当前完成或授权。保留原文引用和范围校验 |
| 自动恢复 | `core/loop/engine_services/run_yield_handoff.py` 997、1322、1770 记录、领取、提交接续。`web/yield_continuation.py` 554、761、825、1258 管理准入与对账。`web/autonomy_runtime.py` 37–98 区分审批、CI、作业、依赖和授权状态 | 复用原有事件唤醒、退避与幂等领取。跨 Run 的进展判断需纠偏。保留取消、撤销、过期、预算和未结算副作用边界 |
| 最终总结 | `engine.py` 4544–4578 已有声明与工具结果不一致提醒。`web/routes.py` 1880、2290 发出 done。`core/chat.ts` 1414 起添加截断与验证提示。会话另有 AutonomyStatus、ChatQueue | 已有提醒，不保证每句结论正确。补任务终态与接续状态的同屏展示，保留原回答。无需独立总结模型或每次再调用一次模型 |

## 3. 反例检验

### 3.1 验收通过后，任务又变化怎么办

在 `tests/unit/test_autonomy_mandate.py` 的引擎夹具中，用临时 EventStore 替换简化事件替身，预置一个已完成任务。普通更新走真实 owner 上下文调用 `run_update_goal`。自动路径由无工具答复触发。只在特定语句之间插入动作，不替换验收返回值。

| 注入时序 | 观察结果 | 判定 |
|---|---|---|
| 正常对照 | Goal complete，open=0，自动路径有一条完成事件 | 保留 |
| 完成门已通过、写入前由原 owner 调用 task_create | 创建成功。普通和自动两条路径均得到 **complete 且 open=1** | 已复现一致性缺陷。单会话正常调度可能缩小窗口，此实验未测生产发生频率 |
| 在最后一条有效 done 后追加截断的 JSON 行 | 两条路径均告警并跳过坏行，随后完成 | 已复现。不能从损坏行推断新任务一定存在，也不能据旧快照确认全图完整 |
| 自动写入前追加一次合法 checkpoint | 版本 1→2，写入冲突。Run completed、Goal active、授权 active，完成事件和新交接均为 0。崩溃恢复识别返回空 | 已复现此路径丢失后续动作，不能据此断言其他外部事件永远无法唤醒 |
| 写入前撤销后续接续 | 本次 Goal 可完成，授权保持 revoked，未追加交接 | 现行界面明确只控制后续接续。保留当前执行与未来领取的区别，不能从该结果推断越权执行 |

直接原因有三处。TaskStore 的 `_replay`（472–495）为了展示容错会跳过坏行。普通完成检查与最终写入分开，Goal 版本未覆盖独立 Task 文件变化。自动路径 `engine.py` 1297–1299 调用 `_autonomy_close_goal` 后直接返回，即使函数因版本冲突返回 False。`web/autonomy_recovery.py` 41–98 只接管缺少 run.end 的异常退出。

### 3.2 做了更多调用，就一定有进展吗

| 临时实验 | 跨 Run 观察 | 解释 |
|---|---|---|
| 连续四次直接调用引擎，任务不变 | 无进展计数 0、1、2、2，第三次后 stalled，共两条交接 | 当前基准行为。实验主动调用引擎，未通过 Web 自动消费四次授权 |
| 每次增加一个不同执行 ID、相同结果字段的合成已结算事件 | 计数一直为 0，共四条交接 | `core/autonomy_mandate.py` 146–184 使用累计结算数。该实验验证计数输入，不证明每个生产工具的实际指纹相同 |
| 每次只追加相同内容的检查点 | 同样一直为 0，共四条交接 | Goal 版本和检查点条数也参与摘要。机械活动可能被当作有效进展 |

`core/autonomy_ledger.py` 417–443 只比较相邻摘要。轮内已有更精确的机制，见 `core/loop/engine_services/tool_cycle.py` 70–103、1444–1470 与 `round_progress_guard.py` 228、538。等待型工具已有权威状态键。不能直接用 `result_state_sha256` 代替内容指纹，`core/tool_execution_journal.py` 738–781 的快照还包含执行 ID、代次和轮次。

### 3.3 写下了下一步，接手模型就一定能看到吗

在空历史中预置带唯一标记的目标、检查点、任务和验收条件，捕获首轮传给替身 LLM 客户端的 messages。每种模式独立建会话并调用一次。该实验覆盖消息组装，不覆盖真实供应商最终网络请求、完整自动接续或历史已含相同信息的场景。

| 输入路径 | 目标 | 最近 what | next | 证据标记 | 任务标题 | 验收条件 |
|---|---|---|---|---|---|---|
| off | 无 | 无 | 无 | 无 | 无 | 无 |
| shadow，未命中名单 | 无 | 无 | 无 | 无 | 无 | 无 |
| enforce，有 next | 有 | 无 | 有 | 无 | 无 | 无 |
| 同一 owner 调用 get_goal | 有 | 有，截短 | 无 | 无 | 仅统计 | 无 |
| 同一 owner 调用 task_frontier | 无 | 无 | 无 | 无 | 有 | 无 |

`config.py` 607、1403–1410 的默认值是 shadow。`core/loop/build.py` 689–780 区分仅观测与真正注入，`cognitive/compiler.py` 154–165 选取 next，缺失时回退 what。`introspection/tools_goal.py` 562–589 只回最近三条 what，每条最多 80 字符。单项验收全文已有 `tools_task.py` 432、488 的 task_get。由此优先改善检索，不能依据上述实验直接把全局模式改成 enforce。

### 3.4 三次跟进都送达，用户还能期待什么

通过 `test_plan_dispatch.py` 的真实 HumanTurnQueue 夹具确认一个子任务，原派工和三次跟进都标记 completed，不提交验收证据。按退避时间推进，再压缩队列并重建。第一次和第二次有 next_due，第三次保持 `followup_sent`、attempt=3、next_due 为空，后续巡查返回 `delivered_unverified`，父目标没有完成。

现有上限是**补证询问次数**，并非自主 Run 上限。`introspection/plan_goal_gate.py` 14–32 定义次数及退避，`web/plan_dispatch.py` 161–206 决定是否再询问，`task_center_projection.py` 92–126 仍显示已发送。界面固定提示后台持续跟进，容易让用户以为还有下一轮消息。保留证据巡查和上限，明确“询问已用尽，仍等待验收证据”。只有新的有效证据到达后才能推进。

### 3.5 有未结算事件，是否一律禁止整个会话完成

合成一个只有 started 的历史工具事件，或一个已 finished 但无 receipt_committed 的事件，扫描分别报告未结算和待补回执，当前普通任务仍可自动完成。该实验未证明事件属于当前目标、当前代次或必需验收步骤。不能据此增加全会话硬门。

先补对照实验。对当前目标可信绑定的必要操作，沿用原 journal 的恢复入口，核实后才允许声明该项完成。其他 Goal 的旧事件不得阻塞。无法绑定时展示“对应操作尚未核实”，不重新执行有副作用的动作。只有确认能在真实关联路径上误判时，才进入修复范围。

## 4. 最小实施方案

### 第一批　确保完成状态可信，并使冲突可恢复

**REQ-CLOSE-01 · 两条完成路径共用同一份已验证任务快照**

- 在 TaskStore 既有重放逻辑中提供严格读取选项，沿用 `plan_goal_gate.task_evidence_ready` 对记录形态、所属目标和读前读后文件变化的校验。普通浏览仍可降级，明确标注不完整。保留空任务图使用可信 evidence_refs 的合法出口。
- 在 `complete_gate` 的调用边界捕获一致快照，绑定 Goal ID、代次、版本及 Task 账本存在性与版本标记。检查覆盖同一版任务图，变化即作废。复用 `GoalStore.finalize_dispatch_plan` 的提交前复核方式，保留已确认计划的专门聚合规则。
- 两个普通完成入口共用短写入路径。在已有同一 Goal 的 Task 写锁下，对照已验标记并保持至 Goal 版本条件写完成。任务创建和更新也在实际写锁内复查仍为 active，堵住先读到 active、等到完成后才写的反向时序。不能只在落笔前再读一次。
- 沿用跨目标协调锁在前、单任务图锁在后的顺序。引入 Goal 锁时先核对既有锁顺序，禁止递归获取同一文件锁。锁内只做版本核对与必要写入，外部证据探测、模型调用、授权对账均放锁外。锁不可用时不给成功回执。显式调用者的预期版本不得被静默刷新。
- 无需新增状态库、总调度器或改变已完成、归档与取消的含义。若发现历史异常只读列出，不批量重开或改写。

**REQ-CLOSE-02 · 自动完成失败后必须对账**

- 在 `_autonomy_run_end` 使用实际写入结果。复读已绑定的 Goal 和授权，区分同代次已完成、仍活动且发生冲突、目标已变化、账本不可读。若写入已成功但后续记账失败，复用 `AutonomyMandateStore.reconcile`，禁止再派一次任务。
- 同一目标且仍获授权时，版本冲突只做一次无副作用的最新事实复核。仍满足条件才重新条件写入。有新待办则落回原 `goal_unfinished` 交接分支。持续冲突沿用现有队列退避与复核机制，不在当前函数内循环。
- 目标切换、撤销、取消、授权失效不新增领取。事实不可信时，在已能可靠写入的现有事件或界面暴露具体原因。无法写出交接凭据时明确“未登记接续”，不得伪造可恢复状态。已有专用唤醒时不争抢。
- 关键验收要求为同一时序中只出现一次有效完成或一份可消费交接。确有阻塞时两者均可为零，但必须给出可核实原因。

### 第二批　利用现有事实改善恢复与总结

**REQ-READ-01 · 先补读取，再考虑增加提示**

在原 get_goal 最新检查点补 next。仅在原有读取授权允许时展示可回读的证据引用，路径与自由文本按已有可见范围处理。检查点标明历史来源，不能变成新用户授权。任务细节用 task_frontier 与 task_get，压缩后原文用 task_state 的引用和分页。已具备足够事实时不重复查。先对真实续跑输入做前后对照，仍有遗漏才在 `AUTONOMY_CONTINUATION_MESSAGE` 增加一句按需读取提醒。

**REQ-VIEW-01 · 让用户看清 Run、Goal、接续三者的关系**

复用任务中心 last_checkpoint、授权投影、ChatQueue 和现有 done 回执。只有同会话、同目标、同代次、对应本次运行的信息才合并展示。历史答复保持原样，最新状态单独显示。优先用现有投影，缺可靠关联才补最小只读标识。不要把“授权有效”展示为“已排队”，也不要只凭 next_due 为空判定次数耗尽。

| 可验证事实 | 推荐展示 |
|---|---|
| Run 结束，有新待办，交接已写但未入队 | 本轮结束，目标未完成。已记录接续，等待队列确认。 |
| 专用 CI 等待已登记 | 已提交检查，正在等待 CI 回执。 |
| 最后一次补证询问已送达，验收仍缺失 | 已用完 3 次补证询问。系统仍会检查新证据，不再自动催问。 |
| 完成写入冲突，交接未证实 | 目标仍在进行，完成状态写入冲突。尚未确认下一次接续。 |
| 只有本地测试通过 | 本地测试通过。合并、部署及实机验收尚未核实。 |

模型写总结时，先说明用户目标达成到哪一步，再给支持结论的证据与剩余问题。阶段性变化可从已有检查点展示。简单问答直接回答，长任务在里程碑或真实阻塞变化时更新。保留原始日志供追查，避免逐工具播报、定时空话和无条件要求用户发送“继续”。

**REQ-PROGRESS-01 · 对齐轮内与跨 Run 的进展判断**

优先在现有进展证据里使用任务状态、验收证据变化、外部作业状态迁移及同一调用的有效结果变化。保留计数用于审计，单独增加次数、时间戳、同内容检查点或重复失败不应清零停滞计数。先查可持久化的稳定指纹，缺失时仅在原交接记录补必要字段。等待沿用 wait_reason 和外部作业判据，不把等待计作失败。证据不足按未知处理。先用记录回放比较新旧判定，不直接改阈值、不增加新的硬停、不重置额度。

## 5. 交付顺序与验收

下表供实施时绑定已有或新建的真实 Task。没有在本次核验中创建 Goal、Task 或签发批准。进入正式实施时按仓库现行需求矩阵填入真实 ID，继续使用 TaskStore 管理进度。

| 顺序与归属 | 增量反例 | 最终通过条件 |
|---|---|---|
| 1 · REQ-CLOSE-01 · Goal / Task 写入 | 两入口分别注入坏行、晚到任务、任务先预检后等待锁。增加独立进程竞争和锁失败 | 无 complete 与 open 并存。证据失效不放行。合法空图、已验证派工、非强制证据任务按原约定完成。无互锁 |
| 2 · REQ-CLOSE-02 · 引擎收尾 | 版本冲突、落盘后对账失败、重复事件、切换目标、撤销、取消、进程重启 | 正常完成一次。已登记接续只领取一次。未登记可定位具体原因。已执行操作零重放 |
| 3 · REQ-READ-01 · Goal 读取 | 冷启动、长检查点、旧目标、跨会话访问、压缩后回读、shadow 与 enforce 对照 | 合法接手者可取 next 及原有授权内的证据。首轮能定位剩余任务，无跨会话泄露，无全局提示膨胀 |
| 4 · REQ-VIEW-01 · 任务中心与会话 | 已交接未排队、过期投影、第三次送达、未知回执、截断后已自动排队 | 真实 Web 操作、刷新和重新打开后状态一致。无误报完成、无虚假催问承诺、不引导重复提交 |
| 5 · REQ-PROGRESS-01 · 自主进展 | 同参同结果、同参新结果、重复失败、等待倒计时、真实作业终态、相同检查点、旧记录升级 | 重复活动不伪装进展，真实推进不被误停，合法等待不误耗预算。对照结果符合预期后再切换行为 |

**端到端验收用例**　同一已授权 Web 会话创建带依赖和真实验收条件的两项工作。第一项完成后让模型只回复阶段结果，确认 Goal 保持活动。安排一次可观察的外部等待和一次进程重启，核对原操作 ID、交接 ID、领取次数与工具副作用。等待解除后完成第二项，在最终写入前分别插入检查点、追加任务。验证冲突能恢复、新任务没有遗漏，最后只有一次完成。另做一次撤销对照，验证后续领取为零。用普通问答验证无 Goal、无额外模型请求、无强制规划。

**成本和退路**　以同一输入比较模型调用数、重复工具数、首轮输入长度和任务中心查询量。不得新增固定总结调用、常驻轮询、全量会话扫描或平行账本。用户展示与进展判断可以独立回退。发生终态一致性异常时暂停有问题的自动写入，保留原始账本并对账，不回退到已证实的错误完成路径。按现有风险分级、独审和测试规则处理真实候选，尽量集中验证，避免逐小项反复全量执行。

## 附录　验证索引

- 后端第一组 169 项。位于 `tests/unit/`，文件名采用 `test_<名称>.py`。覆盖 autonomy_mandate、plan_dispatch、goal_requirement_scope_gate、goal_finality_evidence_gate、goal_spec_archive_gate、longrun_auto_continuation_progress、longrun_unified_continuation_contract、longrun_output_budget_exhausted_continuation、goal_archive。
- 后端第二组 100 项。覆盖 task_center_projection、task_center_routes、task_center_operation_receipts、task_state_recovery、cognitive_compiler、cognitive_state、longrun_yield_continuation_gates、longrun_yield_continuation_joint_web、longrun_stream_error_continuation、continuation_handoff_contract、convergence_receipt。两次启动时仓库副作用扫描均报告 64 处非阻断待复核提示，未逐条排除，不能据此宣告全仓通过。
- 前端 35 项。位于 `webui/src/`，覆盖 v12-d2-27-goal-detail-locate、v12-d2-02-continuation-projection、v12-d2-04-goal-jump、autonomy-status。首次运行工作线程上下限冲突，未收集任何测试。指定最小 1、最大 2 后四个文件全部通过。
- 故障注入均为临时实验，非已合入的回归。复现点为普通 `complete_gate` 成功之后、自动 `_autonomy_close_goal` 入口、临时任务文件有效尾行之后。模拟同一 owner 在此时调用 task_create 或 checkpoint，分别核对 Goal 状态、TaskStore.compute_frontier、授权状态、run.yield_handoff 与 autonomy.goal_completed 事件数。没有向生产账本写入测试数据。
- 现场仍需核验实际运行版本、配置和模型请求，以及真实 Web 队列与重启恢复。本次结果证明指定源码快照上的行为，不代表历史停机案例均已查明根因。

## 6. 实施结果与验收回写（2026-12-22）

### 6.1 交付范围与提交

两项 P0 与三项 P1 均按第 5 节顺序实施并并入 main（lane `lane-a7980893`，最终 main `2adea3db1`）：

- REQ-CLOSE-01：`e8891c709`（TaskStore 严格读取 `snapshot(strict=True)` / 完成短写入路径 `commit_goal_completion` / Goal-Task 锁定与图变化即作废 / 任务写锁内复查 Goal active / 锁失败 fail-closed / 显式 expected_version 不被静默刷新）。
- REQ-CLOSE-02：同提交（自动收口共享同一短写入路径；版本/任务变化后最多一次无副作用复核再条件写入；新待办/冲突落回 `goal_unfinished` 交接；已落盘但记账失败复用 `AutonomyMandateStore.reconcile`；撤销/换目标不新增领取）。
- REQ-READ-01：`b47bd15b6`（checkpoint 持久化可选 `evidence_refs`；`get_goal` 输出最新检查点 next/path/证据说明与仅 owner 可见的可回读引用并标注“历史记录，不构成新授权”；续跑短指令补一句按需读取提醒）。
- REQ-VIEW-01：同提交及 `81909567e`（`continuation_view` 同会话/同目标/同代次投影 + `autonomy_notices` 增量扫描；任务中心/授权状态/done 回执/前端展示；补证询问用尽按持久 `attempt == MAX_FOLLOWUP_ATTEMPTS` 展示，不凭 `next_due` 为空推断）。
- REQ-PROGRESS-01：同提交（跨 Run 进展指纹改用任务状态/验收证据摘要/最新检查点内容/外部作业状态迁移/同一调用有效结果内容指纹；重复失败、倒计时、同内容检查点、旧无字段记录与重复同结果不伪装进展；记录回放对照验证后切换）。
- 测试与卫生：`9898ce30e`、`991f896f3`、`2adea3db1`（新增 `tests/unit/test_planning_continuity_p0.py` 17 项与 `test_planning_continuity_p1.py` 12 项；ruff/pyright/arch guards 全绿）。

### 6.2 验证与部署

- 受影响后端集合 `701 passed`（含 p0/p1、goal/task/autonomy/plan_dispatch/continuation/truncation joint e2e、arch guards）。
- 前端 vitest `91 files / 940 tests passed`；`tsc --noEmit` 退出码 0。
- 官方 `bash scripts/ci_gate.sh --release`（代码相同的 rebase 前冻结候选）exit 0：ruff 0 new、pyright 通过、WebUI 通过、全量 pytest 20062 passed / 11 skipped；rebase 后 base 增量仅文档/知识卡（无代码重叠），已重跑受影响 701 项与架构守卫。
- 独立审查：RULE-AI-28 full_test 审查 PASS + RULE-AI-34 merge 审查 PASS（p0=0, p1=0，head `2adea3db1`）；Host `verify_ref=lane-a7980893:dadbbc7c`；merge queue 机检通过后 ff 入 main。
- 部署：generation 552，deployment `deploy-41672fa83ca646c292c96cf94e646f88`，code_root `.releases/2adea3db1cc398b40612af367d07814efb744ebb`；`service_control status(all)` 四服务 alive、`matches_desired_generation=true`、`verify outcome=ok`。

### 6.3 端到端验收（证据目录 `data/verification/planning-continuity-e2e-20261222/`）

- 主场景（`root-main5`，部署代码；真实引擎/队列/Web 人类 ingress/审批等待/进程重启；模型策略为确定性脚本以精确注入时序）：
  - 第 1 进程创建 Goal + 两项依赖任务 + `autonomy_grant`，只完成 T1 后阶段结束；第 2 进程恢复后队列自动接续，
    T2 触发 `host_access_request(wait_seconds=0)` 形成可观察人工审批等待（pending 持续 8s 后批准），`escalation_resume`
    队列项完成 T2；最终写入前依次注入 checkpoint（版本冲突）与追加任务 T3（任务账本变化），冲突落回交接，后续 run 发现并完成 T3，最终只完成一次。
  - 检查全过（`root-main5/evidence/checks.json`）：4 次 run、3 份 handoff（幂等键唯一）、2 次 yield continuation（每个 handoff 仅领取一次、claim/operation id 非空唯一）、
    `autonomy.goal_completed` 1 次、`autonomy.goal_completion_conflict` 1 次（first=version_conflict, second=task_ledger_changed）、
    T1/T2/T3 全 done、注入 checkpoint 保留、`side_effects.log == ["deliver"]`、get_goal/task_frontier 各 1 次。
  - 边界：验收进程位于外层 sandbox-exec 内，内层 host-grant 执行后端不可用；`host_access_request` 仅作审批等待闸门，批准后不执行 host 命令，T2 文件写入用工作区正常命令完成。
- 撤销对照（`root-revoke1`）：交接后撤销授权，队列再运行 15s：后续 run 0（1→1）、continuation 0、mandate=revoked、runs_used=0。
- 普通问答对照：脚本模型（`root-plain1`）与真实 provider（`root-plain-real1`）均仅 1 次模型请求（真实事件 `provider.call.opened=1/settled=1`）、无 Goal/Task/handoff/autonomy 事件。
- 真实自主任务（`real-llm-root3`）：真实 provider（glm/glm-5.3-flash）+ 真实引擎/工具，12 轮自主调用完成 create_goal/task_create（两项依赖）/autonomy_grant 与 calc 修复交付：
  Goal complete、两任务 done、`tests/test_ops.py` 5 passed、`DELIVERY.md` 生成、`side_effects.log == ["deliver"]` 恰好一次（单 run 完成，未触发跨 run 注入；跨 run 重启/注入由主场景覆盖）。
- 详细报告：`data/verification/planning-continuity-e2e-20261222/REPORT.md` 与 `checks_summary.json`。

