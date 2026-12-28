# LFL 自主执行到交付（lfl-flow/auto-delivery）与 Super-Agent 推进优化——需求实现设计书 v1.0

- 文档类型：design（需求 → 实现 → 验收）
- 日期：2026-12-27（Asia/Shanghai）
- 状态：**已实施（2026-12-27，见下方「实施状态」）；最终审查/合并/部署结果以对应回执为准**
- 目标仓库：本工作区仓库（基线 `main@ad7b5cb8878261527d3ea50dbb425ba1505e6e50`，2026-12-27 22:15 +08:00；当次观测工作树无已修改跟踪文件、240 个未跟踪文件）
- 输入材料：`lfl-flow-1.0.1.zip`（`plugin.json` + `mcp.json` + `skills/auto-delivery/SKILL.md`）；用户 2026-12-27 的自主交付要求
- 关联规则：RULE-AI-01（事实/完成诚实）、RULE-AI-20（有界推进与 Goal）、RULE-AI-23（授权来源）、RULE-AI-25（委派上下文）、RULE-AI-27（任务理解）、RULE-AI-28（风险分级审查）、RULE-AI-34（分支合并闸）、RULE-AI-35（护栏负测）、RULE-AI-38（最终回复）、RULE-AI-39（自主交付授权与闭环推进）
- 关联设计：`docs/design/DESIGN-20261125-super-agent-nonblocking-router-v1.0.md`、`docs/design/DESIGN-20261126-super-agent-web-product-v2.0.md`、`docs/design/DESIGN-20261202-local-first-delivery-task-center-v4.1.md`
- 命名约定：本文原标为“提案”的工具名/字段名/模块名（`autonomy_authorize`、`delivery_closure_check`、`decision`、`delivery_authorization`）已在本次实现落地；具体以当前代码与回执为准。

### 实施状态（2026-12-27）

已按 P0/P1/P2 范围实现并新增定向单测：

- `skills/auto-delivery/SKILL.md` + `skills/.manifest.json`；`docs/ai_rules.md` 新增 RULE-AI-39 并修订 RULE-AI-20(5)/23。
- `checkpoint_goal(decision=…)`（`goal.py` / `tools_goal.py`）。
- 只读 `delivery_closure_check`（`tools_closure.py` / `registry_closure.py` / `corrections.py`）。
- 交付授权包账本与 Web 审批/撤销：`core/delivery_authorization.py`、`autonomy_authorize`、`autonomy_status`、`/api/v1/chat/delivery-authorization`、`AutonomyStatus` UI。
- 门禁适配：终端额外可写根与 host_access 自动 single-use grant；desktop 写开关+app 白名单；browser 上传根+origin；merge verify_ref 自动签发（仅有效 envelope + 原独立审查/Host 绑定链）；计划自动确认 helper。
- 已测：新增 5 个单测文件 + goal decision 单测共 47 passed；相关回归 autonomy/goal/desktop/browser/escalation/host-grant/host-verify/merge-queue/plan-dispatch 通过；webui `autonomy-status` 5 tests + typecheck 通过。

尚未在本文件声称已完成的事项：完整真实端到端自主任务验收（含真实 Host Reviewer+merge 自动签发与重启后活体验证）、CLI 交互审批入口、WebUI 生产构建/部署重启结果、独立审查与完整 R9 的最终回执——以收口阶段的真实工具回执为准。

## 0. 结论摘要

1. **目标形态**：用户只下一次最终目标并做一次授权，LFL 跨 Run 自主推进到最终交付；常规决策不再等用户；确需人工判断时，先由 LFL 给出最优建议与理由，能继续就按最优建议继续，不能继续时只请求最小人工动作；交付前完成闭环验证与副作用评估，处理完再向用户汇报；本地 main 合并与重启自动完成，**push 前必须单独请示**。
2. **三层职责分离**：`skill` 负责行为编排与决策纪律；`program` 负责授权有效性、门禁、审计、续跑、证据门与闭环聚合；`host/用户` 负责一次性授权批准与不可自动化边界。任何权限都不靠 skill 文案“自我宣称”。
3. **一次授权 = 两份绑定记录**：
   - 复用现有 `autonomy_grant`（Autonomous Mandate，跨 Run 接续预算与自动收口）；
   - 新增宿主签发的“交付授权包”（Delivery Authorization Envelope，简称授权包/DAE），承载终端、宿主文件、电脑操控、浏览器与本地合并/重启等能力范围。
   - 授权包只能由宿主人工审批通道批准，模型只能**申请**与**读取**，不能自签、扩权、续期或跨 Goal/会话复用；一张 Web 审批卡一次批准，绑定 `session+goal+generation+mandate`，带期限、可撤销、逐动作审计。
4. **硬边界不动**：E6 灾难命令硬阻断、宿主 `EXEC_MODE`、敏感 app/隐私、`publish/payment` 的 `review_required`、密码/验证码/账号安全、独立审查（RULE-AI-28）、分支合并闸（RULE-AI-34）、push 均不因授权包而消失；授权包只在明确范围内替代“逐动作人工确认”，不替代安全分类器与独立审查。
5. **决策协议**：常规选择 LFL 直接取最优并执行；重要选择把“问题/选项/所选/理由/可逆性/证据”作为可选 `decision` 对象记录到 Goal checkpoint；只有授权外、不可逆外部影响、缺关键私有信息、安全/审查硬边界才暂停，并按“最优建议 + 理由 + 最小人工动作”汇报。
6. **收口闭环**：新增只读 `delivery_closure_check` 工具，聚合 Goal/Task 证据门、工作树与临时文件、后台 job/subagent、副作用登记、服务状态、授权包状态；有 `fail` 先修复再重验，`unknown` 不得当 `pass`；通过后才定稿并交付。最终回复必须给出副作用评估与残余风险。
7. **Super-Agent 模式**：按任务规模在单 Agent、进程内子代理/工作流并行、任务中心计划之间选择；只并行互不冲突的写域与只读验证任务；父级收齐全部子结果再收口；任务中心计划在有效 mandate+envelope 下可自动确认，其他校验与聚合门不变（不新增调度器、不新增第二账本）。
8. **本地交付与 push**：冻结候选 → 独立合并审查 → 本地 main 合并 → `service_control` 发布/重启 → 活体验证 → closure check → 最终回复并请示是否 push（附 LFL 建议与理由）。push 永不进入授权包。

---

## 1. 用户诉求与可验收需求

### 1.1 原始诉求拆分

> 通过拷问进一步优化和修改完善 lfl-flow/auto-delivery 自主执行到交付 skill 以及相应的程序、规等，提高完全自主推进能力；如需要授权尽量一次授权，后续不需要人工确认决策；授权范围包括终端、电脑操控、浏览器操控等；出现需要人工决策判断的，采取 LFL 给出最优建议和理由，然后按最优建议继续推进，直到任务最终完成交付；自主推进考虑如果采用 Super-Agent 推进模式可以提高效率节省时间的，可以进一步配合优化 Super-Agent；最终交互要实现闭环验证，是否还有副作用评估并解决再交互；最后没什么问题，如需并 main 的并 main 和重启生效，请示是否 push；先不急着开发，先给出需求实现设计书 MD。

### 1.2 验收需求（R 表）

| 编号 | 需求 | 可验收断言 |
|---|---|---|
| R1 | 一次授权覆盖所需能力 | 用户在 Web 或 CLI 对一张授权卡批准一次后，生成与 Goal/session/generation/mandate 绑定的活动授权包；后续终端宿主文件、电脑操控、浏览器上传/范围、本地合并与重启在范围内执行，不再出现同类逐动作人工审批 |
| R2 | 后续不需人工确认常规决策 | 授权范围内的常规/重要选择不产生 `waiting`、不要求用户再发“继续/同意”；动作回执与审计可追溯授权包 ID |
| R3 | 人工决策点先给最优建议 | 需要人工判断时，LFL 先记录并展示“最优建议 + 理由 + 备选/风险 + 最小人工动作”；在授权范围内按最优建议直接继续，不空等 |
| R4 | 跨 Run 自主推进到交付 | 某个 Run 结束时 Goal 未收口且授权有效，程序按现有机制自动接续新 Run（不重放已结算工具、不刷新预算）；预算/无进展熔断仍生效；不因阶段收口提前写 Goal complete |
| R5 | 可用 Super-Agent 提效 | 技能按判定标准选择并行/编排模式；并行任务写域互斥或只读；父级收齐全部子结果后才收口；不出现重复副作用 |
| R6 | 闭环验证与副作用评估后再交互 | 最终回复前调用闭环检查：验收证据、未完成任务、工作树/临时文件、后台作业/子代理、副作用登记、服务状态、授权状态；`fail` 修复后重验，`unknown` 不当通过；最终回复附副作用评估与残余项 |
| R7 | 本地 main 合并、重启生效，push 先请示 | 满足合并条件时自动完成独立审查、本地 main 合并、受管发布/重启与活体验证；push 不在授权包内，最终由 LFL 给出建议与理由并请示用户；未得到用户明确同意前不 push |
| R8 | skill、程序、规则一起落地 | 仓库原生技能目录有 `auto-delivery` 且清单校验通过；新增/修订规则可被规则系统正常解析；程序门禁有应拦负测；不把“改文案”当作“权限已生效” |

