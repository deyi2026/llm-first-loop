# LFL Super-Agent Web 任务中心与非阻塞调度 v2.0

- 专项：SA-WEB-PRODUCT-V2-20261125（GOAL-20261126-a8d8e33b / lane-327abc12）
- 基线：main@a462389598f4（PR #127 后）；承接 PR #124（左栏轻量化）原 UI owner
- 状态：P0 实施中；P1 依赖项明确、独立推进
- 日期：2026-11-26

## 1. 定位（不是什么 / 是什么）

**不是**普通 chat 页改名，也不是新建一套调度引擎。**是**把既有协调证据
（`/api/v1/coordination/board` 的 lanes/overlaps/degraded/channel/help_items 与
审批/升级面板）组织成「任务中心」视角：一眼看到有哪些 Goal/Lane 在跑、哪些需要
我处理、哪些被阻塞、哪些在合并队列，并且每个任务行都能直达它唯一绑定的会话或
既有审批/协助入口。

**数据来源铁律**：只消费共享 `subscribeCoordinationBoard` 快照（单一 poller 已由
coordinationBoard 模块管理），零新增轮询、零新增账本、零新增基础设施。快照里没有
的字段绝不臆造（无证据的计数不显示；未知/陈旧/未登录/权限不足分别如实呈现）。

## 2. 一次有界反方拷问（grill_me 输出逐条答复）

反方拷问为一次有界模板评审（2026-11-26），以下为逐条答复，作为设计边界记录。
后续实施中如需再拷问，必须先改本节再改码，不反复空转。

### edge_cases
- **输入空/null/0/超长**：任务列表渲染空态「暂无活跃任务（快照无证据）」；
  计数区对 0 不渲染数字（无证据不显示 0，避免「0 完成 ≈ 全部完成」的误导）；
  超长 Goal 标题 CSS 截断（ellipsis），不换行撑爆布局。
- **系统时钟/网络/磁盘**：时钟不参与逻辑（排序用快照内 last_activity 原样透传）；
  网络失败沿用 LaneBoard 同款三态（错误态+重试按钮，保留旧数据叠加提示）；
  本组件不写磁盘（无持久化需求）。
- **并发 100 次**：本组件只读快照无副作用；操作类（协助/进会话/审批）全部委托
  既有组件（CoordinationAction/EscalationCenter），它们已有各自的并发防护。
- **身份/权限缺失**：`isAuthRequired()` 时快照订阅返回 null → 显示「登录后可见」；
  capabilities 不满足的入口不渲染（沿用 useCapabilities 纪律）。
- **配置/依赖不一致**：快照 `channel` 段缺失 → 灰色「协调数据不可用」不当作 0
  （LaneBoard 同款纪律）；`runtime_convergence` 缺失不影响任务中心主功能。

### failure_modes
- **最坏失败**：快照持续不可用 → 任务中心显示错误态+重试，主流程（chat）完全不受
  影响；无数据丢失可能（只读组件）。
- **可恢复性**：全部失败路径可重试（刷新按钮 / 共享 poller 下一拍）；无降级假数据。
- **检测**：错误态直接可见（不静默）；共享 poller 的失败已在 CoordinationChannel
  有错误通道，本组件复用同一信号。
- **重试**：手动刷新 + poller 周期，无新增重试逻辑（避免重试风暴）。
- **用户友好**：错误文案说明「可以做什么」（重试/登录），不暴露内部堆栈。

### ux
- **30 秒理解**：顶部六类计数 + 筛选器 + 任务列表三级结构，与 LaneBoard 心智一致；
  左栏入口图标+短文案，一眼知道是「看任务去哪」。
- **错误自助**：每条错误都带动作（重试/登录/打开来源）。
- **可观察**：显示快照 generated_at（如有）与「数据可能陈旧」标记，让用户看见
  数据新鲜度，不假装实时。
- **心智模型**：筛选器（全部/待我处理/本会话）与邮箱/工单系统习惯一致；操作按钮
  文案复用既有（协助/打开会话），零新概念。

### 新盲点（拷问中发现的补充决议）
- 「完成」计数：快照无「任务完成」字段，**不显示**「完成」计数（仅有合并 merged
  状态可作已收敛证据）——宁可少一项也不伪造。最终计数集合：活跃 lane / 待协助 /
  阻塞 / 合并队列 / 待人工决策，五类，全部有真实字段来源。
