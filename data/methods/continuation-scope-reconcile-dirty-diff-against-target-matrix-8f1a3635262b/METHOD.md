---
method_id: continuation-scope-reconcile-dirty-diff-against-target-matrix-8f1a3635262b
name: continuation-scope-reconcile-dirty-diff-against-target-matrix
description: 『补完 P1 项……并提交』这类简短增量请求点名具体功能，且首轮 git status 显示未提交改动恰好集中在同域模块时，两张桌上已有的牌足以定scope，无需泛化扫荡：① dirty diff 是已完成工作的进度台账（docs 部分的 diff 用文字逐条描述已实现行为）；② 请求里的功能描述短语是搜 docs 的精确检索键，而『P1-1』类通用优先级 token 只命中陈旧回执、是噪声。顺序：读 diff 建 done-set → 用原样功能短语定位含前后状态对照的权威目标文档 → 『目标态条目 − 已在 diff 中』即待办清单 → 只实现差额、测试、提交。已实现行为不重做，陈旧回执不烧轮次。
aliases: 未提交改动就是进度清单, 接手在途工作怎么判断还剩什么没做, 拿用户点名的功能词去搜方案文档, diff 里已有的行为不用重做, P1 编号查不到文档改用功能描述
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:291:d293edb6d3538af445cf
evidence_refs: learning:learn:2a19110d328e
created_at: 2026-12-20T21:41:38.290299+08:00
updated_at: 2026-12-20T21:41:38.290299+08:00
---
## Trigger
简短增量/续做型请求（点名若干具体功能并要求最后提交），且开局 git status 显示未提交修改集中在与这些功能同域的模块（路径与功能域吻合）

## Discriminator
第一轮即可见的三个事实：(1) dirty 文件路径与请求功能域吻合 ⇒ 同一工作流的在途延续；(2) docs 的 diff 已逐条用文字命名已实现行为 ⇒ diff 即 done 台账，优先级编号不是进度的唯一载体；(3) 请求含可逐字 grep 的功能短语，而 P0-1/P1-1 通用 token 命中 21/21 全是陈旧 receipts ⇒ 功能短语是检索键、通用 token 是噪声

## Short path
- 跑一次 git status --short：确认未提交簇集中在功能域模块，同时确立『这是续做』与后续检索域
- 读 git diff（先 docs 部分）：抽取已实现行为清单作为 done-set
- 把请求中逐字出现的功能短语作为精确检索键在 docs/ 内 grep，定位含改动前/改动后对照矩阵的权威目标文档
- 读目标文档，用目标态条目减 done-set 得待办清单；此后只沿该清单实施，不再发起宽搜索或全目录枚举
- 跑对应用例套件 → 在功能分支提交；报告把每个点名功能溯源到 done-set 或待办清单

## Stop conditions
- 请求点名的每项功能都已归入 done-set 或待办清单且各有出处，发现阶段即结束
- 目标文档已定位并与 diff 对账完成后，不再重复扫描/换措辞检索
- 测试通过且提交落在功能分支后收尾

## Verification
- 每个点名功能都能指向 diff hunk / docs diff 原句或目标文档条目作为出处，无重复实现
- 对应用例套件全绿，提交存在且在功能分支上
- 决策依据中不含来自通用优先级 token 扫荡的陈旧 receipts 命中

## Counterexamples
- 工作树是干净的（无未提交修改）⇒ 不是续做任务，不存在 done 台账，应直接从需求/目标文档出发，不得强行做『目标−diff』减法
- 未提交改动的域与请求功能不吻合（如改动是数据回执而请求是终端界面）⇒ diff 是他人在途工作，不能当作本次请求的 done 台账
- 功能短语本身过于通用（docs 命中数百处）或仓库不存在含目标态的权威文档 ⇒ 改走需求文档或向用户确认，不得硬凑 scope