### 1.3 非目标与边界

- **不是**无界内置循环或新的常驻守护进程：延续现有按 Run 接续、预算上限、无进展熔断与用户可撤销。
- **不是**绕过 RULE-AI-28/34/35 的通用提权器：独立审查、完整 R9、合并闸与 push 闸都不减弱。
- **不自动**处理密码/验证码/身份认证、支付、账号安全设置、敏感 app（密码管理器/Keychain/登录窗口等）、E6 灾难性命令、`publish/payment` 类 `review_required` 目标。
- **不代替**用户确认 push，不自动向远端推送；不自动创建/发布外部内容，除非属于已明确授权并有对应宿主闸的范围。
- **不新建**调度器、Goal/Task 第二账本、第二审批引擎或第二套副作用登记；复用现有 `GoalStore`、`TaskStore`、Autonomy Mandate 账本、`SideEffectRegistry` 与 `service_control`；授权包使用独立签名账本 `delivery_authorizations.json` 与 `/api/v1/chat/delivery-authorization` 审批路由。
- **不改变**用户其他会话/其他 Goal 的授权、状态与数据；不跨 workspace 复用授权。

---

## 2. 现状核实（只列会改变设计的点）

| # | 事实（当前代码/文档） | 位置 | 对本设计的影响 |
|---|---|---|---|
| 1 | 仓库当前 44 个 skill，无 `auto-delivery`；技能加载扫描 `skills/*/SKILL.md`，并用 `skills/.manifest.json` 的整树摘要做完整性基线 | `skills/`、`src/llm_loop/skills/loader.py` | 需新增 `skills/auto-delivery/SKILL.md` 并更新 manifest；插件 zip 只能作为发行包装，不能成为第二真值源 |
| 2 | 现有 `autonomy_grant` 仅登记跨 Run 自主授权：只能当前真人 ingress 的会话 Run 签发；上限 `max_runs≤200`、`max_rounds_per_run≤500`、`expires_in_days≤90`；默认 20/200/30 天；无进展阈值 2；Goal 任务图收口且终局证据门通过时由引擎自动写 complete | `src/llm_loop/introspection/tools_autonomy.py`、`core/autonomy_mandate.py`、`core/autonomy_ledger.py`、`core/loop/engine.py` | 保留为“接续预算”，不把它直接扩成“危险能力授权”；新增授权包与它绑定 |
| 3 | `autonomy_status` 只返回 mandate 事实；`autonomy_revoke` 明确模型不可调用，只能 Web 用户撤销；后台/委派/子代理不能签 `autonomy_grant` | 同上、`web/routes.py` | 授权包同样坚持“模型只能申请、宿主人工批准、Web 可撤销”；状态工具需返回授权包摘要 |
| 4 | 桌面操控写能力由宿主总开关 `LFL_DESKTOP_OPERATE_ENABLED`（默认关，需重启生效）与 `EXEC_MODE=blocked/readonly` 双重限制；另有 `dry_run` 确认令牌、不可逆单步、`review_required` 拒绝、`user_present` 保护（HID idle<60s 拒 mutate） | `src/llm_loop/config.py:957`、`tools/builtin/desktop_operate.py`、`desktop/models.py` | 授权包 `desktop.write` 只替代“会话级写开关”；不取消 `EXEC_MODE`、`user_present`、敏感 app 与 `review_required` |
| 5 | 终端沙箱仅允许写工作区与缓存目录；E6 灾难硬阻断走 `escalation_request` → Web 人工审批 → 一次性令牌；工作区外文件走 `host_access_request` → Web 已登录会话人工批准 → 单次绑定 grant；`requires_human_approval` 工具经宿主审批回调逐次批准（当前仅 `job_abandon`） | `tools/builtin/execute_command.py`、`tools/escalation.py`、`tools/builtin/host_access.py`、`tools/registry.py:1466` | 授权包仅覆盖“显式路径根/宿主文件访问”的重复人工确认；E6 与 `EXEC_MODE` 仍人工/宿主控制 |
| 6 | 浏览器操控当前没有逐动作人工审批；上传路径受宿主配置 `LFL_BROWSER_UPLOAD_ALLOW_ROOTS` 限制（默认工作区）；没有登录/支付分类闸 | `src/llm_loop/browser/action.py`、`tools/builtin/browser_semantic_operation.py` | 授权包为浏览器增加可选 origin 约束与上传根扩展；不新造普通点击确认；登录/验证码/支付仍为人工边界 |
| 7 | 合并 main：`merge-review-gate` 要求独立 Reviewer、Host 冻结 base/head、`verify_receipt_request` 由**已登录 Web 浏览器人工批准**后 Host 签发 verify_ref、merge queue 四项机检；RULE-AI-34 规定分支收口必经合并审查 | `skills/merge-review-gate/SKILL.md`、RULE-AI-34 | 要实现“并 main 自主”，授权包只可替代“人工点击 verify_ref”这一步，必须保留独立 Reviewer PASS 与 Host 精确 SHA 复核；否则仍走人工批准 |
| 8 | push 走 `review_admission(git_push)` 独立审查、`.githooks/pre-push` 与人工授权/门禁；用户本次明确要求“请示是否 push” | `tools/review_host_admission.py`、RULE-AI-28、本设计 §1.2 R7 | push 明确排除在授权包能力枚举之外；最终必须单独请示 |
| 9 | 收口证据门存在于 `goal_gates.py` / `task_evidence.py`；副作用登记 `SideEffectRegistry` 已可登记会话外部副作用（可回收/不可自动回收，确认只走人工）；`service_control` 有 status/restart；尚无统一“交付闭环检查”聚合面 | `goal_gates.py`、`core/loop/side_effects.py`、`tools/builtin/service_control.py` | 复用现有事实，新增只读聚合工具，不建第二账本 |
| 10 | Super-Agent：`short_router.py` 为无工具、有界规划（`MAX_TASKS=8`、`MAX_SESSIONS=8`、总预算默认 45s、硬上限 120s）；`plan_dispatch.py` 是“人类确认后的 DAG 派发”；子代理/工作流工具已有 `spawn_subagent`、`workflow_run`、`subagent_result` 等；子代理 runner 在正常 final 时会取消仍在运行的副作用子代理 | `web/short_router.py`、`web/plan_dispatch.py`、`subagent/runner.py` | 技能可直接用现有并行工具；任务中心计划自动确认属增量项；父级必须先收齐子结果，不要依赖 final 取消当成功 |
| 11 | 规则现状：RULE-AI-20(5) 要求“成本/方向选择/安全审批边界需要用户决策时暂停”；RULE-AI-23 规定短回复只绑定最近交互、历史提议不得自我授权；RULE-AI-28/34/35 分别是审查、合并闸与护栏负测 | `docs/ai_rules.md` | 必须新增自主交付规则并做定向修订，否则 skill 与现有规则冲突 |
| 12 | 已有经验：阶段 Goal 提前 complete 会结算自主授权，导致后续阶段没有跨 Run 接续 | `data/methods/milestone-goal-complete-settles-mandate-rebind-remaining-scope-f08b7419f105/METHOD.md` | 多阶段自主交付只保留一个总 Goal，阶段只用 Task 标 done；禁止中途 `update_goal(complete)` |

---

## 3. 差距矩阵