- 「待我处理」= help_items 中至少一条 need=block|info 且 to_session 为空或等于当前会话。
  当前快照没有 help workspace 字段，因此不按 workspace 扩展匹配；同 lane 多条 help 逐条判断，
  优先显示匹配当前会话的协助项，不做启发式猜测。
- 跨 workspace 禁用：检测方式为「当前 workspace 与任务 workspace 不一致且 scope
  热修复未部署」→ 按钮禁用 + tooltip 说明原因；scope 修复部署后此限制自动解除
  （判定字段来自快照，无需本组件维护开关）。

## 3. 八项取舍决议（用户指定清单的逐条落定）

| # | 取舍 | 决议 |
|---|---|---|
| 1 | 不是普通 chat 改名 | 任务中心是独立的 MainView `tasks` 视图，数据/操作/测试均独立；chat 完全不动 |
| 2 | 不增加账本/轮询/基础设施 | 只消费共享快照；组件内无 setInterval/fetch；账本零改动 |
| 3 | 已知目标确定性直达、未知复杂才短 Router | 已知 Goal/Lane/会话 → 点击直达会话或既有入口，零 Router 调用；短 Router 仅属 P1 且只接「无既有入口的新总体任务」 |
| 4 | 主筹不等待 worker | P0/P1 均不引入主筹等待语义；派工后主筹 Run 结束（P1 短 Router 同款） |
| 5 | 任务 owner/权限/工作区可信 | 绑定以快照 channel.sessions 的唯一 lane→session 映射为准（冲突即拒绝导航）；权限用 capabilities + isAuthRequired；跨 workspace 在 scope 热修复验证前禁用 |
| 6 | 证据阶段而非假百分比 | 任务行显示 lane 阶段（active/verifying/merged）+ verify_ref/evidence 引用 + last_activity；无百分比、无「完成度」臆造 |
| 7 | 审批只复用真实授权 | 审批入口指向既有 EscalationCenter/审批来源组件；不在任务中心重复审批引擎；无授权的按钮不渲染 |
| 8 | 移动端/失败恢复 | ≤900px 抽屉内 44px 触控目标；快照失败三态（错误/陈旧/缺失）+ 重试；操作失败沿用被复用组件的既有回执纪律 |

## 4. P0 规格（本 PR 实施）

- **左栏入口**：`v2-tool-entry` 同款紧凑按钮「🤖 Super-Agent」，加入底部工具区
  （PR#124 的 v2-sidebar-tools），testid=`sa-entry`；不新增常驻大块条。
- **视图**：`MainView` 增加 `"tasks"`；App.tsx 分支渲染 `<TasksCenter />`。
- **组件**：`webui/src/components/tasks/TasksCenter.tsx`——
  - 订阅 `subscribeCoordinationBoard`（LaneBoard 同款）；
  - 五类计数徽标（活跃/待协助/阻塞/合并队列/待决策），各有字段来源，缺失不显示；
  - 任务列表：每行 = lane/goal/绑定会话/阶段/短 sha/last_activity/阻塞原因
    （help_items 中对应项）；冲突绑定行显示「多会话绑定，需人工到协同看板处理」；
  - 筛选：全部 / 待我处理（help_items 命中）/ 本会话（绑定 session==current）；
  - 操作：打开会话（绑定唯一时）/ 协助（委托 CoordinationAction）/ 打开协同看板
    （切 lanes tab）；
  - 跨 workspace：scope 热修复（lane-654037a3）未部署期间，非当前 workspace 的
    「打开会话」禁用 + tooltip；检测依据 deployment.deployed_sha 与快照字段，
    不维护私有开关。
- **P1 入口占位**：主区顶部输入框区域显示「智能派单（短 Router）能力未就绪」+
  依赖说明（scope 修复 + 服务端角色白名单），按钮禁用；绝不静默降级为普通 chat 提交。

## 5. P1 规格（依赖明确，不在本 PR 实施）

依赖链（顺序）：
1. scope 热修复（lane-654037a3，owner 90c63e89）合并+部署+活体验证；
2. 服务端审查：Task/Goal/HelpInbox/TaskClaim/Scheduler/role resolver 的现有
   权限与队列语义（只读审查，产出结论回执）；
