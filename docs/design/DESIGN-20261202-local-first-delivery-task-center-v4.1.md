# LFL 本地交付优先与并行任务中心 V4.1 收口设计

日期：2026-12-02；基线：`922d2cf6d47ee2c0dd79285c2d175871a61df580`；状态：候选实现及定向回归，尚未独审/集成/部署。承接 Owner 已确认的 12 月 1 日 V4 设计，不替代原 24 项验收矩阵，不改变正式治理规则。

## 1. 实际基线

PR #183、main CI 46849420248 success；Generation 480，统一发布 `release-20261202-main-922d2cf6-gen480` succeeded，四服务实际运行身份一致，Web 15031、Feishu 15142、Learning 15402、WeCom 15537。原 R9/CI 证据只覆盖该冻结树。真实验收计划 `GOAL-PLAN-e922d2cf600000000000000000000480` 已 complete，T1/T2 真实工具证据、依赖自动接续、父 Goal 自动收口；T2 曾因可选标志漏填阻断，正式补建验收任务复用原证据后完成。两次 Router 真实预览一失败一成功；不能以一次成功认定稳定性。当前风险分类仍 shadow_only，未启用低中风险非阻断推送/合并。原设计的完整实机矩阵未全通过。

## 2. 本轮最小修复

- Router：继续复用已配置候选、单槽、总预算 5–120 秒（默认45）、最多两次调用。普通 JSON/结构/截断失败丢弃并允许下一已配置候选重新生成；工具调用越界、不支持 transport、非重试认证错误仍拒绝。所有候选均非法则返回 invalid_plan，不生成伪计划，不自动确认。尝试记录仅固定分类、模型与耗时，不返回原始输出/秘密；前端展示失败与替补事实。
- 验收：已确认图中的精确 title/acceptance 必须有 done 且真实 verified 证据；该义务由图绑定决定，不由模型重复声明 evidence_required 决定。保留 evidence digest、verified_at、premise_stale、acceptance_revised、子 Goal/owner/依赖绑定、普通辅助任务证据门和原有权限。无证据仍拒绝。不迁移账本、不重建已完成任务、不触碰其他 Lane 的 TaskStore/tools_task。
- 跟进：HumanTurnQueue.enqueue_once 对终态 operation_id 正确去重，旧 failed→同 attempt 实际无法重发。只对明确 transport/llm_error 的已终态跟进，按原退避与三次总上限新建下一条证据询问；已保留 reservation 但未入队仍同键恢复；取消、撤权、未知失败、耗尽不自动重发。原始任务失败不重放。执行与只读投影复用同一 next_due 判定；展示真实失败原因、在途、暂停及下次巡查。无新 scheduler、数据库、授权、全局锁。

## 3. 验收对账与后续顺序

原 V4 T01–T24 不用主观百分比替代。T24 已有正式发布证据；T06 本轮前的真实隔离集成保全共享脏树；T04 有真实受管 CAS 集成但仍需同基线竞争的实机证据；T10/T11/T12 有真实任务依赖及证据拒绝的部分证据，持续协调、审批与 CI 自动恢复需补实机。T07/T08 有旧审查/R9/恢复证据，不自动认定所有故障分支通过。T01/T16 仍需一条普通修复零 Push 的本地部署验收；T02/T09/T23 保留权限专项真实正负验收；T03/T21/T22 仍需严格 1/4/8、手机、八标签页/leader 切换；T05/T13/T14/T15/T17/T18/T19/T20 按原矩阵补齐尚缺的真实冲突、重启、回滚、目标服务升级、发布漂移、同工件免重启、历史证据及限流隔离。已验证范围不重复执行。

P0：本候选独立 Reviewer、完整 R9（门禁相关改动）；通过正式本地集成入口合入 main。随后仅在兼容性验证后部署受影响服务；共享运行模块不兼容则一次统一部署。阶段发布独立，不把 Push/PR/远端 CI 作为本地完成前置。生产 Gen480 保持至候选通过。实机用已确认任务图验证无 flag 的真实证据、无证据拒绝、真实 Router 替补、跟进真实模型反馈、审批/CI 恢复、重启恢复、幂等；不要为验收伪造审批或 CI。

