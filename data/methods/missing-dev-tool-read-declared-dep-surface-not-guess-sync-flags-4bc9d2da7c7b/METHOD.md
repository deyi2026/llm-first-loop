---
method_id: missing-dev-tool-read-declared-dep-surface-not-guess-sync-flags-4bc9d2da7c7b
name: missing-dev-tool-read-declared-dep-surface-not-guess-sync-flags
description: 声明式包管理（uv/pyproject/lockfile）项目中，环境已就位但运行报缺开发工具（如 No module named pytest）时，第一未知量是『该工具被声明在哪个依赖面』——基础依赖、optional-dependencies(extra)、dependency-groups 对应不同安装 flag，逐个换 flag 等于枚举。失败后先做一次 grep 声明面（pyproject 的 extras/groups 段、uv.lock 的 marker、仓库 CI 引导脚本的安装命令），再按命中面精确安装。附带机械事实：`cmd | tail` 链式回执的 exit code 属于 tail（假绿），成败判定以输出文本为准。本集默认 sync 与 --all-groups 两次失败尝试可由一次 grep 命中 extra=='dev' 消除。
aliases: No module named pytest 怎么解决, uv 装不上 dev 依赖, --all-groups 装不到 pytest, worktree 测试环境从零搭, extra 和 group 有什么区别
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:1001:f710edd0c125c3c35656
evidence_refs: learning:learn:62fb751b763a
created_at: 2026-11-29T15:13:04.014752+08:00
updated_at: 2026-11-29T15:13:04.014752+08:00
---
## Trigger
声明式包管理项目里，sync/安装成功、解释器路径正确，但运行报缺开发工具（No module named pytest 等）；或需要在干净 worktree 从零重建可跑测试的环境时。

## Discriminator
缺失工具所属的依赖面是本地已声明的事实，失败当时即可读取：pyproject.toml 的 [project.optional-dependencies]/[dependency-groups] 段、uv.lock 中该工具行的 marker（如 extra == 'dev'）、仓库自己的 CI 引导脚本如何装依赖——三者都在仓库内，一次 grep 即命中，无需猜测 flag 变体。

## Short path
- 确认解释器/venv 路径正确（预检回执或 pyproject/uv.lock 所在目录），排除环境错位
- 首次 No module named X 后，先一次 grep 声明面：pyproject 的 extras/groups 段 + uv.lock 的 X 行 + CI 引导脚本的安装命令；未知量只有一个——X 在哪个依赖面
- 按命中面精确重跑安装（extra→--extra/--all-extras；group→--group/--all-groups；基础依赖→默认 sync）
- 安装后用 import 探针或直接跑目标命令确认，再进入测试本身；链式命令带 `| tail` 时以输出文本（passed 数、No module named）判定成败，不采信被吞掉的 exit code

## Stop conditions
- grep 声明面已命中工具所属段（extra/group/基础依赖）→ 停止尝试 flag 变体，按面精确安装一次
- 安装后 import 探针通过 → 环境未知量关闭，转入测试任务本身
- 声明中根本不存在该工具 → 停止换 flag，改为补声明（加入 dev extra/group）或向用户确认

## Verification
- grep 输出显示该工具位于哪个声明段，且 uv.lock 存在对应 marker，flag 选择有声明依据
- 重跑安装后 import 探针（.venv/bin/python -c 'import X'）或目标命令真实成功
- 链式管道回执以输出文本判定成败，exit code 与输出不一致时以输出为准
- 测试计数与命令口径一致（如 -k desktop 的 passed 与 deselected 总数对得上）

## Counterexamples
- 非声明式项目（裸 venv + 手动 pip，无 pyproject/lockfile）：没有声明面可读，直接安装即可，本方法不适用
- 缺失的是运行时基础依赖：默认 sync 本应装上，此时未知量是环境错位或同步失败（解释器指错、venv 建在别处），不是安装面
- 报错为版本冲突或解释器版本不符：不是缺工具，换安装 flag 无效，应查版本钉死与环境
- CI 引导脚本明确使用其他安装器（poetry install / pip install -e '.[dev]'）：照抄项目自己的引导姿势，不要套用 uv flag
