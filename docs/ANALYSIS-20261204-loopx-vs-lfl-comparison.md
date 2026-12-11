# LoopX 与 LFL（llm-first-loop）对比分析

- 日期：2026-12-04（宿主本地时区 +08:00）
- 对比对象：头条文章 https://m.toutiao.com/article/7708676887593157183/ 所介绍的 LoopX
- 一手来源（LoopX 侧）：官方 GitHub README（2026-12-04 抓取）+ GitHub 仓库 API
- 一手来源（本环境侧）：本会话工具回执（`docs/ai_rules.md` 全文、`architecture_status` 运行态、`runtime.toml`、两份 task-budget 设计/结果文档）
- 口径：正文结论均可回溯至文末"证据引用"；未核项单列，不参与结论

## 结论摘要

1. 两者不是替代关系。分歧在**落地程度与绑定范围**，不在设计品味。
2. LoopX 补的正是本环境当前最弱的一环——"这一轮该不该跑"的强制预算闸：LoopX 已发布 `quota should-run`；本环境只有 DRAFT 设计 + 一个配置为空的 canary。
3. 本环境补的是 LoopX README 未强调的一环——独立审查 + 产物指纹回执 + 门槛须实测应拦输入。
4. 文章对 LoopX 的描述有 3 处与官方 README 不一致（见第一节）。

## 一、文章 vs LoopX 官方 README：三处出入

| 文章说法 | README 实际（2026-12-04 抓取） |
|---|---|
| "Python 3.11+，仅标准库" | "Requires Python 3.11+ **and Node.js 22.22.3+**（24 LTS 推荐）"；2.0 起是 TypeScript 状态层 |
| 适配 Codex / Claude Code / Cursor / DeepSeek Harness / OpenCode / Pi | host 表只列 Codex App、Codex CLI、Claude Code、DeepSeek Harness + generic workers；Cursor/OpenCode/Pi 在本次抓取片段中未出现 |
| Quota = "无有效工作就跳过本轮、不烧 Token" | `loopx quota should-run` 决定一轮该 **deliver / ask / wait / self-repair / stay quiet** 五态之一，比"跳过"宽 |

仓库元数据（GitHub API）：`loopx-project/loopx`，Apache-2.0（v0.4.8 起，之前 MIT），watchers_count 6795（与"6.7K+"量级一致；`stargazers_count` 字段本身在回执里被截断，未直接读到），forks 649，open issues 405。

## 二、异同对照

| 维度 | LoopX（README） | 本环境（本次回执） |
|---|---|---|
| 形态 | harness-neutral 控制面，装在 Codex/Claude Code/DSH 之上 | 自包含 runtime，工具内建；跨工具靠 `dsh_task` 委派（CodeArts 当前 `codearts_enabled=false`） |
| 状态内核 | durable goal / todo / gate / evidence / quota / recovery / scheduling | durable Goal + Task 图 + checkpoint 四要素 + Evidence（`evidence_mode=enforce`）+ lane 账本 |
| 并发与一致性 | todos 带 ownership、**claims、leases**；`--expected-state-fingerprint` | `claim_task` fencing token、`expected_version` CAS、`service_control` generation |
| **配额闸** | **已发布**：`quota should-run` + quota allocation | **通用未落地**：task-budget 设计标 DRAFT / NO ENFORCEMENT，`TaskBudgetGrant` 尚未实现；`runtime.toml:30 task_budget_canary_config = ""`（未配置即完全 OFF） |
| 真实资源边界 | stop conditions + safe fallback（README 未给数值） | `max_iterations=500`（硬上限）、tool 60s、LLM 120s、子代理租约 ≤600s |
| 人工门禁 | "concrete user gates"、"audited safe fallbacks" | 独立审查者 + 产物 SHA + 一次性资格（`review_admission`）、合并闸、灾难命令提权、fail-closed、门槛须实测应拦输入 |
| 常驻运行 | `workbench start --autostart`（launchd/systemd）、heartbeat automation、桌面 App | `schedule` 常驻授权（≤90 次 / ≤90 天，真人签发、不得递归、`effect_id` 不重放） |
| 上下文经济 | "3% first-read"、渐进视图（自报 32.5% / 3.0% / 5.0% 字节） | Evidence 分页投影 + synopsis + 中间产物正文不进编排者上下文 |
| 恢复/交接 | evidence-backed handoff、compact run history | 中断恢复（程序保状态、不重做副作用）、`handoff_now`、跨会话 checkpoint |
| 知识/自演进 | "Long-horizon bootstrapping & RSI"、实验性 Reward Memory（默认关闭） | 2481 张方法卡（candidate 2416 / active 23）、309 条演进提案、settlement 结算 |
| 运营面板 | `dashboard` PWA、桌面端、`loopx dash` fleet 面板 | 观测面主要面向模型自省 + 人工审批面板；对等的常驻运营面板**未核实到** |
| 许可 | Apache-2.0，open-core | 私有工作区；规则 SoT 对本会话 `writable=false`；规则索引 00–37 共 37 条（缺 21）、安装时声明 43 个 skill |