P1：现有 risk_audit shadow_only 尚非正式启用，另以真实风险分类/受管入口及正负证据独审后启用；不以文档改动降低门禁。历史 Goal 当前 271 complete /115 active /10 blocked，30 个非 complete 且关联 Lane 全终态，仅按证据分类补验/移交/合法关闭，禁止批量写 complete。旧 CLI PID29598 Gen468 属交互 TTY，先核对安全退出条件，不强杀。Deepin、手机和严格并发验收保留，当前连接未证明其真实结果。

## 4. 候选测试证据

`sess-94892-1724`：66 passed；`sess-94892-1726`：79 passed（审批接续、CI 终态、任务投影、证据、队列恢复、风险分类）；`sess-94892-1730`：投影与计划复验 41 passed（重叠，不重复计数），TypeScript typecheck PASS、WebUI 25 passed。测试包含实际临时持久化队列、压缩回执、重建实例、真实 evidence ledger 和依赖图；不冒充生产实机验收。保留原安全边界，正式审查及完整 R9 尚未执行。

## 5. Owner 12-02 批次交付纠偏（V4.2 候选）

原 V4.1 的 full_test Reviewer `subagent_6190d01016c4` 已 PASS；其 R9 `job-fbd9990fd2c94563b5b5` 已运行，保留冻结 `5838c83c8` 的实际终态，不取消、不重复、不将其 PASS 当作后续组合候选的 PASS。Owner 要求先完成批准范围内剩余必要开发，再集中交付。纠偏 `q_3aa004258d9e` 已 applied，原执行 Run 已释放；本地 main 仍 `922d2cf6d`，Gen480 不变。后续开发在独立 `fix/v4-batch-delivery-20261202`，原冻结树不写。

根因：RULE-AI-28 旧代码闸仍写 PASS 才全量测试；RULE-AI-34 把每个中间 Task done 与 main 集成绑定；开发专项纪律仍把正式合并、部署一律串联完整 R9 与远端 PR/CI。三处正文与 code-review-gate、merge-review-gate 及 execute_command 的 review_gate 提示同步修正。中间开发 Task 按自身真实证据完成，交付 Goal 保持开放；不新增阶段账本或全局调度。只有冻结批次才安排必要正式门禁；官方 R9 与 Reviewer 可并行，已知 P0/P1、未知风险、权限、发布仍按原严格边界。

新增现有 `merge_review_start(action=plan)` 的只读分支：Host 核对登记 Lane、当前本地 main、branch/head、干净树、同仓库、本地 base 祖先及实际 diff，复用现有保守 Git 风险分类，返回精确 base/head、tier、test_scope、full_r9、原因。低风险建议 focused，中风险 focused_and_dependencies 并按影响决定全量，高/未知风险 full_r9 required。计划不是独审、测试或执行资格，不启动 child、不签发 verify_ref、不改变人工批准及远端门禁；旧 push risk_audit 仍 shadow_only。当前 allowlist 保守，未知路径、治理清单及混合敏感变更仍高风险，不能宣称所有普通修复已免审。后续正式风险启用须完成可信入口、负向验收与真实零 Push 本地交付；不得通过作者标签、文档或修改测试降低安全门。

定向回归：`sess-94892-1765` 150 passed（真实 Git 风险分类、Host plan、拒绝脏树/漂移、无 child/receipt、原签发负例、规则同步）；`sess-94892-1774` 32 passed（开发门、官方 R9 不依赖/不签发审查、提示复验，其中1项与前组重叠）；Ruff PASS。当前只完成批次治理及风险测试计划接线，不代表完整 V4 已实现或生产已启用。继续核对原 T01–T24：优先实际补齐风险准入、审批/CI 依赖恢复、任务中心证据与本地工件对账；历史 Goal 只读分类、旧交互 CLI、Deepin/手机/严格并行仍待真实验收。不要为每个增量重新启动独审或完整 R9；最终按实际覆盖链补审并运行一次最终候选完整 R9，之后受管本地集成、一次必要部署及实机验收。旧 Lane 在其真实 R9 终态后正式交接，禁止重写其冻结证据或重复登记重叠 claim。

