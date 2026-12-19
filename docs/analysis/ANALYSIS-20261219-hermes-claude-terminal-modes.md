# 终端模式对比：Hermes / Claude Code → LFL CLI 对齐记录

Date: 2026-12-19 (host local). Scope: 只读观察本机已安装 CLI/TUI 与源码，随后在 LFL
工作树内实现显示层对齐；没有切换运行中的部署，也没有调用模型生成内容。

## 1. 观察对象与证据

| 对象 | 版本 / 入口 | 证据 |
| --- | --- | --- |
| Claude Code | v2.1.204（`claude --version`），`~/.local/bin/claude` | tmux 140x36 实机截屏：主题选择、安全提示、工作区信任、欢迎卡片、输入区/页脚、`/` 命令菜单、`/help` 与 `/status` 分页对话框、`?` 快捷键浮层、运行中 spinner 与 `API error · Retrying in 58s · attempt 1/10` 重试行；`claude --help`。未获得模型回答（重试期间 Esc 中止）。 |
| Hermes | Agent v0.20.6 (2026.8.27)，`hermes --cli` 实机；`hermes --tui` 的 ui-tui 源码 | `hermes --cli` 的 tmux 140x36 截屏（横幅、底部状态栏、`❯` 输入行、`/help` 分类与分页）。`hermes --tui` 在当前沙箱因 `npm install` 失败未能启动，因此 TUI 能力只引用 `~/.hermes/hermes-agent/ui-tui` 源码（README、appChrome.tsx、prompts.tsx、messageLine.tsx、thinking.tsx、todoPanel.tsx 等），未冒充实机运行。 |
| LFL CLI | 工作树 `src/llm_loop/terminal/*`（改动前） | 140x36 tmux 截屏：一行 `LFL · session <id> · /help · /keys · /exit`；`你 >` 输入行；底部状态行 `3b82b0b4 · Enter send · C-j newline · F1 keys · model: unreported · auto`。 |

## 2. 对比矩阵