3. 短 Router 接入：服务端角色白名单（复用主筹 lane-b6fd24e1 pluggable
   model_roles——operator 配置候选/替补，不硬编码）；有限预算与工具集；
   只做接单/拆分/分配/汇总四类动作；派工后主筹 Run 立即结束；
   已知目标（有既有入口/直接可达）零 Router 调用；
4. 测试：429/重启恢复/4–8 并行/已知目标不阻塞/无重复副作用（幂等键=任务受理回执）。

P1 期间 P0 表现：能力未就绪占位，不伪造。

## 6. 测试计划（P0）

- 桌面/手机响应式（≤900px 44px 触控目标）；
- 任务真实绑定（唯一→可导航）/ 缺失（未绑定行不可导航）/ 冲突绑定（拒绝导航）/
  权限（未登录态）/ 陈旧快照（generated_at 缺失或 poller 失败）/ 刷新失败重试；
- 无重复轮询（组件挂载/卸载不改变共享 poller 订阅数语义——单 poller 断言沿用
  coordinationBoard 测试口径）；
- 既有回归：chat 导航/审批/左栏布局（PR#124 全套）/LaneBoard/App.knowledge-page。

## 7. 明确非目标

- 不做百分比进度；不做全局汇总指标（无跨 workspace 证据）；不新增后端端点；
- 不改动 EvolutionPanel.tsx（lane-5b063995 owner 域）、model_roles/factory
  （lane-b6fd24e1 主筹域）；
- 原 P0 阶段不改 routes.py/human_turn_queue/queue_recovery 的限制，在本次 CI 接续集成中
  仅对服务端 accepted Run 绑定、原子接续及既有 /ci-continue 接线解除。旧 scope lane-654037a3
  已关闭并重登记为 lane-6ff5d250，后者因 PR134（fc20833bf）完整吸收 scope 修复而关闭。
  唯一正式交付 lane-9ffe29f0（owner=83179e63-a587-4572-b471-aab9a38ce37e）已声明三文件，
  原 owner 于 2026-11-29 23:01:04+08:00 通过 help_resolve 回执 13c7c19f74e3 确认归属、
  范围授权及 ChatGPT 直接修订安排；保留 PR134 scope 语义，不扩大其他 owner 域。
- 不在本 PR 实现 P1 短 Router。

## 2026-11-28 集成收口：受管启用与 CI 等待

- 配置由既有 runtime resolver 管理：`[web] coordinator_light_role = "orchestrator"`；`LFL_COORDINATOR_LIGHT_TOKEN` 仅由 Host 秘密环境注入，兼容既有受管 dotenv，绝不写入 runtime.toml、前端、会话或日志。非 Web 服务不投影该角色/令牌。未配置或无效令牌仍 fail-closed。先验证新发行代码的配置解析，再执行统一受管切换；回滚时先关闭新角色并撤销令牌，再切回不认识该 TOML 字段的旧发行。
- CI 等待复用后台 JobRegistry 与既有 `schedule(event_predicate="job_terminal")`，不在 Scheduler 的 flock 临界区进行网络 I/O，不新增轮询器、账本或授权面。`python -m scripts.ci_terminal_wait --repo OWNER/REPO --pr NUMBER --base BASE_SHA --head HEAD_SHA --timeout 900 --interval 120` 仅观察精确 PR/head/base 和基线政策的 workflow 终态。Worker 在受管后台 Job 启动后，用既有真人授权链登记一次性 `schedule(wake=true, event_predicate="job_terminal", predicate_ref=真实job_id, after=960)`；醒来读取真实 job_output，再按原门禁核验 required checks、独审、CAS 与保护合并。失败、过期、限流、身份变更都不得被解释为 CI PASS。观察器不读取 Host 签发凭据，公共 API 限流时 HOLD，不反复请求。
- 此阶段观察器与既有 Scheduler 单元回归已实现；尚需真实 Worker 自动登记 CI 等待及 `/ci-continue` 可信入口验收。不得把脚本 exit0 或 caller 自报状态当作合并授权。原 `/ci-continue` 仍 fail-closed，直至真实接续链闭合。

- 真实 Worker 绑定已接通：仅服务端 frozen claim 在 accepted-boundary CAS 落盘实际 Run generation；生命周期 holder 跨 yield 传播至 execute_command JobRegistry，拒绝 caller 声明代次。真实队列+BackgroundRunner+EventStore+子进程验证（仅 LLM fake）。
- `/resume-job` 不再只写标记后 poke 空队列；同一队列事务写入一次性 continuation 与 marker，冻结原 scope，poke 仅加速，失败/重启由既有 fallback 领取。失败 Job 不进入成功接续，CI red/timeout 仍需经现有授权 Scheduler 通知 Worker；未接通自动 CI 登记前不宣称自动交付闭环。

