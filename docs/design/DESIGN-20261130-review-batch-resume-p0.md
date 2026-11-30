# 大材料审查分批与断点接续（P0）

## 事实与边界

2026-11-30 Super-Agent V3.1 候选约 210K 字符。外层审查期限约 2628s，但底层单次流式总预算为 120s × 5 = 600s；GLM/DeepSeek 重试仍可能超时。第三次整树审查 PASS（`subagent_2499f1d547d3`），说明材料不是绝对不可处理。随后 R9 因 Vitest 缓存目录 EPERM 退出，非功能测试失败。现有 `_split_plan` 目标 320K、整量预检约 360K，联合消费仅支持 git_push。不能仅延长外层期限或把窄 scope PASS 当作整树资格。

## P0 实现顺序

1. **规划与覆盖。** 复用 Host 冻结段落解析和真实候选；按路径聚合 committed/working/untracked 段，确定性装箱。单流预算、实际 prompt wrapper、输入 cap 共同决定单批上限。`review_batch_plan.py` 仅提供纯规划/覆盖函数，不产生资格。超单文件/超批数明确拒绝，不截断、不静默丢路径。超大单文件的 hunk 分批须另行实现完整覆盖，不能以截断代替。
2. **接入现有 Host authority。** 在 `review_host_admission.py` 中扩展现有批元数据、状态与联合消费；full_test 计划必须由 Host 从全量冻结快照生成。单批 PASS 不进入普通 `_pending_scopes` / `_consume` 放行路径；绑定 kind、canonical command、worktree、base/ref、候选字节、批路径、policy digest、实际 reviewer 模型。完整计划与每批材料重算通过、全部 PASS、跨批接口一致性检查完成后，原子签发/消费整树 full_test 资格。现有单次小更新路径不变。git_push 的既有联合消费不降级。
3. **断点接续。** 接续 lane-db50c305 的可信 Host 凭证机制，不新建可自行写入的授权账本。持久化冻结计划、每批终态和已验证证据；UNAVAILABLE 仅重试该批，保留其他有效批。修改内容后重算受影响批与跨模块依赖；未变批仅在同一可信身份、策略和内容绑定下复用。历史日志或模型文字不是执行授权。跨重启恢复须通过可信 Host 验签、权限撤销/过期检查和候选重算。
4. **低成本预检。** 复用已有 R9 环境预检专项；正式 reviewer 前检查 Ruff/Pyright、实际执行环境中的 Node/Vitest cache、临时目录、Git fixture 权限。预检不替代完整 R9，不改变审查或沙箱权限。环境失败与候选失败分开；环境恢复且候选、命令、策略一致时复用可信审查证据，不重复审查。

## 初始预算与 P1

以单流 600s、现有 100 chars/s 估算、70% 利用率、2K wrapper 为示例，正文目标约 40K 字符。此为保守起点而非固定模型极限。后续依据实测 token/耗时和失败率调节；并发默认 2、受资源和模型限流约束，失败仅重试/拆分失败批。单批超时与外层总预算统一，保留无进展熔断。Web 显示计划、每批进度、真实终态和复用原因。

## 验收（必须全部满足才能上线）

- 小候选原路径不变；真实 210K 级候选自动规划且完整覆盖，不因 360K 阈值仍整量送审。
- 缺批、重复批、额外路径、超限、候选/命令/策略漂移、伪造或过期凭证均不能签发整树资格。
- 批次失败/超时/重启恢复只重做必要批；跨批依赖变更触发必要复审。
- full_test 和 git_push 联合消费保持原子性；并发消费只能成功一次。
- 同一执行环境预检能在 Reviewer 前发现 Vitest cache EPERM；修复环境后可信凭证可接续 R9。
- 实际 GLM/DeepSeek 210K 级材料压测，记录墙钟、调用次数、token、超时率与复用率；无实测前不承诺提速倍数。

当前规划/覆盖纯函数及定向测试已落盘，未接入生产 authority、未启用批量签发。核心文件与既有凭证专项重叠，先完成该 Lane 的收口/交接再接线，避免覆盖并行成果。