### 5.1 本地优先的实际程序阻塞补齐

继续排查发现 `dev_gate.py` 与独立 `dev_commit_host_authority.py` 仍把 origin/main 跟踪引用当本地开发基线，`HostVerifyAuthority._lane` 也要求跟踪引用为 local main 的祖先，远端前进、分叉或跟踪引用缺失会错误阻断本地提交/集成。现统一以真实 `refs/heads/main` 为本地基线，保留精确 base/head/祖先、干净或已暂存树、Lane 范围、仓库/remote identity、保护路径、签名/TTL/单次消费、Host 人工批准与短 CAS。远端发布仍按实际远端基线及原保护门禁，不使用本地凭证替代。真实 Git fixtures 验证远端跟踪前进/分叉/缺失不阻断本地，local main 漂移、非祖先、脏树、越权仍拒绝；远端跟踪变化不使同一精确本地审批失效。`sess-94892-1782` 91 passed，`sess-94892-1786` 118 passed（与前组有重叠，不重复计数），Ruff PASS。独立 Host 开发签发器仍需受审后正式更新安装版本并实机验收；未更新前不以仓库源码冒充宿主已生效。仍保留当前候选高风险最终独审/完整 R9，不在每次修复后启动。

### 5.2 任务中心交付事实接线

已有 `coordination/board?include_delivery=true` 后端投影未被任务中心消费。复用唯一可见标签页 Board poller：仅任务中心订阅存续时请求额外 Git 跟踪比较，退出后恢复原请求；不增加轮询、联网 fetch、状态账本或权限。任务中心可展开查看真实 local main、remote tracking（明确未联网核验）、两侧独有提交、部署目标、四服务实际清单身份与 PID；不把跟踪引用一致当作已发布，不把工件匹配当作功能验收。缺失、刷新失败或同一快照 main 漂移均明确未知/待刷新，不显示陈旧绿状态。TypeScript typecheck PASS，`sess-94892-1807` WebUI 4 files / 41 passed，包含单轮询 opt-in 生命周期、main 漂移、缺跟踪、服务混合身份、刷新失败及旧组件回归。真实浏览器/手机验收仍待最终部署。

### 5.3 普通命令审批真实接续与失效队首治理

实际代码排查：`register_managed_wait` 只有测试调用，正式 `escalation_wait` pending 超时没有登记；旧登记只允许 approved，且入队/claim 没有一致核对 workspace 和 Goal generation。现由原 owner 的真实 wait 超时登记，使用创建时签名覆盖的 Goal/generation/workspace，核对当前可信上下文与原申请，兼容超时与人工批准竞态。相同命令的 pending 去重也核对 kind/tool/原 Goal 及工作区；不跨区复用旧审批。入队在现有原子队列锁内核对预期 scope 并盖同一快照，claim 再核对签名、未消费、有效期、原 owner/Goal/generation/workspace；批准路由只在新入队时复用原 fallback 唤醒。无效的程序生成唤醒以 cancelled 终态保留原因，不占 FIFO 队首阻塞后续真实用户消息；不取消原审批、不重放命令、不签发或消费令牌。普通 command 才自动接续；host_grant、verify_receipt 不共享灾难令牌期限，仍需各自可信凭证有效性接线，跨进程签名不可核仍 fail closed，不能宣称所有审批/重启路径已实现。

定向证据：`sess-94892-1853` 249 passed / 1 failed（新测试误读 decide 返回的脱敏 token 字段，实际消费须由 store.get 获取）；修正测试及收紧原始绑定后 `sess-94892-1857` 8 passed，`sess-94892-1862` 69 passed（含正式 wait 工具、跨区拒绝、同键幂等、已消费唤醒终态、跨区去重；与前组有重叠）；`sess-94892-1865` changed Python Pyright 0 errors/warnings；Ruff PASS。生产实机审批和 CI 仍需最终部署后验证。原冻结 `5838c83c8` 的 `job-fbd9990fd2c94563b5b5` 已真实 completed/exit0/state_durable=true，耗时约19m37s；仅保留该候选证据，未启动新全量测试。Gen480 四服务 PID 保持15031/15142/15402/15537。本批继续开发，不进入交付。