### CI终态自动接续（实际接线）

- 经既有 coordinator token/role 授权的派工卡可显式提供 `ci_wait={repo,pr,base,head,timeout,interval}`。服务端规范化精确命令；Worker 用 `execute_command(argv=..., run_in_background=true)` 启动观察器。accepted Run 的真实 operation/generation、workspace 与命令必须匹配才登记；每卡一Job、每scope最多16项。工具回执明确已登记时结束Run，无需等待；真实 CI 绑定登记失败为HOLD，不重启已启动Job。普通后台任务或无 ci_wait 的派工保留 wait/job_output 回执，不标 CI HOLD。
- 复用 ExternalExecutionJournal 持久化 operation_id 与 command_sha256，重启仅采信同owner持久事实。复用 QueueServerFallback 既有tick（默认15s）有界读取已登记Job，无额外网络轮询/线程/模型。终态0/1/3及可证实孤儿HOLD通过同一队列事务创建一次性后续任务；取消或绑定不可证实不唤醒，过期记HOLD；disabled/无token暂停未来接续。已入队通知按既有队列取消规则处理。
- `/ci-continue` 是既有token保护下的已登记事实查询/补触发入口，不接受调用方CI结果。自动接续只通知原owner重新核验真实CI/Goal/候选，不授予review/merge/Host权限；不伪造真人Schedule wake grant。
- 验收使用真实Runner、EventStore、execute_command子进程、重启后的JobRegistry与真实队列，隔离观察器模拟0/1/3，真实GitHub网络结果尚需远端验收。

### 2026-11-30 V3 短 Router 规划阶段（候选，未部署）

- 复用 `ModelClientPool.role_client_snapshot("router")`，仅 operator 明确配置候选才启用；不继承 execution/reviewer、不写死模型。生产现有 execution 角色不等于 router。真实探针仅在隔离进程显式映射现有候选，不修改生产配置。
- 任务中心 `planner/status`、`planner/preview` 复用 Web 鉴权与当前工作区会话边界；只接收用户明确选择的 1–8 个 active Web/Feishu 会话。模型只见目标和会话别名/短标题，不见 session ID、历史、Host token、工具。工作区 epoch 变化或目标失效拒绝返回计划。
- 单规划槽，最多两次 operator 候选尝试、2048 输出 token 上限、15s 接受预算；共享客户端不变更，独立 transport，禁用内部重试。429/1305/网络/超时按剩余预算尝试替补；权限/格式/越界错误拒绝，不重放工具。流读取超时为 transport 约束，不能宣称严格硬实时；迟到结果不采信。
- JSON DAG 1–8 项，顺序 ID，依赖只能指向已出现任务，目标必须是白名单别名，未知字段/循环/重复键/截断/工具调用拒绝。UI 按需加载，最多渲染30个候选并支持搜索，不新增轮询。
- **当前只生成计划草案**，没有创建 Goal、Task、派工或授权。已知目标仍走原直接派工。后续将计划确认绑定到既有 Goal owner/TaskClaim 与队列 operation_id，依赖必须以权威任务验收证据为准，不能以 Run completed/模型自报成功代替；复用既有恢复 tick，不建第二套账本。`task_store.py` 由其他 Lane 占用，避免并行抢写。
- 隔离真实模型探针：GLM-5.3-flash，12.048s，240 prompt / 620 completion tokens，T1/T2 独立、T3 依赖两者；未执行工具或派工。尚未正式启用、独审/R9/CI 或部署。

### 2026-11-30 V3 正式计划与自动调度（历史候选，已由下节纠偏取代）