| 编号 | 差距 | 现状 | 目标落点 |
|---|---|---|---|
| G1 | `auto-delivery` skill 不在仓库内 | 仅有外部 zip 1.0.1；仓库不可加载/不参与完整性清单 | `skills/auto-delivery/SKILL.md` + manifest；zip 作为可选发行包装 |
| G2 | 无“一次授权”能力范围记录 | `autonomy_grant` 只有续跑预算；桌面/终端/文件仍逐次人工 | 新增宿主签发的交付授权包 + 审批卡 + 撤销 + 审计 |
| G3 | 决策点默认暂停与“最优建议后继续”冲突 | RULE-AI-20(5) 要求边界暂停；skill 只说“不要等用户重复发送按建议执行” | 三类决策协议 + checkpoint decision 记录 + 规则修订 |
| G4 | 缺少统一交付闭环检查 | 只有任务/Goal 证据门与副作用登记，没有“最终交互前聚合检查+处理后再验” | 新增只读 `delivery_closure_check` + skill 收口协议 |
| G5 | Super-Agent 模式未被 skill 使用/选择 | 技能没有模式选择；任务中心计划需人确认 | skill 模式选择规则 + 复用现有并行工具 + 授权下计划自动确认（P2） |
| G6 | 本地 main 合并仍需人工点击 verify_ref | “并 main 自主”在现有合并闸下无法全自动 | 授权包 `local_integration.merge_to_main` 限定条件下自动签发 verify_ref（保留独立审查/Host 校验） |
| G7 | 规则未覆盖一次授权与闭环 | RULE-AI-20/23 与用户新要求有张力 | 新增 RULE-AI-39；修订 20(5)/23 边界；28/34/35 不削弱 |
| G8 | 授权与决策不可见 | `autonomy_status` 只看 mandate；用户看不到授权范围/决策理由 | `autonomy_status`/Web 自主运行栏展示授权包与决策 checkpoint 摘要 |

---

## 4. 反向拷问与裁决（设计前）

| # | 拷问 | 裁决与理由 |
|---|---|---|
| Q1 | “一次授权”是否等于永久全权或对以后所有任务生效？ | **否**。授权包只绑定本次 `session+goal+generation+mandate`，有到期时间、可撤销、不可跨 Goal/会话/workspace 复用；新 Goal 或新代次必须重新申请。默认排除 push、外部发布、支付、凭证、敏感 app、E6 硬阻断。 |
| Q2 | 模型能不能自己发一次授权？ | **不能**。`autonomy_grant` 仍只登记“续跑”；能力授权包只能由宿主审批通道（当前为 Web 已登录会话点击）批准。模型只能调用申请工具生成待批卡；后台/委派/子代理不能申请或批准。 |
| Q3 | 为什么不直接把 capability 字段塞进 `autonomy_grant`？ | 两者生命周期和风险不同：mandate 是“允许自动接续”的调度授权，授权包是“允许某类高危动作免逐次确认”的能力授权；混在一起会让续跑预算的刷新/重建意外扩大权限。两份记录通过 `mandate_id+goal_id+generation` 绑定，并在 `autonomy_status` 统一展示。 |
| Q4 | 只改 skill 提示词是否足够？ | **不够，也不允许**。权限门必须在程序里判定；授权包、门禁适配、closure check 都要有应拦负测（RULE-AI-35）。skill 只负责选择正确路径与记录决策。 |
| Q5 | 什么算“需要人工决策”？会不会变成另一个等用户的口子？ | 分三类：常规（自动选最优，不记录或轻量记录）、重要（自动选最优并写 `decision` checkpoint）、边界（授权外/不可逆外部影响/缺关键私有信息/审查或安全边界）。只有第三类暂停，并必须带“最优建议+理由+最小人工动作”；前两类不得产生等待。 |
| Q6 | 授权包会不会绕过现有安全门？ | **不会**。优先级固定：宿主硬安全开关（`EXEC_MODE`、敏感 app 隐私拒绝、`review_required` 等）与不可自动化边界 > 授权包 > 模型判断。唯一显式例外：`LFL_DESKTOP_OPERATE_ENABLED` 为会话级写开关，按 RULE-AI-39 有效授权包 `desktop.write` 可在会话内替代它（§5.2.3）；`EXEC_MODE`、隐私、`user_present`、dry_run 令牌与审计仍不可覆盖。授权包只替代“范围内逐动作人工确认”，不替代审查、分类器、dry_run 绑定、审计与 `review_required`。 |
| Q7 | 电脑操控时用户正在用电脑怎么办？ | 保留 `user_present` 保护：HID idle<60s 默认拒绝 mutate。授权包不附带模型可填的 force 凭据；优先走非 UI 路径，其次等待/记录阻塞。若宿主运维预置一次性 force 凭据，是否允许该授权包使用需在实现时单独评审，不默认启用。 |
| Q8 | 自动批准终端提权是否危险？ | 授权包**不**自动批准 E6 灾难硬阻断，也不覆盖 `EXEC_MODE`。只允许两类原本要人工点击的琐碎确认自动通过：显式列出的沙盒外读写根，以及这些根内的 `host_access_request`（仍保持单次、精确命令/路径/版本绑定）。其余仍走人工 `escalation_request`。 |
| Q9 | 自动签发 merge verify_ref 是否破坏 RULE-AI-34？ | **前提是独立审查与 Host 校验原样保留**：必须有独立 Reviewer 对冻结 lane/base/head 的真实 PASS、Host 重新核对 SHA/树/路径/队列，授权包只替代“已登录浏览器点击批准”这一人工确认。该改动属于授权/门禁变更，必须高风险独审 + 完整 R9 + 负测；未实现/未生效前仍走人工批准，skill 只报告“已就绪，待批准”并附建议。 |
| Q10 | Super-Agent 并行会不会更容易重复副作用？ | 用硬规则约束：只并行只读任务或写域互斥任务；代码写任务先登记 lane/worktree，一个路径只有一个 writer；父级收齐所有 child 终态并把关证据；不得在子代理仍运行时 final；closure check 查未结算子代理/作业；失败按现有恢复机制对账，不盲重放。 |
| Q11 | 闭环验证是不是模型自说自话？ | 不是单靠模型文字：`delivery_closure_check` 从 Goal/Task/证据验证器/git/副作用登记/服务状态/授权账本读取机械事实并返回逐项状态与证据引用；`unknown` 不当 `pass`。代码类交付仍走独立审查。模型负责解决 fail 并重验。 |
| Q12 | 中断、压缩、重启后授权会不会丢/被重放？ | 授权与 mandate 都是 durable 记录；Goal checkpoint 保存决策与下一步；恢复后先核当前状态再继续，不重放已结算工具。授权包绑定代次；过期/撤销/代次不符一律 fail-closed。重启可能中断当前 Run，靠 checkpoint+mandate 恢复并验证活体版本。 |
| Q13 | 多阶段任务会不会中途 Goal complete 把授权结算掉？ | 会（已有实证经验）。所以 skill 规定：一个总 Goal 覆盖完整交付，阶段成果只写 Task done/checkpoint；只有全部验收+closure check 后才完成 Goal。 |
| Q14 | 用户不点授权卡或拒绝怎么办？ | 不阻塞其他可在默认权限内推进的工作；需要授权的动作停在边界并记录建议；同一范围被拒后不自动重发申请，不自动重签。最终报告明确缺什么权限和最小人工动作。 |
| Q15 | 为什么 push 不也做成一次授权？ | 用户明确要求“请示是否 push”，且 push 是不可逆外部影响；将 push 设为授权包的硬排除项，最终由 LFL 给出建议与理由后请示，用户明确同意才走现有 push 审查与闸。 |
| Q16 | 与现有规则冲突怎么处理？ | 不覆盖 RULE-AI-28/34/35；新增 RULE-AI-39 并在 RULE-AI-20(5)、23 补“有效授权包范围内的例行选择不暂停、短回复不扩大授权”的边界；规则修改与门禁实现同批受审、以实测负测为准。 |

---
## 5. 目标设计

### 5.1 总体结构与职责

```text
用户（一次目标 + 一次授权卡）
        │
        ▼
Host 审批/账本：autonomy_mandate（续跑）+ delivery_authorization（能力授权包）
        │                         ▲
        │  只读 resolver          │ 宿主写入；Web/CLI 人工批准；可撤销
        ▼                         │
Program 门禁：终端 / 桌面 / 浏览器 / 合并 verify_ref / 服务重启
        ▲                         │
        │ 审计/证据               │
Skill auto-delivery（模型行为编排）
        ├─ Goal / Task 图（单一真值源）
        ├─ 决策记录（checkpoint.decision）
        ├─ Super-Agent 模式选择（子代理/工作流/任务中心）
        └─ delivery_closure_check（只读聚合）→ 修复 → 重验 → 最终交互
```

| 层 | 负责 | 不负责 |
|---|---|---|
| Skill（模型） | 理解意图、建 Goal/Task、选择模式、申请授权、做决策并记录理由、组织执行与收集子结果、调用 closure check、修复与汇报 | 不能自授权限、不能改门禁、不能伪造证据、不能绕过审查 |
| Program（宿主进程） | 执行 mandate/envelope 的机械判定、逐动作审计、门禁适配、续跑调度、证据门与闭环聚合、撤销/过期 fail-closed | 不替模型做语义决策；不替用户批准授权 |
| Host/用户 | 一次授权批准/拒绝、硬边界的人工动作、push 确认、宿主安全开关配置 | 不被要求重复回答授权内常规决策 |

**启动/推进顺序（标准流）**：