### WebUI 环境预检增量

实际 Super-Agent 会话 `83179e63-a587-4572-b471-aab9a38ce37e` 的事件日志 seq 20680 明确记录：`EPERM: mkdir .../data/.ci-test-home/vite-cache/vitest`，77 个错误、无测试执行。已有 Git fixture/锁预检专项未覆盖该路径。新增 `node scripts/r9_webui_preflight.mjs`，使用与 `ci_gate.sh`、`vite.config.ts` 一致的候选本地目录；真实创建、写入、重命名、读取并仅清理自身探针，检查已有 results.json 可写而不截断，拒绝符号链接。失败返回 78 和 `R9_WEBUI_ENV_UNAVAILABLE`，成功不产生 R9 资格。不得通过 chmod、重定向至其他工作区或关闭缓存来规避权限。

接线时须从同一受管执行上下文在正式 reviewer 前运行，并在 `ci_gate.sh` 内复查（权限可能变化）；不在当前隔离草稿中修改已有 Lane 正在编辑的脚本。六项定向回归通过；本连接器上下文真实运行一份 Vitest 测试（2/2 PASS），候选本地 results.json 实际生成。该结果不代表原 LFL 沙盒权限已恢复，必须在原受管执行上下文另行验证。

### 17:35 集成候选进展（尚未正式发布）

- 原凭证 Lane `lane-db50c305` 的属主在真实短 Run（17:24:34）确认停止写入、无活跃 job，11 文件暂存补丁完整。旧 `git_push` PASS 在 10:28:07 Web 重启后不再具有执行授权，完整 R9 未运行。原补丁在 `d11df14f` 上应用检查通过，已原样纳入本隔离候选；原工作树未改动。历史审查回执与可信 Host 合并恢复证据必须区分，不能把历史回执复活为执行资格。
- `git_push` 大材料入口已接入原联合消费协议：初始 42K 完整任务上限、36K 正文预算（实际测试发现 40K 正文 + wrapper 会超过 42K）。整量受理在可完整装箱时先返回确定性计划，不启动整量 reviewer；逐批必须命中 Host 计划并检查完整任务大小。旧超大单文件仍沿既有路径，不承诺其流式成功，后续实现 hunk 级完整覆盖。210K 真实 Git fixture（29 路径，模拟已核实 reviewer 回执）验证缺批拒绝、全批一次性联合消费、重复消费拒绝；旧大材料联合消费回归通过。未进行真实模型耗时基准。
- 环境预检接入 `r9_commit.sh` 的实际 PROBE 工作树执行链，失败不启动 ci_gate。保留 `ci_gate.sh` 原字节和既有官方 R9 test-only admission 的哈希绑定，避免修改 gate 反而触发重复审查。双 worktree 并行门禁包装器回归通过。正式 reviewer 前同一受管上下文的预检调度仍待接线。
- `full_test` 非官方命令的联合消费与跨批接口审查尚未实现；不把 git_push 批次授权扩张为 full_test 资格。跨重启可消费的独立 Reviewer 资格仍待可信 Host 签发/验签接线，原凭证专项仅有历史回执、在途去重及受签名保护的合并恢复证据。
- PR163 已在 main，旧 lane-71fea9e4 账本待受管对账；新集成 Lane 登记请求已通过原属主真实会话发出。登记、最终候选独审、完整 R9、Push、CI、合并、部署均未完成。

### 19:50 联合授权、可信接续和预检接线

