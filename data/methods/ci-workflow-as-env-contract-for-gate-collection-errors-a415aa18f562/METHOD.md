---
method_id: ci-workflow-as-env-contract-for-gate-collection-errors-a415aa18f562
name: ci-workflow-as-env-contract-for-gate-collection-errors
description: 本地提交门禁（声称与 CI 等价）在测试收集阶段成批报错、且报错文件属于改动集之外（常为新合入）的子系统时：第一未知量不是『怎么让测试跑过去』，而是『环境缺了什么、CI 认为环境应该是什么』。先从回执拿逐字根因并核对改动文件自身检查段以完成归因；再把门禁声称等价的 CI workflow 定义当作环境合同——取精确依赖规格（pinned 版本＋安装命令），装进门禁脚本实际选用的解释器，复跑 CI 同款版本断言，最后只对失败子系统 collect-only 验证。全程不做盲目重跑、不 --ignore 绕过、不凭感觉装 latest。
aliases: 测试收集错误先分类环境还是回归, 本地门禁缺依赖该装哪个版本, 去 ci.yml 抄官方安装命令, 新合入的测试面把门禁跑挂了, 别 ignore 报错测试目录先查根因
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1540:51ca2f8e01d22cac3f69
evidence_refs: learning:learn:266306ab8b9a
created_at: 2026-11-29T00:44:43.537565+08:00
updated_at: 2026-11-29T00:44:43.537565+08:00
---
## Trigger
本地门禁/提交门禁在 pytest collection 阶段成批报错（如 16 errors during collection），报错文件属于与本任务改动无关的（往往是 origin 新合入的）测试子系统，且该门禁声称与仓库 CI 等价。

## Discriminator
失败当时已可见两条事实：① 错误是收集/导入级（ModuleNotFoundError 类）而非断言失败，且集中在改动集之外的具名测试文件 → 『环境缺口而非回归』假设优先；② 门禁自认与 CI 等价，而 CI workflow 源文件中显式声明了该子系统的依赖规格（精确版本＋安装命令＋版本断言）→ 『环境应然状态』的权威出处是 CI 定义本身，而非猜测或 latest 版本。

## Short path
- 从失败摘要先分类：收集/导入级错误＋失败文件在改动集外 → 立『环境缺口而非回归』假设，明确不做盲目重跑、不用 --ignore 绕过
- 读门禁回执坐实两件事：逐字根因（具体缺哪个模块）；改动文件自身的静态检查段零红（支撑归因证据）
- 解未知量『该装什么』：grep 门禁声称等价的 CI workflow 定义，取官方精确规格（依赖名＋pinned 版本＋安装命令＋版本断言）
- 解未知量『装到哪』：读门禁脚本的解释器选择逻辑（如 worktree .venv 优先/回落链），定位它实际运行所用的解释器
- 按 CI 同款命令与精确版本装入并复跑版本断言；对失败子系统 collect-only 验证 0 errors 即停止，交接全量重跑命令而非本地重跑门禁

## Stop conditions
- 逐字根因已从回执确认（缺的依赖已具名），且改动集归因已由改动文件自身检查段的证据支撑
- CI workflow 给出与失败依赖匹配的精确安装规格（含版本断言）
- 依赖已装入门禁实际选用的解释器，且 CI 同款版本断言通过
- 失败子系统 collect-only 收集 0 errors——此时停止诊断，不本地重跑全量门禁

## Verification
- 版本断言与 CI 逐字一致：用 CI 原文同款安装命令与精确版本检查（非仅『能 import』）
- 对失败子系统做有界 collect-only：收集数 >0 且 errors=0
- 归因证据链完整：改动文件自身静态检查段零红 + staged 改动与失败前一致（git status），旧失败回执保留可追溯

## Counterexamples
- 失败测试在改动集内、或 traceback 是断言失败而非导入失败：这是真回归，应修代码而不是装依赖、更不能借环境改动掩盖
- 仓库没有 CI workflow 声明该依赖，或该门禁并不声称与 CI 等价：CI 文件不再是权威合同，需从 pyproject extras/环境文档推导或询问，不能硬套
- 失败是 flaky/timeout 类瞬态而非确定性导入错误：先复跑分类复现条件，装依赖反而引入无关变量
- 门禁按设计用 marker 或声明门禁把该子系统排除在本地运行之外：此时缺依赖不构成需要修复的错误，补装反而扩大本地执行范围