1. 用户目标清晰且明确要求自主交付 → skill 先核 `get_goal`/`task_frontier(full=true)`；确无活动 Goal 才 `create_goal`（写出交付物、验收、范围、排除项）。
2. 需要跨 Run → 在本次真人输入 Run 内调用 `autonomy_grant`（现有工具，绑定当前 Goal）。
3. 任务需要终端宿主文件/桌面写/浏览器范围/本地合并重启 → 调用授权申请工具（提案名 `autonomy_authorize`，仅请求不生效），用户在**一张审批卡**上批准一次；无需授权的任务不申请、不打扰用户。
4. 按 §5.3 决策协议执行；需要时按 §5.6 选 Super-Agent 模式；Task 逐个 `in_progress→done` 并附验证证据；阶段成果只写 Task/checkpoint，不写 Goal complete。
5. Run 结束而 Goal 未收口 → 现有 continuation 机制自动续跑；不重复审批、不重置预算。
6. 交付前冻结候选 → 独立合并审查 → 本地 main 合并 → 发布/重启 → 活体验证 → `delivery_closure_check` → 修复/重验 → 最终回复并请示 push（§5.8）。

### 5.2 一次授权：Autonomy Mandate 与交付授权包

#### 5.2.1 两份记录的关系

| 记录 | 用途 | 签发者 | 失效条件 |
|---|---|---|---|
| Autonomous Mandate（现有 `autonomy_grant`） | 允许 Run 结束后自动接续、预算与熔断、Goal 收口时自动写 complete | 当前真人 ingress 的会话 Run 可登记（模型调用，宿主按 ingress 记账） | 预算耗尽、无进展熔断、到期、Goal 完成/撤销、非活动 |
| Delivery Authorization Envelope（本次新增，简称授权包/DAE） | 允许指定能力在 Goal 内免逐动作人工确认 | **只能**宿主人工审批：当前为 Web 已登录会话点击；CLI 交互审批尚未实现；模型只申请 | 授权包到期、Web 撤销、mandate 失效、Goal generation 变更、目标/会话不匹配、消费用尽（可选） |

绑定键：`envelope.goal_id == mandate.goal_id == current_goal.id`；`envelope.goal_generation == current_goal.generation`；`envelope.session_id == current_session_id`；`envelope.mandate_id == active_mandate.mandate_id`。任一不匹配即视为无效（fail-closed）。

#### 5.2.2 授权包数据结构（提案）

```json
{
  "schema": "lfl.delivery_authorization/v1",
  "envelope_id": "AUTH-20261227-xxxx",
  "mandate_id": "MANDATE-...",
  "session_id": "sess-...",
  "goal_id": "GOAL-...",
  "goal_generation": "...",
  "capabilities": {
    "terminal": {
      "extra_write_roots": ["/abs/path/allowed"],
      "host_files": [{"path": "/abs/path/file", "mode": "read"}]
    },
    "desktop": {"write": true, "apps": ["com.apple.finder", "com.google.Chrome"]},
    "browser": {"upload_roots": ["/abs/path/allowed"], "origins": ["https://example.com"]},
    "local_integration": {"merge_to_main": true, "restart_services": ["web"]},
    "super_agent": {"auto_confirm_plan": true}
  },
  "excludes": ["git_push", "external_publish", "payment", "credentials", "sensitive_apps", "e6_catastrophic"],
  "expires_at": "2027-01-26T22:00:00+08:00",
  "max_uses": {"local_integration.merge_to_main": 1},
  "status": "requested | active | revoked | expired | invalidated | exhausted",
  "approval": {
    "request_id": "ESC-...",
    "channel": "web | cli",
    "human": true,
    "approved_at": "...",
    "canonical_sha256": "..."
  }
}
```

- 所有路径使用 `realpath` 后匹配，拒绝 `..`/symlink 逃逸；`excludes` 是硬编码最小集合，不可被请求方覆盖。
- `capabilities` 是**请求/批准**的完整清单，批准后修改任一字段都需要重新审批；模型不得用工具参数修改已批准记录。
- `max_uses` 可选：如本地合并每次 Goal 代次最多 1 次；没有用完也不自动续期。

#### 5.2.3 能力类别与边界

| 能力键（提案） | 解锁/改变什么 | 对应现有门 | 明确不解锁（硬边界） |
|---|---|---|---|
| `terminal.extra_roots` | 当前会话的 `execute_command` 沙盒增加显式读写根 | 沙盒路径限制 | 宿主 `EXEC_MODE`；E6 灾难硬阻断；凭证/密钥路径 |
| `terminal.host_files` | 显式列出的宿主文件/目录内，`host_access_request` 可自动签发同构单次 grant，不需 Web 逐次点击 | `host_access_request` 人工批准 | 根外路径仍需人工；命令/路径/版本绑定、单次消费不变 |
| 终端提权（不在包内） | 无 | `escalation_request`（E6） | **永远**走 Web 人工审批；授权包不能自动批准 |
| `desktop.write` | 会话内 `desktop_operate` 真实投递可不受全局 `LFL_DESKTOP_OPERATE_ENABLED` 关闭影响 | `writes_disabled` 会话级替代 | `EXEC_MODE=blocked/readonly`；指纹/`dry_run` 令牌；不可逆单步；敏感 app `privacy_blocked`；`review_required`（发布/提交/支付）；`user_present`；app 必须命中批准白名单 |
| `browser.upload_roots` / `browser.origins` | 扩宽本次会话上传允许根；如填 origins，则限制浏览器导航/动作 origin 白名单 | `LFL_BROWSER_UPLOAD_ALLOW_ROOTS` 宿主配置；origin 检查为新增会话闸 | 登录/密码/2FA/验证码；支付/账号安全；不可逆发布（仍按现有审查/人工边界）；origin 外页面拒绝 |
| `local_integration.merge_to_main` | 在独立 Reviewer PASS + Host 精确 SHA/树/路径/队列复核通过后，Host 可自动签发该候选的 `verify_ref`，不再等 Web 点击 | `verify_receipt_request` 人工批准 | 独立 Reviewer；Host 冻结与复核；merge queue 四项机检；main 保护；base/head 变化后旧凭证失效 |
| `local_integration.restart_services` | 记录允许在本地集成后执行的服务重启；若现有 `service_control` 门存在人工项则以其为授权依据 | `service_control` publish/restart 既有 CAS/generation/健康检查 | generation 冲突处理、干净树/产物 hash、运行身份校验、重启后活体验证；不自动回滚未验证版本 |
| `super_agent.auto_confirm_plan` | 有效 mandate + 本授权包下，任务中心计划可免人工确认，仍走同一 `validate_plan`/`confirm_plan` | `plan_dispatch` 人工确认 | 计划结构校验、目标 session 白名单、scope token、依赖/验收非空；不新建调度器 |
| `git_push`（永不入包） | 无 | push 审查 + 闸 | 最终请示用户；用户明确同意后才走现有 `review_admission(git_push)` 等流程 |

#### 5.2.4 审批、消费、撤销（程序契约）

1. **申请**：新增提案工具 `autonomy_authorize(action="request", goal_id?, capabilities, reason, expires_in_days?)`。只允许当前会话有活动 mandate 的顶层 Run 调用；子代理/委派/后台拒绝。工具只写入待批请求并返回 `request_id` 与“待用户批准”，**不产生任何生效权限**。
2. **审批**：使用独立签名账本 `delivery_authorizations.json` 与 `/api/v1/chat/delivery-authorization` 审批路由；记录待批能力清单的 canonical JSON 哈希（`capabilities_sha256`），批准时客户端携带该哈希由存储层复核。Web 端在已登录会话展示完整能力/边界/期限/排除项后批准一次（CLI 交互审批尚未实现）；批准后 Host 才写入授权包账本（宿主可写、模型只读），并记录 `approval` 证据；拒绝则记 denied，不生成 envelope。
3. **消费**：门禁只通过宿主 resolver 读取当前活动 envelope；每次消费在既有审计日志追加 `envelope_id`、能力键、动作摘要、结果；回执摘要显示 `authorization=envelope:<id>`（不泄露正文/密钥）。
4. **撤销/失效**：Web “自主运行”栏新增授权包展示与撤销（与 mandate 撤销在同一处；撤销 mandate 自动连带失效 envelope）。**每次真实投递前重新校验**（尤其是 desktop apply、host_access grant 消费、merge verify 签发），不能只在 dry_run 时校验。过期/撤销/代次或会话不符即拒，回执给最小修复指引；模型不得自动重签或重发同一申请。
5. **可见性**：`autonomy_status` 返回 mandate + envelope 摘要（状态、能力摘要、到期、待批 request_id、已用次数）；无授权时如实为空。模型不得把“工具缺失/账本不可读”当作默认放行。