- 用户确认草案后才登记 `GOAL-PLAN-<operation_id>`。明确选择一个独立主统筹会话；1–8 项任务由当前工作区允许的 Web/Feishu 会话承担。主统筹不得同时是本计划执行会话；同一 Worker 可顺序执行多项，但不能覆盖已有活跃 Goal、在途 Run 或旧队列。使用现有跨进程 `management_lease`，不伪造会话身份。
- 计划与子 Goal 绑定只存既有 GoalStore，稳定 ID + 严格 flock（锁不可用拒绝），同操作同载荷复用、异载荷拒绝；最多四个活跃计划。HTTP 返回持久登记回执并唤醒既有 QueueServerFallback，不在请求线程执行派工或模型调用。恢复 tick 每计划一次 Goal 快照，非持久缓存；无新轮询线程、无第二套任务账本。
- 子 Goal 按 DAG 就绪创建，Worker owner 使用原 `task_create` / `task_update` / TaskClaim / `update_goal`，调度器不代写任务状态或签发 claim。队列使用稳定 `origin_operation_id`，复用终态压缩回执；取消/失败/未知不自动重放。队列领取再次核对父子 Goal/代次/会话/工作区/依赖；父 Goal 阻塞后未领取的计划项 HOLD，已接受 Run 不强杀。
- 依赖释放要求子 Goal 正式 complete、精确 title/acceptance、所有任务 done、evidence_required、verified 时间及引用摘要一致、无 stale/revised；任务账本坏行或并发变化拒绝。不能以队列终态、Run 完成或模型文字替代证据。总体 Goal 额外要求全部子 Goal 证据通过，之后仅唤醒 owner 做总体验收，原证据/REQ/spec 门不降级；不直接调用 GoalStore.update 宣称成功。
- Goal 详情展示子目标验收进度，范围外任务隐藏细节。用户确认网络回执未知时复用同一 operation_id，不重复创建计划。模型 role 仍需 operator 正式配置；计划确认不是 Host/Reviewer/合并授权。
- 已隔离验收真实 Goal/Task/Evidence/队列持久化、DAG、重启去重、取消不重放、父阻塞领取拒绝、错误验收/损坏账本拒绝、1/4/8 队列领取（非真实模型 Run 压测）、owner 正常证据收口。剩余：真实 Worker 运行中 claim/审批/429/重启端到端、桌面/手机操作及性能实测、最终独审/R9/CI/统一部署。阻塞任务保留真实状态，不自动重新授权；取消后的重新派工需人工明确处置。

### 2026-11-30 V3.1 自主协作、无强制主统筹（用户批准，候选）

拷问结论：协调能力不等于常驻协调 Agent；明确依赖由程序处理，已验收任务不重复验收，真正的集成/交付/独审/R9/实机验收作为显式任务。取消强制独立 owner、owner 活跃/空闲前提、owner/worker 互斥、四个活跃计划上限及最后一次模型 Run。

