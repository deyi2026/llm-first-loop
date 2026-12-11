# WorkBuddy / CodeBuddy Agent Teams 并行开发编排（外层加固版）

一句话：**用官方 Agent Teams 做协调，用 git worktree 做隔离，用 CI 做收敛。**
本目录给出把三者缝起来的可运行脚本 + 契约模板，并针对官方文档自己承认的缺口补三层闸。

> 适用范围：CodeBuddy CLI（官方文档域名 `workbuddy.ai/docs/cli`）的 **Agent Teams**。
> WorkBuddy 工作台侧的「专家团 / 资料库多人协作」是另一套机制，本文不适用。

---

## 0. 先纠正一个容易踩的组合错误

官方原文（Agent Teams 页，2026-11-16 核对）：

- *"Execution Mode: Members run in-process within the main terminal. All members share the same terminal window."*
- Best Practice：*"Two members editing the same file simultaneously will overwrite each other. When splitting work, ensure each member is responsible for a different set of files."*
- Related Features 把 **git worktrees** 归在 *Manual Parallelism*（手工多会话并行）下，**不是** Agent Teams 的内建隔离。

⇒ **「Agent Teams + 每成员独立 worktree」不是产品原生组合**：成员 in-process 同终端，
worktree 隔离对应的是"多开会话"。本目录因此显式支持两种 `mode`，别混用：

| mode | 协调者 | 隔离 | 合并闸 | 适用 |
|---|---|---|---|---|
| `team`（默认） | Agent Teams 的 lead + 共享任务列表 + 邮箱 | 无（成员同目录） | 无 per-member 分支；`check` 只校验"改动集合是否落在已声明所有权内、且无人争同一文件" | 改动面小、文件集严格互斥 |
| `worktree` | 人工/脚本编排（每 worktree 一个独立 CodeBuddy Code 会话） | 每成员独立 worktree + 分支 | 有：成员级 CI → 合并 → 集成级 CI，冲突即停 | 真要并行写代码 |

---

## 1. 官方文档核对结论（2026-11-16，来源 `workbuddy.ai/docs/cli/agent-teams`）

| 官方现状 | 原文依据 | 本目录如何补 |
|---|---|---|
| 同文件并行编辑互相覆盖 | *"Two members editing the same file simultaneously will overwrite each other."* | `plan.json` 文件所有权 + `check` 越界检测（worktree 模式按分支 diff，team 模式按工作区 status） |
| 成员不继承 lead 历史 | *"The lead's conversation history is not passed to members."* | 契约落盘为 `CONTRACT.md` + 自包含成员 prompt，由人逐字复制给成员 |
| 无写前校验 / 无 SSOT | 官方只给"拆任务时保证文件集不同" | `plan.json` 是唯一真值来源；`preflight` 先验证所有权互斥 |
| 无非 LLM 验证器 | 官方只有 plan approval（LLM 审 LLM） | `ci_command` / `ci_command_template`（测试、lint、类型检查），成员级 + 集成级两道闸 |
| 无轮次/超时/预算硬上限 | Known Limitations 未列，状态栏仅可观测 | **不解决**：只能看状态栏自行纠偏 |
| 无全局回滚 | *"/resume and /rewind do not restore members"* | **不解决**，只用"合并每次从 base 重放 + 丢弃分支重来"近似 |
| 任务状态可能滞后 | *"Task status may lag"* | **不解决**（官方明示需人工检查改状态）；本目录只覆盖文件面 |
| 协调开销大 | *"additional coordination overhead, and token consumption is significantly higher than single-session"* | 通过降级判定减少无谓并行 |
| 官方建议降级 | *"For sequential tasks, same-file edits, or work with complex dependencies, single-session or sub-agents are more appropriate."* | `preflight` 检测文件集重叠 → 退出码 2 直接拒绝并行启动 |

---

## 2. 目录结构

```
examples/workbuddy-agent-teams/
├── README.md              # 本文
├── plan.example.json      # 编排计划模板（SSOT）
├── CONTRACT.template.md   # 成员契约模板（落盘给成员的自包含上下文）
├── wbteam.py              # 编排器：preflight / setup / check / merge / status
└── demo_e2e.py            # 端到端自验（临时 git 仓库，8 个场景）
```

运行期产物（落在目标仓库的 `.wbteam/`，已自动加入 `.git/info/exclude`）：

```
<target-repo>/.wbteam/
├── lead_prompt.md              # 喂给 lead / 起团队用的总 prompt
├── spec/<member>/CONTRACT.md  # 成员契约
├── spec/<member>/PROMPT.md    # 成员初始 prompt（自包含，逐字复制）
└── wt/<member>/               # worktree 模式：每成员独立 worktree
    wt/_integration/           # 合并闸用的集成 worktree
```

---

## 3. 快速开始

```bash
cd <your-repo>

# 0) 写编排计划：成员、文件所有权、验收标准、CI 命令
cp <lfl-repo>/examples/workbuddy-agent-teams/plan.example.json ./wbteam-plan.json
$EDITOR wbteam-plan.json          # 关键：owns 必须两两互斥；mode 选 team 或 worktree

# 1) 预检：文件集重叠 ⇒ 拒绝并行启动（退出码 2），并给出官方降级建议
python3 <lfl-repo>/examples/workbuddy-agent-teams/wbteam.py \
        preflight --repo . --plan ./wbteam-plan.json

# 2) 落地：建 worktree/分支、生成契约与 prompt
python3 .../wbteam.py setup --repo . --plan ./wbteam-plan.json

# 3) 起会话
#    mode=team     ：在 CodeBuddy Code 里让 lead 建团队，把 .wbteam/spec/*/PROMPT.md 逐字喂给成员
#    mode=worktree ：每个 .wbteam/wt/<member>/ 起一个独立 CodeBuddy Code 会话，
#                    把对应 PROMPT.md 喂给它（跨会话协调靠人/脚本，不依赖 lead）

# 4) 交付后校验：谁越界改了别人的文件
python3 .../wbteam.py check --repo . --plan ./wbteam-plan.json

# 5) 合并闸：成员级 CI → 逐个合并 → 集成级 CI；冲突即停，失败可从 base 重放
python3 .../wbteam.py merge --repo . --plan ./wbteam-plan.json
```