### 5.3 决策协议：LFL 最优建议 → 继续推进

#### 5.3.1 三类决策

| 类型 | 判定 | 行为 | 记录 |
|---|---|---|---|
| 常规决策 | 授权范围内、可逆、低影响（命名、顺序、普通实现选择、测试取舍） | LFL 直接选最优执行，不问用户 | 不强制记录（不制造 checkpoint 噪音） |
| 重要决策 | 授权范围内、影响交付/架构/成本/回滚性，但仍可逆或有清晰恢复路径 | LFL 选最优并立即执行；不等待 | 必须写 `checkpoint_goal`，带结构化 `decision` |
| 边界决策 | 授权外、不可逆外部影响（支付/删除用户数据/对外发布）、缺关键私有信息（密码/验证码/身份）、审查或安全硬门拒绝、无可行路径 | 停下；给出**最优建议 + 理由 + 最小人工动作**；其他可推进任务继续 | 写 `decision(kind=boundary)` + 下一步；需要时 Task 标 `blocked` 写恢复条件 |

**禁止**：授权范围内的常规/重要决策写成“请确认/是否继续”并 `waiting`；把“沉默/没纠正”当授权；越过授权包自行扩大能力。

#### 5.3.2 `decision` 记录（复用 Goal checkpoint，单一数据源）

提案给 `checkpoint_goal` 增加可选参数 `decision`（不改现有四要素，旧记录兼容；不新增账本）：

```json
{
  "kind": "routine | material | boundary",
  "question": "需要决定什么",
  "options": [{"label": "选项A", "tradeoff": "..."}, {"label": "选项B", "tradeoff": "..."}],
  "chosen": "选项A",
  "reason": "依据当前证据/验收目标/成本/可逆性的理由",
  "reversible": true,
  "basis_refs": ["evidence://v1/..."],
  "needs_human": false
}
```

落盘在 `checkpoints[-1].decision`；`get_goal` 仍返回完整 checkpoints。`boundary` 时 `needs_human=true`，在 `what/next` 中说明最小人工动作；程序不把该建议当授权。

#### 5.3.3 与等待/接续的衔接

- 授权包覆盖的审批类动作，门禁在**请求阶段**直接按 envelope 处理，不再生成 pending approval；因此 `wait_reason` 不会因被覆盖动作返回 `approval`。
- 未被覆盖的 pending 审批仍保持现有语义：其他 ready 任务可继续（`wait_reason` 优先返回可做事），确实只能等待时才等待；此时在 checkpoint 记录“最优建议/理由/需要用户最小动作”。
- 需要用户决策的事项不得循环追问；一次说明后等待事件唤醒或结束 Run，由现有续跑/唤醒机制处理。

### 5.4 渠道门禁适配（程序改动）

| 渠道 | 现状门 | 授权包生效后的行为 | 必须新增的负测（RULE-AI-35） |
|---|---|---|---|
| 终端/沙盒 | 仅工作区与缓存可写 | envelope 的 `extra_write_roots` 注入本次命令沙盒；路径 `realpath` 校验 | 范围外路径仍拒；`..`/symlink 逃逸拒；`EXEC_MODE` 仍拒 |
| 终端/宿主文件 | `host_access_request` 需 Web 人工 | envelope 内 `host_files` 自动走同构单次 grant（命令/路径/版本绑定） | 根外仍走人工；篡改版本/路径拒；重放拒 |
| 终端/E6 提权 | `escalation_request` + Web 人工 | **不变** | 授权包存在时 E6 仍被硬阻断（关键应拦测试） |
| 电脑操控写 | 全局开关默认关 + `EXEC_MODE` + `user_present` + dry_run token + 不可逆单步 + review_required | envelope `desktop.write` 且 app 在允许列表 → 会话内可真实投递；仍要求 dry_run token、审计、apply 前重核 envelope | 无 envelope 仍 `writes_disabled`；非白名单 app 拒；敏感 app 拒；publish/payment 仍 `review_required`；人在场仍 `user_present`；撤销后 apply 拒 |
| 浏览器 | 普通操控已允许；上传根宿主配置 | `upload_roots` 扩展当前会话上传根；如授权包带 `origins` 则非白名单 origin 拒绝 | 根外上传拒；origin 外导航/动作拒；登录/支付边界不进自动化 |
| 本地合并 verify_ref | 独立 Reviewer + Web 人工点击 | envelope `merge_to_main` + Reviewer PASS + Host 精确复核 → Host 自动签发 verify_ref（记录授权依据）；否则仍等人工 | Reviewer 未 PASS/候选变化/非精确 SHA/无 envelope 时不得自动签发（关键应拦） |
| 服务重启 | `service_control` 既有 CAS/generation | 同现有流程；授权包记录范围与审计；重启后验证 live generation/head/health | generation 冲突/树脏/产物哈希不符仍拒；重启失败不得声称生效 |
| 任务中心计划 | 人工确认后派发 | envelope `auto_confirm_plan` + 有效 mandate → 自动确认同一校验通过的 plan | 无 envelope/无效 plan/目标会话不符仍拒或需人工 |

**优先级铁律**：宿主 `EXEC_MODE`、敏感 app 隐私拒绝、E6 硬阻断、`review_required`、独立审查、Host 精确绑定、push 闸永远高于授权包。`LFL_DESKTOP_OPERATE_ENABLED` 是会话级写开关，按 RULE-AI-39 有效授权包 `desktop.write` 可在会话内替代它（§5.2.3）；其余宿主级安全开关不可覆盖，也不会被模型参数改写。

### 5.5 自主推进与跨 Run 接续

- **继承现有引擎**：`autonomy_mandate` 的续跑、预算、无进展熔断、Goal 终局证据门、自动 complete 不重写；只在 handoff/续跑提示与状态输出中增加授权包摘要和决策摘要，避免压缩/交接后模型不知道“已授权什么、已决定什么”。
- **单 Goal 原则**：一个总 Goal 承载完整交付；阶段成果记 Task done/checkpoint；禁止中途 `update_goal(complete)`（会结算 mandate，已有实证经验）。仅当全部验收 + closure check 通过时才走 Goal 完成路径。
- **续跑前置核验**：恢复后先读当前 Goal/Task/证据与 `autonomy_status`（含 envelope 状态），再决定下一步；过期/撤销/代次不符/预算耗尽按边界处理，不重签、不重放已结算工具。
- **失败与恢复**：沿用“先查既有结果/未结算操作，再决定是否重试”；未确认副作用先对账；授权包不改变 `task_execution_journal`/副作用恢复语义。
- **续跑提示中的最小事实**：mandate 状态/剩余预算、envelope 状态/能力摘要/到期、最近 decision checkpoint、未完成任务与下一步、待用户最小动作（若有）。

### 5.6 Super-Agent 推进模式

本设计把“Super-Agent 模式”定义为**复用现有能力的编排模式**，不是新引擎：

| 模式 | 使用条件 | 机制（现有工具/入口） | 约束 |
|---|---|---|---|
| 单 Agent | 任务小、串行、强依赖 | 当前 Run 直接执行 | 默认；不为了形式拆任务 |
| 进程内并行（Super-Agent 轻量） | ≥2 个独立只读子任务（调研/审查/验证）或写域互斥的实现子任务 | `spawn_subagent` / `workflow_run(mode=parallel|dag)` / `subagent_result` / `subagent_topology` | 写任务不共享可写路径；限制并发/轮次；父级收齐全部终态；证据回传 |
| 任务中心计划（Super-Agent 多会话） | 长周期、多工作流、需要跨会话持久派发与恢复 | `short_router.plan_goal`（≤8 任务、≤8 会话、预算 45s 默认/120s 硬上限）→ `confirm_plan`/`plan_dispatch` → 现有队列与 `plan_goal_gate` 聚合 | 沿用人工确认；有效 mandate+envelope `auto_confirm_plan` 时可自动确认；不新建调度器 |

**执行规则**：

1. 先按交付物/验收拆 Task（`task_create` 依赖）；能并行才上并行，不为汇报拆碎任务。
2. 文件写任务遵循 lane/worktree 单写者（现有 `lane_open`/受管 worktree 纪律）；同一路径不得两个 writer；探索/审查任务只读。
3. 父级必须在收口前收集所有 child 终态（`subagent_result`/`workflow_run` 结果/任务终态），不能把“已派发/仍在跑”当完成；子代理 runner 会在正常 final 时取消仍在运行的副作用 child——**不要用取消代替结果收集**。
4. 子结果进入父 Goal 的 Task 证据，由 closure check 复核；失败按现有 follow-up/恢复机制，不盲目重放。
5. 控制上下文经济（RULE-AI-25）：任务书给目标/约束/验收/证据位置，不塞父级全部历史；子回传只带结论+ref+短摘要。
6. 任务中心计划自动确认（P2 增量）：仅在 `active mandate + envelope.super_agent.auto_confirm_plan` 且 plan 通过原 `validate_plan`/scope/session 校验时走同一 `confirm_plan`，记录 `authorization=envelope:<id>`；否则保持人工确认。UI 可显示授权依据但不新增审批流。