- `lane-b2b3c700` 已正式登记，原 lane-db50c305 closed v4（保留原工作树），新 Lane 路径增补 v2。`full_test` 新增 `scope=joint`：按完整快照确定性装箱，最多六组、每组 18K 正文、每对 36K 正文 / 42K 完整任务上限。每对审查真实材料及跨组 API/状态/测试依赖，不另做单组重复审查；必须同一完整 SHA、命令、会话、策略的所有 pair index PASS 才原子消费。整量可装箱时自动返回计划；超大单路径/超组数仍不提供不完整计划，保留原整树审查路径。两两覆盖不等于任意多组联合语义证明；大于此界的候选仍需完整审查或另行设计，不声称 210K full_test 已可分批。原官方 R9 test-only 准入与普通窄 scope 行为保持。修复缓存 PASS 丢失 batch 身份及联合消费前策略重检，回执明确单批不授权。
- 可信跨重启复用：独立离线签发器新增 `issue-review-resume`，仅接受 operator 私有目录内经核实的原整树 PASS（非分批、非普通历史回执）；Host `review_admission(action=resume)` 先返回精确 request，operator 核实原证据并签发新进程 nonce 的 15 分钟一次性资格。绑定 parent/kind/target/candidate/policy，签名、可信目录/UID、Provider model、过期、撤销、重放均 fail closed。普通审计日志不恢复执行权限；旧合并恢复签名仍仅用于合并证据。跨重启不重复模型审查，但仍需要可信 operator 重新授权，不能自动复活已消费许可。原旧审查缺少整树范围等可信字段时不得自动复用。生产签发器需按既有受管安装/签名流程更新后才生效。
- 正式 reviewer 前预检：Registry 在 start/resume 前通过正常 execute_command 分发固定 SHA 的部署脚本，使用真实候选 cwd、正常 sandbox/预算/审批路径；非成功或无 probe marker 不启动 reviewer。候选脚本不在 Host 直接执行。实际 R9 包装器在隔离 PROBE 树再次执行预检（不同物理路径），预检不是 R9 PASS。当前 connector 文件系统探针通过；Registry 分发与失败阻断单测通过，生产受管上下文尚待部署实测。
- 远端 main 已推进至 PR177 merge 31b98c3b0；18 路径与该增量无重叠。最终候选需对齐最新 main、更新 Lane 基线、完成最终独审与完整 R9；此前的定向测试不冒充正式审查/R9。

### 20:59 R9 确定性架构阻塞修复（候选更新，未提交）

首轮最终独审 `subagent_b0897671d81f` 对旧候选 `bdc3b5be0625cee6ea32427ce39f8d22b6e880b27191cef8fa536704329075ba`（tree `120a805eae313ccf967fd5a22d3f0675f57fee37`）给出 `PASS`，P0=0/P1=0/P2=4，真实 `timeout_s=360`、523.51s。该 PASS 只对旧候选有效，仅作历史证据保留，不迁移到新候选。

随后完整 R9 `job-8c63ce23d3f54368af57`（`bash scripts/ci_gate.sh` @ `.worktrees/review-batch-p0-20261130`，未加 `--quick/--release`）以 exit=1 止步于 tier0，两项均为候选自身守卫失败，非环境：

1. `test_function_lines_ratchet_within_baseline`：候选新增行使四个函数超冻结基线——`_consume_joint_push_batches` 131→132、`_target` 169→179、`poll` 67→72、`start` 87→118。
2. `test_runtime_cycles_match_known`：新增运行时环 `registry ↔ review_host_admission ↔ runner`（`registry` 在 `_review_environment_precheck` 内 import `review_host_admission`，后者模块级 import `subagent.runner`，runner 再 import registry）。

修复在动作层，不重登记基线、不放宽守卫、不移动 import 位置：

- 环：`registry` 不再 import `review_host_admission`。新增 `HostReviewAdmission.preflight_args(arguments)` 把固定探测脚本选择暴露为已注入 authority 的能力，`registry` 经 `getattr` 取用。注入对象缺该能力时 fail-closed 返回 `[R9_WEBUI_ENV_UNAVAILABLE] … reviewer not started`，不复现"跳过探测直接启动 reviewer"的旧放行路径。新增用例 `test_authority_without_probe_capability_is_blocked_fail_closed` 实测该拦截。
- 行数：四处均为语义等价提取，锁、CAS、原子消费、审计与 fail-closed 分支逐字保留。`_consume_joint_push_batches` 把 `if not rows` 两分支折叠为单一条件表达式（130/131）；`_target` 把 `article_publish` 分支原样搬到模块级 `_article_publish_target`（167/169）；`poll` 把 PASS 回执视图搬到 `_granted_poll_receipt`，仍由调用方持 `_guard`（63/67）；`start` 把超单流/超预算拒绝块搬到 `_oversized_reviewer_refusal`，判定顺序与返回体不变（86/87）。基线文件与 `known_cycles` 均未改动。