`plan.json` 关键字段：

| 字段 | 含义 |
|---|---|
| `mode` | `team`（Agent Teams 原生，同目录）/ `worktree`（分支隔离 + 合并闸） |
| `members[].owns` | 该成员**唯一**授权修改的路径（目录或文件），两两必须互斥 |
| `members[].acceptance` | 非 LLM 可判的验收项 |
| `members[].tasks` | 该成员名下的任务（官方建议每人 5–6 个粒度） |
| `ci_command` | 集成级全量校验命令（如 `make ci-all`） |
| `ci_command_template` | 成员级作用域校验命令，`{scope}` 替换为成员 scope |
| `ci_each_merge` | 是否每合一个成员就跑一次全量 CI（严格，但对增量中间态常误报，默认关） |
| `ci_final` | 全部合完后跑一次全量 CI（跨成员一致性的最终闸，默认开） |
| `shared` | 共享路径：只能串行合并，禁止并行修改 |

---

## 4. 与上轮那份七层架构的对应

| 架构层 | 官方现状 | 本目录对应 |
|---|---|---|
| 任务分片 + 契约化输入输出 | ✅ 核心机制（靠人拆得对） | `plan.json` + `CONTRACT.md` + `PROMPT.md`（自包含契约） |
| 资源隔离 | ⚠️ 靠"不同文件集"规则；worktree 属另一形态 | `mode=worktree`：每成员独立 worktree+分支；`mode=team` 明确无隔离 |
| SSOT 版本化 / 写前校验 | ❌ 代码侧无 | `plan.json` 为唯一真值；`preflight` 写前校验；`check` 写后越界检测 |
| 非 LLM 验证器收敛 | ⚠️ plan approval 是 LLM 审 LLM | 成员级 CI + 集成级 CI + 冲突即停（`merge`） |
| 轮次/超时/预算硬约束 | ❌ 无显式上限 | **不解决**（只能看状态栏） |
| 全链路 trace + checkpoint 回滚 | ⚠️ 有状态栏与成员历史，无全局回滚 | 部分近似：每次合并从 base 重放，失败可丢弃分支重来（非真回滚） |
| 降级单 Agent | ✅ 官方明文建议 | `preflight` 重叠即拒绝并行（退出码 2）+ lead prompt 里的降级条件 |

---

## 5. 端到端自验

```bash
cd examples/workbuddy-agent-teams && python3 demo_e2e.py
```

在临时 git 仓库里跑完整编排，断言 8 个场景（当前实测 8/8 通过）：

| # | 场景 | 期望 |
|---|---|---|
| S1 | preflight：文件集互不重叠 | 放行（0） |
| S2 | preflight：文件集重叠 | 拒绝并行（2）+ 降级建议 |
| S3 | setup | 建出 worktree/分支，生成契约、成员 prompt、lead prompt |
| S4a | check：合规改动 | 放行（0） |
| S4b | check：成员越界改他人文件 | 拦截（1） |
| S4c | check（team 模式）：未授权改动 | 拦截（1） |
| S5a | merge：成员级 CI 全绿但集成后跨成员不一致 | 集成闸拦住（非 0） |
| S5b | 修复后重放 | 全绿，且集成结果含三方改动 |

S5a/S5b 是这套东西的核心价值：**每个成员自己的校验都通过，合并后整体仍然可能是坏的**
（例：writer 按旧 spec 写了 `svc-a=A1`，而 impl-a 已产出 `A2`）。成员级 CI 抓不到，
集成闸能抓到，且因为每次都从 base 重放，修复后重跑即可，不用手工回滚。

---

## 6. 这套东西**没有**解决的（别误用）

- **真·全局回滚**：官方 `/resume`、`/rewind` 不恢复成员。本目录只有"从 base 重放 + 丢弃分支"，不是 checkpoint 回滚。
- **轮次 / 超时 / token 预算硬上限**：官方没有，只能靠状态栏人工盯。
- **任务状态滞后**：官方已知限制，需人工改状态；`check` 只覆盖文件面，不覆盖任务状态机。
- **lead 角色不可转移、不可嵌套团队、一会话一队、成员权限 spawn 时固定**：产品限制，脚本绕不过。
- **成员不继承 lead 历史**：本目录用"契约落盘 + prompt 逐字复制"补，但仍是人工搬运；prompt 写不全就等于没写。
- **LLM 判验收标准**：本目录只保证 `ci_command` 这类非 LLM 闸可执行；`acceptance` 里写"代码质量好"这类仍需人判。

---

## 7. 出处与可信度

- Agent Teams（本文主要依据）：<https://www.workbuddy.ai/docs/cli/agent-teams> — 核对日期 2026-11-16
- Manual Parallelism / git worktrees：<https://www.workbuddy.ai/docs/cli/common-workflows>
- Dynamic Workflows：<https://www.workbuddy.ai/docs/cli/workflows>
- 专家团（工作台侧，另一套机制）：<https://www.codebuddy.cn/docs/workbuddymini/features/Expert>
- **不作能力依据**：检索中出现的《WorkBuddy 企业版 多智能体协作落地指南》（含向量时钟、CRDT 因果一致性、
  状态追踪面板、断点续跑 82%→98% 等数据）属代理商/社区投稿，官方文档无对应条目，本文未采信。