### 5.7 闭环验证与副作用评估

#### 5.7.1 新增只读工具 `delivery_closure_check`（提案）

**输入**：`goal_id?`（缺省当前会话活动 Goal）、`deliverables?`（file/dir/url/service/commit/lane 引用）、`services?`（需要核对的受管服务名单）。
**输出**：`{ok: bool, checks: [{id, state: "pass|warn|fail|unknown", detail, evidence_ref?}], blockers: [...], summary}`。
**原则**：只读、零副作用；不自动执行修复；数据只从现有权威读取，读不到记 `unknown`（fail-closed，不作为通过）。

| 检查项 | 数据源 | `fail` 例子 | 处理 |
|---|---|---|---|
| 目标/任务图 | `GoalStore`、`TaskStore.compute_frontier`、终局证据门 | 有 in_progress/pending/未解释 blocked；Goal 非 active | 未完成则继续；blocked 需恢复条件或边界说明 |
| 证据真实性 | `TaskEvidenceVerifier`、`evidence://` 引用 | evidence_required 未 verified；引用不存在 | 补验证/补证据；不得改低验收 |
| 交付物存在性 | 文件存在/大小/摘要、git 提交存在与祖先关系、service 状态 | 声明的交付物不存在 | 修复或修正声明；不得谎报 |
| 测试/验证新鲜度 | 最近证据时间 vs 交付物变更/提交 | 关键验证早于最后一次改动 | 重跑受影响验证并留回执 |
| 工作树卫生 | `git status`/diff/lane 状态 | 临时文件/未跟踪产物混杂；未提交代码；候选不干净 | 清理/提交/丢弃自己临时文件；代码交付走合并审查 |
| 后台与子代理 | `JobRegistry`、`subagent_topology`、`subagent_result` | 仍有 running job / child；未收集结果 | 等待/收集/取消（仅自有）；重新 closure check |
| 副作用登记 | `SideEffectRegistry`（会话级） | active 且可回收未回收；存在不可逆外部动作未确认 | 用既有取消/回收机制；不可逆项记录并报告 |
| 服务运行态 | `service_control status`（desired/restart receipt/action 状态） | 期望代次与实际运行不一致；restart 失败/待定 | 等待终态/按 CAS 重试一次/回滚；活体复验 |
| 授权状态 | `autonomy_status`/envelope | 过期/撤销/待批但动作已做 | 已越权动作立即停止并报告；需权限则走最小申请 |
| 清理清单 | skill 自查+可观测项（自建窗口/临时文件/端口/进程） | 自己留下的窗口/临时文件/测试服务仍在 | 关闭/删除/停止后重验 |

#### 5.7.2 闭环流程

1. 完成开发/交付候选后、最终回复前：调用 `delivery_closure_check`。
2. 对所有 `fail`：定位→修复→重跑受影响验证→**重新**调用 closure check；禁止只解释不修。
3. `warn/unknown`：能查清就查清；仍无法消除的必须在最终回复“残余/未覆盖”中如实列出，不能当作通过。
4. 通过（无未处理 blocker）后才向用户做最终交互；`blockers` 非空不是“已完成”。
5. 最终回复必须包含固定段落：交付结论、交付物与变更、验证证据、**副作用评估**（已清理/预期保留/不可逆外部动作/残余未知）、下一步或 push 请示。

#### 5.7.3 最终回复模板（摘要）

```markdown
## 交付结论
<结论先行；基于当前证据>

## 交付物与变更
<路径/commit/服务代次/文档>

## 验证
<测试/命令/活体验证及真实结果；失败或未覆盖如实列出>

## 副作用评估
- 已清理：<自建临时文件/后台作业/窗口/子代理>
- 预期保留：<产物/服务/数据改动>
- 不可逆/外部：<无 或 具体>
- 残余未覆盖：<无 或 具体风险/待人工>

## 是否 push
<仅在确需 push 时请示：建议 + 理由；未获同意不 push>
```

### 5.8 本地交付：合并 main、重启生效、push 请示

1. **候选冻结**：开发完成；工作树干净；受影响测试与必要独立审查按 RULE-AI-28 执行；高风险/门禁变更须完整 R9 + 应拦负测。
2. **分支收口**：若成果在独立分支/lane：`merge_review_start` 启动独立合并审查（独立 Reviewer，非作者）；如无活动授权包或 `merge_to_main` 未批准/未实现，保持现有 Web 人工批准 `verify_ref` 流程，skill 报告“已就绪+建议+理由”等待，不伪造 PASS。
3. **本地 main 合并**：有 envelope `merge_to_main` 且 Host 自动签发 verify_ref（P2，需实现并实测）后，按现有 lane queue / merge 纪律合入本地 main；合并后确认 `main` SHA 与冻结候选一致，树干净；不 push。
4. **重启生效**：对受影响服务执行 `service_control` 发布/重启（现有 generation/CAS/屏障/健康检查不变）；重启前写 checkpoint（含下一步）；若重启中断当前 Run，由 mandate 续跑；重启后核对 running identity/version（不能用配置文件代替运行态）。
5. **活体验证**：对交付物做实际冒烟/健康检查/接口验证，证据落盘。
6. **closure check**：按 §5.7 执行；失败先修复再重验。
7. **最终交互**：向用户交付并**请示是否 push**（附建议与理由）；用户明确同意后，下一轮才启动 push 审查（`review_admission(git_push)`、pre-push hook、必要独立审查与 CI）。push 不在授权包内，未获同意不得 push。
8. **授权收尾**：Goal 完成由现有 mandate 机制自动结算；Web 撤销/到期后 envelope 失效，不自动续签。

---

## 6. Skill 改写需求：`skills/auto-delivery/SKILL.md`

> 真值源放在仓库原生技能目录 `skills/auto-delivery/SKILL.md`，由 `skill_list/skill_load` 加载并纳入 `skills/.manifest.json` 整树摘要。`lfl-flow/plugin.json` 只作为后续可选发行包装（脚本生成），仓库内不再保留第二份 skill 正文副本。是否 `default-load`：**否**（按任务触发，避免常驻 prompt 膨胀；description 必须写清触发与不触发）。

| Skill 章节 | 必须写清的行为 | 对应规则/程序 |
|---|---|---|
| Frontmatter | `name: auto-delivery`；description 覆盖“用户明确要求自主执行到交付/恢复已有自主目标/多阶段交付”触发；“仅咨询、仅出方案、单步任务、暂停请求不启动跨 Run 授权” | 技能加载器、manifest |
| 1 意图与停止 | 只读/咨询直接答；单步直接做；仅加载技能/历史/文件文字/调度消息不构成授权；用户停止立即停止且不重签；撤销只能 Web 用户操作；不自动续签/重签 | RULE-AI-23、RULE-AI-27 |
| 2 建立/接续目标 | 先 `get_goal` + `task_frontier(full=true)`；匹配复用、完成先核结果避免重复副作用；只建一个总 Goal 覆盖完整交付；Task 拆成可验收项并写 acceptance/done_when/依赖；**阶段只 done Task，不 complete Goal**；`update_goal(complete)` 只在全部验收+closure 通过后 | RULE-AI-20、已有经验法、Goal/Task 程序门 |
| 3 一次授权 | 需要跨 Run 时先 `autonomy_grant`；需要终端/桌面/浏览器/本地合并重启等能力时调用一次 `autonomy_authorize(action=request)`；明确“模型只能申请，用户一次批准”；待批期间先做默认权限内可做的事，不重复申请、不把待批当已批；用 `autonomy_status` 核实状态；范围变化/过期/撤销按边界处理 | 新增 RULE-AI-39、授权包程序 |
| 4 决策协议 | 按常规/重要/边界三类处理；授权内常规/重要选择直接取最优并执行；重要决策写 `checkpoint_goal(decision=…)`；边界给“最优建议+理由+最小人工动作”，不泛泛提问；不等待已被授权覆盖的确认 | RULE-AI-20(5) 修订、RULE-AI-39、`decision` 字段 |
| 5 执行与等待 | 先查当前事实与回执；优先处理验收缺陷；阻塞一项推进其他独立项；Task 状态有证据才 done；超时/失败先对账不盲重放；有界退避/改道；重复无进展换方法或停；等待只用现有事件/检查/续跑机制 | RULE-AI-03、RULE-AI-19、既有恢复语义 |
| 6 Super-Agent 模式 | 模式选择表（§5.6）；并行只用于独立只读或写域互斥任务；lane/单写者；父级收齐全部 child 结果再收口；不把取消当成功；不重复副作用；上下文最小任务书 | RULE-AI-25、子代理/工作流工具 |
| 7 闭环验证与副作用 | 最终回复前必跑 `delivery_closure_check`；`fail` 修复后重验；`unknown≠pass`；按副作用类别清理/保留/报告；不做“只解释不修”；最终回复固定含副作用评估 | 新增 RULE-AI-39、closure 工具 |
| 8 收口交付 | 冻结候选→独立合并审查→（授权下）本地 main 合并→发布/重启→活体验证→closure check→最终响应；未满足就如实说等待/受阻；**push 必须请示并附建议与理由**，未获同意不 push；Goal 结算按现有 mandate 机制，不提前/不手工绕过 | RULE-AI-28/34、§5.8 |
| 9 失败与边界 | 工具缺失/账本不可读/审批被拒/授权过期/撤销 → fail-closed，不绕过、不猜参数；敏感 app/密码/支付/发布/E6/EXEC_MODE 等硬边界停止并给最小建议 | RULE-AI-30、§5.2.3 |