### 5.4 Host 授权、合并凭证接续与 CI 巡查公平性

复用原 EscalationStore/HumanTurnQueue/fallback，不新增授权、调度器、账本或全局锁。HostAccessRequestTool 在明确延后或等待超时登记；VerifyReceiptRequestTool 在待人工批准时登记；普通 wait 统一覆盖三类。原 Goal/generation/workspace 签名绑定不变。Host grant 唤醒只读实际 grant 签名、scope/期限、使用次数、撤销状态及精确 request/command/cwd/file hash 绑定，复用原 scope 判定；不消费或续期。verify receipt 唤醒只读实际账本，复用 `check_verify_covers_base`，核对签发证据中的 request/review/approver、reviewer、scope、base/head/lane 和 TTL；不是合并授权，实际 merge 仍须原 S0/Host 门。真实签发后队列幂等，claim 重验；撤销或缺失凭证取消无效提示，不阻塞后续用户消息。仍不可把跨进程无法验签的旧批准当作可用授权；真实文件版本/候选漂移仍由执行或合并门最终复验。

CI fallback 原 `items[:16]` 会被长期 running 首批永久占据。复用原 tick，按稳定 queue_id 轮转，每轮至多16项；游标只是扫描提示，重启归零无权威影响；单条异常记录留日志，不阻塞其他真实终态。未增加远端请求、计时器、授权或持久状态。测试包含18项前16 pending、后项 terminal、异常项及游标记录移除，另保留真实 JobRegistry 重启/撤销/幂等回归。

实际证据：`sess-94892-1890` 171 passed/1 skipped；`sess-94892-1897` 64 passed；最终合并定向 `sess-94892-1899` 237 passed/1 skipped（包含前两组，不重复计数），新增实际 HostAccessRequestTool + signed grant issue/revoke + queue claim、VerifyReceiptRequestTool + HostVerifyAuthority.issue + receipt 缺失/正常 claim。`sess-94892-1904` changed Python Pyright 0 errors/warnings；Ruff PASS。真实浏览器/跨服务/跨重启验收仍待最终部署；低中风险可信非阻断集成仍未启用，不把 shadow plan 或 wake hint 当作 merge PASS。当前 main 922d2cf6、Gen480 四服务 PID 不变，未启动新独审/R9/Push/部署。

### 5.5 已签发凭证复用、开发 Host 当前态及并行增量门

`merge_review_start` 先查现有受保护 verify_receipts 账本的同 Lane/base/head、scope=merge、当前配置 Reviewer、正式 Host 人工批准来源及原 TTL，复用原 `check_verify_covers_base`。返回原 verify_ref 而非新 child/grant，不签发、不续期、不复活未批准的跨进程 review；重新核对真实 Lane/本地 main/干净候选，原合并队列继续执行全部机检。相同候选启动中使用原短 mutex 的临时 reservation，finally 释放，不持锁跨 Git/Reviewer 请求，不增加全局锁。`sess-94892-1923` 191 passed（含真实签发后重建 authority、原字节/TTL 不变、失效/漂移/模型拒绝、启动竞态和原 merge queue）。

独立 dev Host `inspect_repo` 原错误遍历全部 append-only Lane 历史行：同 Lane 多次更新被当成多个当前 Lane，已关闭 Lane 的旧 open/active 仍误阻断；反之 verifying/merging 的真实冲突漏判。改为按 Lane ID 取严格递增 version 的最新行，终态不得复活，坏行/逆序/重复/非法状态 fail closed；当前四种 live 状态均保留路径冲突检查。真实账本只读验证 266 个 Lane，0 非法/逆序记录；237 个终态、29 个 live。`sess-94892-1938` 91 passed（Host+dev gate）；Pyright 首轮类型收窄2错误，显式收窄后 `sess-94892-1944` 0 errors/warnings，11项新增回归复验通过。未更新独立宿主安装件，须最终受审安装后实机验收。

