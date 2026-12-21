---
method_id: cli-launch-via-declared-entry-point-not-token-sweeps-7e3340d4d6c7
name: cli-launch-via-declared-entry-point-not-token-sweeps
description: 任务要求启动/运行当前工作区项目自有的 CLI 且调用命令未被直接给出时，『如何调用』的权威答案在项目声明面：根目录打包清单的 [project.scripts]/console_scripts 段一次给出命令名与入口模块，venv bin 与 which 一跳确认启动器位置——两三次有界读取即可，全程无需树级搜索。通用 token（cli/lfl 等泛词）的文件名/内容搜索在充满 vendored 依赖与历史文档的工作区必然被噪声占据并截断；判别信号：首个宽搜索回执已被第三方路径与历史文档淹没且截断 ⇒ 立即弃用搜索类、切换到声明面，而不是换参数重试同一搜索类。
aliases: 怎么启动这个项目的命令行工具, pyproject里定义的启动命令, console_scripts入口在哪, 搜索命中全是第三方库噪音, 全库搜关键字找不到入口
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b63978ff-d9ea-4e7f-a98d-11c3b84bf0ef:4:d377f630bb5d5e9a5bd0
evidence_refs: learning:learn:fda613bdf4d1
created_at: 2026-12-19T20:01:52.684379+08:00
updated_at: 2026-12-19T20:01:52.684379+08:00
---
## Trigger
用户/任务要求启动、运行或验证当前工作区项目自有的 CLI/可执行入口，且调用命令未被直接给出；工作区树庞大且含 vendored 依赖、虚拟环境、历史文档或克隆目录，token 级搜索先天高噪。

## Discriminator
首个宽搜索的回执（在继续第二次搜索之前就已可见）：文件名搜索命中被第三方 vendored 路径（site-packages、.venv*、克隆目录）与历史文档占据，且在 50 条处截断——说明该通用 token 无法把搜索空间缩到本项目入口；同时『项目如何定义自己的可执行入口』存在专属权威声明面（根目录打包清单的 [project.scripts]/console_scripts、venv bin 启动器），它不依赖任何内容反推，宽搜索在结构上就不可能比直接读声明面更准。

## Short path
- 未知量=本项目定义的 CLI 命令名与入口模块：ls 工作区根（有界，一两百项）识别 pyproject.toml/setup.py 等打包清单，直读其入口声明段。
- 未知量=该命令是否已安装、启动器在哪：which <命令名> 或 ls venv bin/<命令名> 验证真实可执行文件。
- 未知量=『新版』对应哪个代码根与启动前置：沿根目录清单里已见的 release 快照目录与 git log 对齐目标版本；对入口模块做窄读取（grep 启动/注册逻辑）确认 env 文件、PYTHONPATH 等前置要求。
- 按显式前置启动（env 文件、代码根路径），期间不做任何树级文件名/内容搜索。
- 用进程登记回执（pid/generation/identity 匹配）确认新进程存活后停止。

## Stop conditions
- 打包清单已给出命令名与入口模块，且 venv bin 中确认启动器存在——入口未知量已解决，停止发现。
- 启动回执/进程登记显示新进程存活且 identity 与目标部署匹配——任务完成。
- 搜索类已被彻底放弃：不再发起任何文件名/内容 token 扫描。

## Verification
- 所启动命令与打包清单声明的 entry point 逐字一致（命令名与入口模块对得上）。
- 存活证据来自 flock 见证的进程登记回执（pid/generation/identity 匹配），而非目录里残留的旧 JSON 文件——登记语义明确：陈旧文件与复用 PID 不算活证据。
- 启动前置（env 文件路径、代码根）与 loader 实际读取逻辑核对过，而非按默认路径猜测。

## Counterexamples
- 未知量是精确且稀有的标识符（某函数/字段名）：内容搜索本身就是正确第一步，勿因本方法放弃搜索。
- 修复目标已可具名的代码产物簇（源码+单测+文档）：词根文件名检索一次拿全簇更优，声明面路线不覆盖它。
- CLI 不由当前工作区定义（全局安装的第三方工具、根目录无打包清单）：声明面不存在，应走 which/包管理器元数据路线。
- 首个搜索回执干净（命中少且高度相关，如小仓库或专属命名）：继续搜索类是合理策略，不触发切换。
- 用户要找的是文档/历史记录而非可执行入口：文档密集命中是信号不是噪声。