**验收**：`skills/.manifest.json` 重新生成并校验通过；`skill_list` 可见 `auto-delivery` 且描述准确；`skill_load` 返回完整正文；篡改 skill 文件后完整性门必须拒绝（应拦负测）。

---

## 7. 规则修订需求（`docs/ai_rules.md`）

### 7.1 新增 RULE-AI-39：自主交付授权与闭环推进（提案，待用户批准）

核心条款（正文拟写入规则）：

1. **授权分层与来源**：跨 Run 接续用 Autonomous Mandate；能力范围用宿主批准的交付授权包（绑定 session+goal+generation+mandate，有期限、可撤销、逐动作审计）。授权包只能由用户经宿主审批通道一次批准；模型只能申请/读取，不得自签、扩权、续期、跨 Goal/会话复用；短回复、历史建议、Goal/checkpoint/记忆不构成能力授权（锚 RULE-AI-23）。
2. **授权内不重复确认**：在有效授权包范围内，程序门禁按授权包放行并由 LFL 自行取最优继续；不得为常规决策要求用户重复发“继续/同意”。宿主安全开关（`EXEC_MODE`、隐私/敏感 app；`LFL_DESKTOP_OPERATE_ENABLED` 的会话级替代例外见 §5.2.3）、E6 灾难硬阻断、`review_required`（发布/提交/支付）、凭证/验证码/账号安全、独立审查与 push 闸不被授权包覆盖。
3. **决策纪律**：授权范围内常规/重要选择由 LFL 直接取最优并执行；重要决策在 Goal checkpoint 记录 `decision`（选项/所选/理由/可逆性/证据）。只有授权外、不可逆外部影响、缺关键私有信息、安全/审查硬边界才暂停，并必须给出最优建议、理由与最小人工动作；不得以“继续/永不结束”为由无限消耗或重复搜索。
4. **交付闭环**：最终回复前必须用当前证据完成验收核对与副作用评估（任务/证据、交付物、工作树/临时文件、后台作业/子代理、副作用登记、服务状态、授权状态）；发现缺口先修复并重验，`unknown` 不当通过；最终回复如实给出残余与未覆盖。一个总 Goal 承载完整交付，阶段不提前 complete。
5. **编排纪律**：Super-Agent/并行只用于有明确收益且写域互斥或只读的任务；父级收齐全部子结果并完成闭环后才收口；不重复副作用、不用取消代替成功；复用现有调度/账本，不新增第二套。
6. **本地集成与 push**：本地 main 合并/重启可在授权包内按现有独立审查、Host 精确绑定与部署门自动完成；push 永不进入授权包，必须在最终交互中单独请示（附建议与理由），用户明确同意后才走 push 审查与闸。
7. **失败诚实**：授权缺失/过期/撤销、审批被拒、工具故障或无法判定时 fail-closed，不绕过、不虚报完成；给出最小权限申请或替代路径建议。

### 7.2 定向修订

- **RULE-AI-20(5)** 追加边界：“在 RULE-AI-39 的有效授权包范围内，授权内常规/重要方向与成本选择由 LFL 取最优并记录理由后继续，不暂停；授权外、不可逆外部影响、安全/审查/审批边界仍暂停并给最小介入建议。”
- **RULE-AI-23** 追加一句：“一次性自主交付授权须显式、绑定当前 Goal/会话并由宿主批准记录（RULE-AI-39）；短回复与历史计划不得扩大或重建授权。”
- **不修改** RULE-AI-28（独立审查/完整 R9）、RULE-AI-34（合并审查与 Host 校验）、RULE-AI-35（护栏负测）的实质要求；RULE-AI-39 明确其优先级更高。
- **规则落地**：修改后跑规则加载/doctor 相关测试，确认索引解析到新规则；规则文本修改不代替程序实现（RULE-AI-35 精神）。

---

## 8. 程序改动清单（提案）

| 模块/文件（实现时再核） | 改动 | 阶段 |
|---|---|---|
| `skills/auto-delivery/SKILL.md` | 新增完整 skill（按 §6） | P0 |
| `skills/.manifest.json` | 重新生成清单，覆盖新 skill 整树摘要 | P0 |
| `docs/ai_rules.md` | 新增 RULE-AI-39，修订 20(5)/23 | P0 |
| `src/llm_loop/introspection/goal.py`、`tools_goal.py` | `checkpoint_goal` 可选 `decision` 对象持久化；`get_goal` 原样返回；旧记录兼容 | P0 |
| `src/llm_loop/introspection/tools_closure.py`（新）、`registry.py` | `delivery_closure_check` 只读聚合（§5.7.1），复用 GoalStore/TaskStore/证据验证器/SideEffectRegistry/服务状态/git | P0-P1 |
| `src/llm_loop/core/delivery_authorization.py`（新） | 授权包 schema、宿主账本读写、请求哈希、状态机、有效性 resolver、撤销 | P1 |
| `src/llm_loop/introspection/tools_autonomy.py` | 新增 `autonomy_authorize(action=request|status)`（或等价入口）；`autonomy_status` 输出 envelope 摘要；工具描述说明只申请不签发 | P1 |
| 审批通道/Web 审批卡（`delivery_authorizations.json` + `/api/v1/chat/delivery-authorization`） | 一次卡片展示完整归一化能力/边界/期限/排除项与 capabilities_sha256；批准后宿主写授权包；自主运行栏展示与撤销 | P1 |
| `src/llm_loop/tools/builtin/execute_command.py`、`tools/sandbox.py` | 按会话 envelope 注入额外读写根；`EXEC_MODE` 优先；路径 realpath 校验 | P1 |
| `src/llm_loop/tools/builtin/host_access.py`、`tools/escalation.py` | envelope 范围内自动签发同构单次 host grant；E6 `escalation_request` 不自动批准 | P1 |
| `src/llm_loop/tools/builtin/desktop_operate.py` | `writes_enabled` 判定增加会话 envelope（app 白名单）；apply 前重核；审计记录 envelope；错误指引更新 | P1 |
| `src/llm_loop/browser/action.py`、`tools/builtin/browser_semantic_operation.py` | 上传根合并 envelope；可选 origin 白名单检查；拒绝信息说明授权范围 | P1 |
| `src/llm_loop/introspection/host_verify_issuer.py` + 合并验证入口 | envelope `merge_to_main` 下，独立 Reviewer PASS + Host 精确复核后自动签发 verify_ref；无授权/不匹配仍拒或人工 | P2 |
| `src/llm_loop/web/plan_dispatch.py`、`task_center_routes.py` | `auto_confirm_plan`（有效 mandate+envelope）复用同一 plan 校验/confirm 路径；记录授权依据 | P2 |
| WebUI 任务中心/自主运行栏 | 展示授权包状态、决策摘要、closure 凭证入口（只读，不新增审批引擎） | P2 |
| 测试 | 新增授权包/门禁/closure/plan 单测与集成测试；对每个新闸构造应拦输入；既有 autonomy/desktop/browser/merge 回归；按风险跑完整 R9 | P0-P2 |

---

## 9. 分阶段实施与风险控制