| 维度 | Claude Code 终端 | Hermes（`--cli` 实机 / `--tui` 源码） | LFL 改动前 | LFL 改动后 |
| --- | --- | --- | --- | --- |
| 启动信息 | 圆角卡片：版本、logo、Welcome back、模型与计费、cwd；右侧 Tips / What's new | 方框 banner：模型/Provider、cwd、Session、可用 Skills 列表；欢迎语与 tip | 一行 session 与命令提示 | 圆角 Panel：版本、session、model、cwd、theme，右侧 Tips（窄于 84 列自动单列）；plain 仍为原一行 |
| 输入区 | 上下横线、`❯` 提示符、多行编辑、`\`+Enter 换行、粘贴图片 | 横线 + `❯` + 提示占位；`Ctrl+J`/`Alt+Enter`/`\\+Enter` 多行；`/` 与 `@` 补全 | `你 >` + prompt_toolkit；`/`、`@` 仅在 Tab 后出现 | `❯` + 顶部分隔线；`/` 与 `@` 随输入显示带说明的补全菜单 |
| 页脚/状态栏 | 左：模式 `⏸ manual mode on`、`esc to interrupt`；右：`● high · /effort`；`? for shortcuts` | 状态规则：`⚕ 模型 │ ctx 用量条 │ 时长 │ ⏲`；按宽度渐进裁剪 | 单行：session 前缀 · 模式 · F1 keys（宽屏追加模型/主题） | 左侧实时阶段/耗时/中断提示，右侧模型 · 主题 · F1 keys；窄宽自动降级追加 |
| 运行中反馈 | `✻ Tempering…` 旋转动词 + tip；页脚切到 `esc to interrupt`；错误重试行 | 思考态与工具 trail（thinking.tsx）、loaders 动画、队列预览 | 仅流式正文 + 工具 stderr 行；无阶段/耗时 | 底部状态行：`✻ Thinking… 1.2s · Ctrl+C interrupt`，工具阶段切换为 `tool <name>`，Writing，settle 后 `✔ run settled · 3.6s` 并停止周期刷新 |
| 工具调用展示 | 结构化 `⏺ Tool(...)` 与 `⎿` 结果行、内联 diff 着色 | `ToolTrail` 折叠/展开、工具 token 统计、todoPanel | `[tool <name>: stated]` 文本 | TTY：`⏺ <name>` 与 `  ⎿ <name> · status · 12ms · 345 chars`；仍不打印 args_summary；plain 保持旧文本 |
| 审批 | 工具调用内嵌确认框（允许的选项随策略） | `⚠ approval required` 双线框 + 编号选项：Allow once / Allow this session / Allow always / Deny | 纯文本打印工具和完整参数 + `prompt(... [y/N; Esc denies])` | 带边框黄色审批面板：完整工具名与参数自动换行不截断；语义仍为默认拒绝、仅 y/yes 批准 |
| 命令/帮助 | `/` 菜单含说明；`/help` 分页；`?` 快捷键浮层 | `/` 补全；`/help` 分类分页；Ctrl+P 命令面板 | `/palette` 可选中插入；`/help` 纯文本 | 输入 `/` 立即展示带说明菜单；`/status` 新增会话/模型/工作区摘要；Enter 可接受并提交完整 `/命令` |
| 会话/模型选择 | `/resume` picker、`/config`、`/status` 分页 | SessionPicker、模型 picker、skillsHub、pluginsHub、多类 overlay | `/sessions` 文本、`/resume FULL_ID`、`/model` 文本 | 本轮未改（保留现有文字入口与 `/model` 命令） |
| 状态/上下文 | `/context` 彩色方格、`/status` Usage/Stats | `/context` 用量条与分类明细、`/status` | `/tasks` JSON、`/status` 原先不存在 | 新增文字 `/status`（session/model/workspace/theme/input/messages），未引入 token 预算推断 |

## 3. 本次落地的对齐（LFL 工作树）

- `src/llm_loop/terminal/chrome.py`（新增）：`print_welcome` 增强 TTY 欢迎卡片；宽屏双列、
  窄屏单列；`NO_COLOR`、`--plain`、非 TTY、`TERM=dumb` 回退原一行契约。
- `src/llm_loop/terminal/editor.py`：
  - `❯` 提示符 + 分隔线；底部状态行左右对齐模型/主题/F1 keys。
  - `/`、`@` 补全随输入显示（`complete_while_typing=True`，`CompleteStyle.COLUMN`），
    同时关闭 `enable_history_search`（prompt_toolkit 会因此禁用边打边补全；Ctrl+R 原生
    历史搜索仍可用）；Enter 对唯一/选中的斜杠命令先补全再提交，`@` 路径仍只补全不提交。
  - 运行阶段跟踪：`Thinking` / `tool <name>` / `Writing`、已用时间与 `✔ run settled`；
    仅 run active 时由 250ms ticker 触发刷新，settle 后停止。
- `src/llm_loop/terminal/presentation.py`：新增可选 `phase_hook` 与 TTY 工具状态行
  `⏺`/`⎿`（仅展示工具名、状态、耗时、字符数，仍剔除 `args_summary`，不改变 JSONL 协议）。
- `src/llm_loop/terminal/approval.py`：带边框审批面板，完整保留参数内容；
  批准语义不变（默认拒绝、y/yes 才放行、Esc/EOF 拒绝）。
- `src/llm_loop/terminal/shell.py`：启动调用欢迎卡片；接入 `phase_hook`；新增 `/status`。
- `docs/cli.md`：同步增强 TTY 显示契约与 /status。

## 4. 尚未对齐（明确边界）

- Claude 的内联彩色 diff、语法高亮流式代码块、上下文用量方格 `/context`、plan/权限模式、
  `/resume` 选择器、消息回退、todo 面板、图片粘贴、`!` shell 模式与多选项持久审批
  （allow session/always）本轮没有实现；LFL 审批仍为二元一次授权。
- Hermes TUI 的浮层体系（model/session/skills/plugins picker、pet、queue 编辑）未移植；
  LFL 的下一轮草稿预输入、只读全屏记录浏览与 29 动作键位表保持不变。
- 运行中的 CLI 进程若仍指向旧 release，需重启/重新部署后才会显示新界面；本轮只改
  工作树源码并完成测试，没有发布或重启服务。

## 5. 验证

- 新增 `tests/unit/test_terminal_claude_alignment.py`（7 项）：plain 回退、欢迎卡片、
  运行阶段状态行、TTY 工具行不泄参数、phase hook、`/status`、审批面板完整参数。
- 本地验证（PYTHONPATH=src）：终端相关 17 个测试文件（含新增 7 项）238 passed / 1 skipped；
  `ruff check src/llm_loop/terminal/` 通过；`tests/unit/test_arch_guards.py` 53 passed
  （含 function_lines 棘轮：`interactive_session` 维持 181 行）。
- 真 PTY tmux 截屏复核：欢迎卡片、`/` 说明菜单、`/hel`+Tab/Enter 提交 `/help`、
  运行中 spinner/阶段/耗时、settle 行、`⏺`/`⎿` 工具行、审批面板。
