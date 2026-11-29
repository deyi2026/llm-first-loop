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