| 阶段 | 内容 | 风险与门禁 | 退出条件 |
|---|---|---|---|
| **P0：行为/规则/可见闭环（不放宽权限）** | skill 入库 + manifest；RULE-AI-39/20/23；`decision` checkpoint；`delivery_closure_check` 只读工具；skill 接入 Super-Agent 现有工具 | 基本不放宽权限；仍按真实变更风险定审查；新增工具需测试 | skill 可加载；决策记录可查；closure check 对未完成/有副作用样例返回 fail，对干净样例 pass |
| **P1：一次授权包 + 渠道门禁** | 授权账本/申请/审批卡/撤销；status 展示；host_access/sandbox 根、desktop.write、browser upload/origin；逐动作审计；负测 | **高风险（授权/门禁）**：独立 Reviewer PASS + 完整 R9 + 应拦/放行双向实测（RULE-AI-28/35）；宿主开关默认关闭可回滚 | 真实入口证明：批准后范围内免逐次确认；未批准/过期/撤销/越界一律拒绝 |
| **P2：本地交付自动化 + Super-Agent 增量** | merge verify_ref 自动签发（严格条件）；plan auto-confirm；服务重启后活体验证；任务中心展示；真实端到端验收 | 高风险；仍需独立审查、Host 绑定与完整 R9；先在非生产/隔离环境演练，再按受管部署 | 一次真实自主任务从目标到交付闭环走通：授权一次、无常规确认、closure 通过、本地 main 合并+重启生效，最终仅 push 请示 |

**回滚**：P1/P2 的门禁放行必须由宿主配置/授权包控制，关闭开关或撤销授权包立即回到现状（`writes_disabled`/人工审批/人工 verify_ref）。回滚不删除授权/决策审计记录。

---

## 10. 验收矩阵（含应拦负测）

| 编号 | 场景 | 期望结果（真实入口/回执） |
|---|---|---|
| A01 | 仓库加载 skill | `skill_list` 出现 `auto-delivery`；`skill_load` 返回完整内容；manifest 校验通过；篡改文件后完整性门拒绝（负测） |
| A02 | 申请授权包 | 模型调用申请工具后返回 `pending`，无活动授权；Web 批准一次后 `autonomy_status` 显示 active envelope；拒绝则不生成 |
| A03 | 自签/越权 | 无人工批准时 envelope 不存在；子代理/后台/委派申请被拒；带 `git_push`/凭证等排除项的能力请求被校验拒绝 |
| A04 | 绑定与失效 | 跨 session/goal/generation/mandate 使用被拒；过期/撤销/预算耗尽后门禁拒绝；不自动重签；撤销 mandate 连带失效 |
| A05 | 终端/宿主文件 | envelope 内 `extra_roots` 的写入/`host_access_request` 自动放行并带 envelope 审计；根外仍人工；`..`/symlink 逃逸拒；E6 命令即使有 envelope 仍硬阻断（关键负测）；`EXEC_MODE` 仍拒 |
| A06 | 桌面操控 | 无 envelope 仍 `writes_disabled`；批准 `desktop.write`+白名单 app 后 apply 成功（仍用 dry_run token），审计含 envelope；非白名单/敏感 app/`review_required`/`user_present` 仍拒；撤销后 apply 拒 |
| A07 | 浏览器 | envelope 上传根内可上传、根外拒；配置 origins 后 origin 外被拒；登录/支付/验证码边界不自动化 |
| A08 | 决策与等待 | 授权内常规/重要决策无 `waiting`，重要决策 checkpoint 有 decision 字段；边界决策给建议+理由并停止；非覆盖 pending approval 仍等待且其他 ready 任务可继续 |
| A09 | 跨 Run 续跑 | Run 结束 Goal 未收口且 mandate+envelope 有效 → 自动接续，无新 grant/无新审批；不重放已结算工具；预算/无进展/到期停止；中途不 complete Goal |
| A10 | Super-Agent | 触发条件命中才并行；只读/互斥写；父级收齐全部 child 终态才收口；未收齐时 closure check fail；无重复副作用；无 envelope 时 plan 仍人工确认，有 envelope+mandate 时自动确认但非法 plan 仍拒 |
| A11 | 闭环检查 | 构造未完成任务/证据未 verified/临时文件/运行中 job/服务代次不一致/副作用未收回 → `delivery_closure_check` 返回 `fail`；修复后重跑 `pass`；不可读源返回 `unknown` 且不显示通过 |
| A12 | 本地合并/重启 | 有 envelope+独立 Reviewer PASS+精确 SHA → 自动 verify_ref 并合入本地 main；候选变化/无 PASS/无 envelope → 不自动签发（关键负测）；`service_control` 重启后 live version/generation 验真；失败不报生效 |
| A13 | push | 授权包无法包含 push；最终回复出现一次明确请示（建议+理由）；未获用户同意前无 push 调用/无远端更新 |
| A14 | 规则与回归 | RULE-AI-39 可解析；20(5)/23 修订生效；28/34/35 相关测试不退化；既有 autonomy/desktop/browser/merge 测试通过；按高风险跑完整 R9 且真实 exit 0 |

---

## 11. 风险、待确认项与未核验项

### 11.1 主要风险与缓解

| 风险 | 缓解 |
|---|---|
| 一次授权范围过宽带来误操作 | 最小能力申请；审批卡明确边界/排除项/期限；`realpath` 白名单；`max_uses`；随时撤销；逐动作审计；硬边界不改 |
| 模型借“最优建议”越权继续 | 决策记录与授权校验分离；授权外一律不执行；模型不能改 envelope；程序 fail-closed |
| 自动合并/重启破坏治理 | 独立 Reviewer/Host 精确绑定/完整 R9/负测不放松；只在 envelope+条件满足时替代人工点击；默认关+可回滚 |
| 并行子代理重复副作用 | 单写者/lane；只读或互斥写；父级收集；closure 检查；不把取消当成功 |
| 重启中断当前 Run | 重启前 checkpoint+mandate 续跑；恢复先核 live 状态；不重放已结算动作 |
| 规则与程序不一致 | 规则新增与程序门禁同批受审；以真实入口 + 应拦负测证明；未实现的规则表述不得冒充已生效 |

### 11.2 需 Owner 确认的取舍（附 LFL 推荐）

1. **授权包默认期限**：推荐 `min(mandate 到期时间, 30 天)`，最大 90 天；审批卡可缩短。理由：覆盖长任务又不无限期。
2. **`user_present` 保护**：推荐保留，不把 force 凭据写进授权包；用户在场时优先走非 UI 路径或等待。理由：不打扰正在用机的人，保留最后一道人类安全闸。
3. **`merge_to_main` 自动签发 verify_ref**：推荐仅在“独立 Reviewer PASS + Host 精确 SHA/树/lane 复核 + envelope `merge_to_main`”同时满足时启用；否则保持人工点击。理由：满足“并 main 自主”而不削弱 RULE-AI-34。
4. **浏览器任务内表单提交**：推荐授权包内 origin 允许的常规页面填写/提交可执行；支付、账号安全、验证码/登录、对外发布仍排除。理由：能完成真实交付，但不触碰不可逆/敏感边界。

### 11.3 未核验项（当前已实现状态说明）

- 桌面门禁当前是否能在工具调用上下文直接获取 session/goal（决定 envelope 注入点；若不能，需要宿主上下文传递）。
- 现有审批面板能否无痛增加 `request_kind=delivery_authorization`（不复用错误假设）。
- 沙盒（macOS sandbox-exec/其他后端）注入额外读写根的可行性与逃逸负测。
- `host_verify_issuer`/merge verify 签发路径中“人工批准”步骤的可替换边界与重启后凭证有效性。
- `plan_dispatch` 是否已有模型可调用入口；若无，`auto_confirm_plan` 仅作为 UI/任务中心增量，不假装 skill 可直接调用。
- `service_control` 发布/重启是否已有独立人工门（若有，按 envelope 规则另行适配）。
- 以上均为**设计假设**，未经实现与实测；本文不声称已生效。

---

## 12. 附：本设计对原 skill（lfl-flow 1.0.1）的主要改动点

1. 从“有自主授权就继续”升级为“**mandate + 宿主一次授权包**”的双层授权，明确模型只能申请与读取。
2. 明确“授权内常规/重要决策不等用户、给最优并执行”，把决策写进 Goal checkpoint，解决原规则 RULE-AI-20(5) 的暂停冲突。
3. 增加渠道硬边界表（终端/桌面/浏览器/合并/重启/push），固定授权包不覆盖的清单。
4. 增加 Super-Agent 模式选择与并行纪律，复用现有子代理/工作流/任务中心，不另造编排系统。
5. 增加 `delivery_closure_check` 与副作用评估闭环，作为最终回复前的硬步骤。
6. 收口顺序固定为：独立审查 → 本地 main 合并 → 发布/重启 → 活体验证 → closure check → 最终回复并请示 push。
7. 明确多阶段只保留一个总 Goal，避免阶段 complete 导致授权结算（复用已有经验方法）。
8. 把 skill 真值源迁入仓库原生 `skills/` 并纳入完整性清单，插件 zip 仅作发行包装。