- 人工确认完整验收任务图后，在原 GoalStore 登记无会话 owner 的 aggregate plan（`acceptance_mode=confirmed_graph`）。不是会话 Goal，不占 Run、不参与隐式 Goal 选择、不授予 claim、不允许普通模型 Goal/Task 写入。当前工作区与会话根严格绑定，普通会话 Goal/TaskClaim/REQ/spec/审批/独审/发布门不变。
- 手动编排无需 Router 或 coordinator role/token；智能规划仍由 operator 配置的 Router 角色可选提供，单次短模型草案最多八项，可编辑和继续追加。正式确认按序列化任务图 256 KiB 安全请求边界验证，不再设置八项业务上限。所有目标验收条件必须在确认图内表达；未列入的集成/交付不能凭子任务通过自动宣称完成。
- 复用既有 QueueServerFallback；每轮最多检查八个计划、最多新增八个队列意图，游标轮转公平推进，重启不依赖游标持久化。真实会话 lease、旧队列、工作区范围、依赖、准入屏障与终态去重保留。单个 Worker 忙/归档不阻塞其他独立任务；已验收 Worker 归档不抹去有效证据。
- 自动收口只针对 aggregate plan：精确冻结图、子 Goal 正常完成、任务验收及证据摘要校验。生成子 Goal generation/version、任务账本 SHA256、图摘要回执；证据读取与哈希在 Goal 写锁外，锁内重新对账父子快照及账本文件身份/修改戳后原子落账。拒绝额外 parent REQ/spec/Task 图，不绕过普通会话终局门；无额外模型验收或重复独审。收口回执是当时证据快照，不代表未来代码变化仍有效。
- 当前验证为隔离账本/队列/HTTP/组件交互回归，不等同真实模型并发或生产部署。后续必须完成真实 Run、429/审批/重启恢复、桌面/手机实机及性能验收，再按原独审/R9/CI/受管部署流程交付。
- 实际 Chrome 隔离验收：无 coordinator/Router 的单会话手动计划确认成功，真实 BackgroundRunner 领取队列并产生 `run.end`；使用 FakeLLM 故意不提交证据，父子 Goal 均保持 active。真实证据齐备自动收口另由真实 Goal/Task/Evidence 账本回归覆盖。目标详情显示 Run 已结束但证据待补齐、失败/取消、队列 HOLD；包含压缩终态回执，刷新复用现有协调看板节奏，无新增定时器。最终 335 Python + 22 Vitest 通过，tsc/build/diff-check PASS；真实 provider 1/4/8 并发、审批/429/重启及手机验收仍待完成。生产 Generation 472 未变更。
- 2026-11-30 真实模型并行验收（隔离 workspace/data，实际 BackgroundRunner/QueueServerFallback、真实 provider transport）：1/4 路峰值 1/4、全部完成，耗时 18.20/19.74s，平均进程 CPU 2.1/5.1%，峰值 RSS 133.5/137.2 MiB。首轮 8 路峰值 8、7 完成、1 GLM HTTP429，测试夹具遗漏实际 execution role 配置；修正后 8 路全部 HTTP200、全部正常终态，启动约108ms，整组37.55s，平均 CPU5.0%，峰值 RSS141.4 MiB。无主统筹，无验收证据故 Goal 保持 active。上述为小型隔离负载，非生产性能基准或真实业务目标完成率。
- 首轮暴露真实缺陷：handled llm_error 的 generator 正常返回使 queue terminal 被标 completed。最小修复 LoopResult.run_end_reason 与 BackgroundRunner callback，保留 SSE done 契约；不完整 Run 记 failed，安全机器原因随队列压缩回执保留，任务中心显示异常待处置，不自动重放。136 定向回归通过；审批/重启屏障/模型替补专项77通过（7依赖弃用警告）。另单次受控注入主模型429（非真实HTTP请求），实际 MiniMax-M3.1-Flash HTTP200、Run正常结束34.94s，证明配置替补链可用；未声称自然429在正式配置下已重现。生产 gen472 未变更，测试进程均退出。真实手机及正式 Lane/独审/R9/CI/部署仍待完成。

### V3.1 协调闭环增量（2026-11-30）
- 协调事项与消息/模型/业务结果分层。沿用 HumanTurnQueue 原子持久化，case_id+target+scope+attempt，初始入队与事项登记同一写事务；现有 QueueServerFallback tick 有界巡查（每批8），不增加调度线程或主统筹 Run。队列压缩保留终态回执；模型证据仅按精确 queue_id 的有界事件窗口提取，缺证据不伪造。普通协调默认走闭环，紧急插入仍为当前 Run 的显式旧入口。程序追问仅服务端领取，使用既有 delegated ingress，不能冒充新真人授权；原始范围仅供对账，不重放原指令。默认60s检查、120s起退避、WAITING 600s低频状态巡查、3次自动跟进预算，显式继续可增加一次。真实结果可用既有Goal证据门验收；通用协调事项不能仅凭模型DONE自动关闭，需实际结果确认。当前通用协调接线已完成，确认任务图的终态追问复用仍需补齐。
- 真实协调冲突 lane-cbd95165：初次模型5次HTTP200最终事件34557/run.end34559；第二次11次HTTP200最终34949/run.end34951，正式lane v6→v7 contract_changes优先顺序回执（非强制路径释放）。本专项正式lane-e5b528df v1 open，28声明路径。
- 隔离真实模型：case66de6fdd...双轮HTTP200、自动跟进后人工核验关闭24.26s（初版）；实际Chrome caseee7d2743...点击任务中心→闭环协调，首轮正常，第二轮真实 delegated ingress、2次HTTP200但测试max_iterations=2终止，正确HOLD，未完成浏览器恢复/关闭验收。随后补齐原范围对账上下文及等待巡查。最终隔离真实模型 case1c823cc5...：首轮user2/HTTP200 seq19/final23/run.end24 IN_PROGRESS，自动跟进user25 delegated=true/HTTP200 seq42/final46/run.end47 DONE，40.31s，两轮真实终态，核验后关闭。隔离测试缩短巡查/退避至1s，不代表生产延迟。测试进程及自建浏览器页清理，生产gen472未变。后端108定向回归、WebUI类型检查与23项组件测试通过（act警告）；最终构建与正式独审/R9/CI/部署、真实浏览器恢复关闭、手机及多事项并行验收待完成。