定向验证：`test_arch_guards.py` 全 52 passed（含两项失败守卫）；`test_review_preflight_registry.py` 4 passed；`test_review_host_admission.py` + `test_review_host_wiring.py` 364 passed；`test_r9_webui_preflight.py` + `test_r9_parallel_gate.py` 22 passed/1 skipped；改动文件 ruff 全通过。这些只是本地定向回归，不构成审查资格或 R9 通过。

后续仍需：对本轮新候选取得新的独立审查 PASS（禁止复用 `subagent_b0897671d81f`），再跑一次完整原版 R9，全部通过后才受管提交、Push、CI 与保护合并 main。

### 22:39 R9 三项回归最小修复（v7 契约变更记录）

原版 R9 在候选 v6 上实测 3 条未登记 NEW-RED（worktree 稳定复现，`origin/main` 干净导出树同三条 3 passed，故为 lane 引入的回归）。按统筹裁决只改三项及必要测试/文档，不扩大范围：

1. **r9 预检链（测试侧，不改产品）**：`scripts/r9_commit.sh` 的 `node scripts/r9_webui_preflight.mjs && bash scripts/ci_gate.sh` 保持不变——预检是硬前置，不许降级。红因是 `test_dev_commit_flow` 的 fixture 只写 `ci_gate.sh` stub、没放预检脚本，`node` 短路导致 `ci_gate` 从未执行。修法：fixture **逐字节复制真实** `scripts/r9_webui_preflight.mjs`（它只探测检出树内 `data/`），并把 `R9_PROBE_ROOT` 指向 fixture 的 `tmp_path`，让 PROBE 检出留在用例沙盒内。新增两条用例：预检失败（`data` 被普通文件占位 → `UNSAFE_PATH`）时 `CI_CALLED` 不出现且不产生提交；生产脚本里 `&&` 链必须唯一存在且不得出现 `||` 降级。
2. **merge_queue 读侧 head 绑定（行为收窄）**：`check_verify_covers_base` 由 `(rhead or host_issued) and (not rhead or rhead != head)` 改为 `(host_issued and (not rhead or not head or rhead != head)) or (rhead and head and rhead != head)`。语义：Host 回执必须完整绑定 candidate（缺回执 head 或 entry 缺 head 一律 `verify_stale`）；legacy（非 Host）行只守 base 契约，entry 不带 head 照旧放行；双方都有值且不匹配仍判 `verify_stale`。base/lane/result/ttl 等既有检查一律保留。新增 `TestVerifyHeadBindingMatrix` 9 组矩阵（5 组 Host、4 组 legacy）覆盖放行与拒绝两侧。
3. **join 语义（保留，测试对齐契约）**：`_find_running_review` 的同 owner / 完整 request digest / 有效 policy digest / `running` / 未 grant / 未消费 / deadline 未过 七项限制原样保留，未放宽。`test_real_engine_refresh_config_hot_updates_reviewer_without_restart` 按新契约改写：无效配置不改变有效策略 → 第二次 start **合并**到在途审查（同一 child、`joined_existing_review=True`、`runner.models` 仍 1 条）；有效策略变化 → 必须新 child（digest 变化不可 join），旧策略下的审查即使跑完也 DENIED `review_policy_changed`；撤销仍 fail closed。跨 owner / 跨候选 / 跨 scope / 跨策略的 join 回归沿用既有用例，未删除覆盖。

以上为契约变更，旧 PASS 不迁移，v6 的冻结指纹与审查结论随之作废。