## 三、三个真实差异

**1. 配额闸：LoopX 已发布，本环境只有设计 + 一个关着的窄 canary。**
这是最实质的差距，且本环境恰恰为此付过代价。`docs/DESIGN-20261009-provider-tool-budget-authority-v1.md` 记录了一次真实事故：模糊输入启动真实 GLM-5.3，`schedule` 注册 `wake=true` 同会话自动续跑，两个 Run 合计 38 次 provider 调用、763,950 输入 tokens，均靠取消收场。文档给出的根因是"只有提示词承诺而无 Provider/Tool/派生续跑的强制成本与权限边界"。该设计明确写 `TaskBudgetGrant` 尚未实现；唯一落地的是 Web 单会话、单 Run、单次物理 POST 的 canary，配置为空即 OFF。所以本环境现在约束"跑多久"的是轮数、超时和授权范围，不是"这一轮该不该跑"。

**2. 门禁的深度与可归因性：本环境明显更重。**
本环境的门禁绑定独立审查者、产物指纹、一次性资格、fail-closed，以及"宣称生效前必须实测应拦输入"（RULE-AI-35）和"修复必须落在动作层"（RULE-AI-37）。LoopX README 强调 gates 与 audited fallbacks，但在本次抓取范围内未看到独立审查者或回执指纹这类机制。

**3. 依赖与开放性相反。**
LoopX 要 Python + Node.js 22.22.3+，但跨 harness 中立、开源；本环境无额外依赖却是宿主绑定，规则 37 条 + 43 个 skill + 2481 张方法卡，维护面重得多，且方法池积压明显（candidate 2416 vs active 23）。

## 四、三个高度同构点

上下文经济（"首读只给 3%" vs Evidence 分页/引用优先）、租约与 CAS（claims/leases + 状态指纹 vs fencing token + expected_version）、恢复与交接（evidence-backed handoff vs 程序保状态 + checkpoint）。这三处几乎是同一套问题的同一类解法，说明分歧不在设计品味，而在落地程度与绑定范围。

## 五、未核清单

- LoopX 的 200+ 小时案例、LHTB 研究"mean reward 高 17.3% / 10.6%"、渐进视图的 3%/32.5% 数字均为其自报，未独立复现。
- 本环境运行中的服务进程是否已加载此处读到的 `runtime.toml`，未核（只读了文件）。
- LoopX 对 Cursor/OpenCode/Pi 的支持可能在其文档其他位置，本次未抓到即不下结论。
- `stargazers_count` 精确值未读到（回执截断），star 数仅以 watchers_count 侧面印证。

## 六、证据引用（stable ref，acquired_at 均为 2026-12-04 +08:00）

LoopX 侧：
- README 抓取（三段）：`evidence://v1/8ce00db77111552f01fbcd161481799a14431f6179a86f285da48fb7c8176654`（07:43:35）、`evidence://v1/d8aa8e288f6b16e56c5c4fddf21149299b250a0798c922684fe73ee03f1ce6af`（07:44:00，chars 12000–28000）、`evidence://v1/5edd120a7091447d22e5b3830057edd4551c60d87870852aafbcb5dad9969ae4`（07:44:16，chars 28000–44000）——均为 source_partial / volatile
- GitHub API：`evidence://v1/1e6f5eacf74733001fc2d8f6a4dcecf4a2b02b87dae5fe2aff4f401e85286f63`（07:44:00，source_partial）
- 被对比的文章：`evidence://v1/9470fb94160613986d625d4338bce11198052f6df97265dd6157ff541059a681`（07:37:37，source_partial）

本环境侧：
- `docs/ai_rules.md`：`evidence://v1/c7a8b4df04c469a1e580c9bcce019618bf3b2f2228c659f2ebeb14052a01a7c1`（全文）、`evidence://v1/f923361bc122802a59ffb6381813d59c88c2bfc9c4f5f860522862b99cc27d24`（行 416–736）——verified_current
- `docs/DESIGN-20261009-provider-tool-budget-authority-v1.md`：`evidence://v1/9fc89a51e6c00c7e730f4d3d6a15030ea3e6172b0a89ff545e8de6a8057d3ca1`（行 0–120）
- `docs/RESULT-20261009-task-budget-admin-once-web-cutover.md`：`evidence://v1/8c072c969c90e7574efe7836aa1bf177c0e86642ca019d317fb5c083ac75bedf`（行 0–120）
- `docs/governance/submissions/20261117-local-context-runtime-budget.json`：`evidence://v1/5b50844e2d0a7b09c6bce52760cc9b691edf3cf914ae4d44866ed2cc1168ed1e`
- `architecture_status` 运行态：`evidence://v1/be7a1ac6584b78ceb78814ddd20987fa530eb90f6dc5112c10eaaa9d059f5d69`
- `runtime.toml:30 task_budget_canary_config = ""`：本会话 `grep -n -i budget runtime.toml` + `sed -n '28,32p'` 回执复核（2026-12-04T07:47+08:00 之后）

说明：LoopX 侧引用均为 volatile 来源，README 可能已更新；复现前建议重新抓取。