`r9_commit.sh --dev` 原从进入起占用 common lock 直至定向测试结束，导致独立 worktree 互相排队。复用原 worktree 锁覆盖各自检查，common lock 缩至 Host 消费和原生提交；取锁后、消费后均核对 exact HEAD/ref/tree、本地 main base、无未暂存/未跟踪文件，保留原 Host 签名/期限/单次消费/路径保护和 hook。`sess-94892-1941` 19 passed（真实锁函数两独立工作树同时进入检查、提交临界区串行、同工作树互斥、原 R9 证据回归）；bash -n/Ruff PASS。该测试不冒充独立 Host 真实签发/消费。未启动新独审/完整 R9/Push/部署。低中风险 shadow 分类尚不能独立签发 merge 资格；不能以路径标签或 agent 测试报告替代可信证据，正式非阻断集成仍待收口。

### 5.6 可信低中风险本地验证入口（首批确定性范围）

在现有 `merge_review_start` 增加显式 validate，复用原 Host 冻结、短 mutex、verify_receipt_request、浏览器人工批准、受保护账本和合并机检。风险标签、agent 自报 PASS、可写日志、计划均不签发资格。Host 对真实 base/head 及每个中间提交重算确定性证据：普通 README 已有纯文本段落替换（CommonMark 解析，拒绝代码/链接/HTML/结构变更），已知中风险 Python 路径仅 AST、注解、token、注释和行位置一致的格式变化，已知 CSS 路径仅无引号/转义的行尾空白等价；任何解析不明、实际行为变化、保护路径、敏感/二进制/结构变化均保留独审。验证摘要绑定原始 blob、commit、base/head、检查版本；申请及人工签发重算，旧 pending 不因重试复活。scope 固定 local_merge，receipt 明示 host-local-validation 而非 Reviewer PASS，原 TTL/精确 head/审批接续/队列检查保留，禁止 carryover。显式 start 仍走独立审查，不把本地验证凭证当独审；同进程已启动的独审不能被 validate 替换。原独立 Host 签发的 local_merge 凭证也可按原 TTL 发现复用。远端发布与高风险规则不变。

本入口仅覆盖确定性可证的低中风险子集，不把真正性能、缓存、路由、并发或 UI 行为变化降级为格式等价；这些仍需可信影响面测试执行证据及必要审查，未完成通用非阻断审计。未新增调度器、权限层、全局锁或账本。实际联合回归 `sess-94892-1969` 217 passed，`sess-94892-1977` 17 passed（重叠，含过期 pending 不复活和显式独审不替换），`sess-94892-1981` 1 passed（实际 Host 人工签发、真实队列 claim 与幂等）；changed Python Pyright/Ruff PASS。未部署，正式验收仍需最终候选独审、完整 R9、受管集成和实机验证。

### 5.7 Final R9 regression fixture alignment

Frozen candidate `73926d4761174fcb8815a7be4b174ffd734aab40`: independent merge review `subagent_db20dc4b170b` PASS (P0/P1=0), official R9 `job-bd196f654142472e9f86` durable exit 1, 18122 tests / 5 failures / 0 errors / 211 skipped. Original XML SHA256 `5e09b92a20ddb1fa9c611dbbd7abf18d52bf2363fcfc9ca29037111122912d4f`. Four failures in `test_dev_commit_flow.py` were caused by the disposable repository lacking `refs/heads/main`; the production wrapper correctly refused the stale or absent local base. The fifth was a legacy literal assertion in `test_review_obligation_contract.py` that did not reflect the approved batch-development rule. Fix the fixture and contract assertions only, preserving production code and all protected-action checks. Exercise aligned, absent and divergent remote tracking with the exact local main; refuse missing local main before and after Host consumption, with no commit or index change. Assert the Host-verified official R9 exception and continued protected-action, exact-candidate, independent-review and no-self-certification requirements.

Actual focused result `sess-94892-2055`: 147 passed in 46.94s, exit 0; Ruff and diff check PASS. No production code or gate script changed in this delta. Prior full-test FAIL and reviewer PASS remain evidence for their original exact candidate, not qualifications for a changed head. The final candidate still requires its own trusted delivery qualification. The original R9 XML also records review admission tests taking 345.024s and 334.646s; keep this performance observation separate from the five fixture/contract failures.
