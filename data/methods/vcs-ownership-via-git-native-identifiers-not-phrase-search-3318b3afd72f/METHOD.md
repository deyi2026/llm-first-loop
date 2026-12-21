---
method_id: vcs-ownership-via-git-native-identifiers-not-phrase-search-3318b3afd72f
name: vcs-ownership-via-git-native-identifiers-not-phrase-search
description: 续跑交接类任务里，未知量是版本控制状态——『领先提交是否已在上游/属于谁』『工作树脏改动属于哪个分支』——时，证据面是 git 自身元数据，不是任务语料。已打印的 git log 输出本身就是寻址面：subject 内嵌 lane/receipt 标识、origin/main 侧同 subject 成对出现提示同内容异 SHA、receipt 文件名点名 GOAL/lane。用 git 原生查询裁决：diff --stat NAMEONLY、patch-id/git cherry、--grep、路径限定 log --all，再沿提交点名的治理账本（receipts/*.json、lanes.jsonl、gh pr list）补 owner。交接文本对未知量的措辞不是全文检索 token：语料/事件流里只有交接自身的回声，还烧超时预算（本集 search_files 60s 超时、archive 命中的是过期快照、ls/find 全目录枚举零增益）。
aliases: 本地比远端多出来的提交怎么处理, 提交是不是上游已经有了, 未提交改动归到哪个分支, 同内容不同SHA的提交判重, 交接清单别当搜索词全文搜
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5afccd41-1e22-4c1c-94f1-f8d9a82f4927:594:2ebb1e5843bad963c626
evidence_refs: learning:learn:74470ebebe95
created_at: 2026-12-21T22:31:23.344092+08:00
updated_at: 2026-12-21T22:31:23.344092+08:00
---
## Trigger
从交接/handoff 状态接手含『未做』清单的续跑指令（如『按建议执行』），需要裁决提交/改动的版本控制归属——本地领先提交是否已在上游等价存在、真未合项的 owner 是谁、工作树脏改动属于哪个分支——时。

## Discriminator
进入搜索前已可见：git log 输出内嵌答案地址——领先提交 subject 自带 lane/receipt 标识（『merge receipt lane-xxx -> main』），origin/main 侧存在同 subject 提交（同内容异 SHA 对），receipt 文件名点名 GOAL/lane；而交接文本对未知量的措辞（『N 个领先提交』『脏项归位』）在语料/事件流中只可能命中交接自身的回声。前者把『N 个未知提交』缩成逐条 git 原生可验问题，后者是无信息 token。

## Short path
- 读 handoff state，把『未做』项转成明确未知量：每个领先提交=是否已在上游等价存在/真未合/owner 是谁；每条脏路径=属于哪个提交/分支
- git log origin/main..main + git diff --stat（含 NAMEONLY）一次取回提交清单、subject 内嵌 lane/receipt 标识与变更文件清单
- 等价裁决走 git 原生：对 subject 重复对跑 patch-id/git cherry 或 origin/main --grep，分出『等价重复已在 origin』与『真未合』
- 沿提交自身点名的账本面（governance receipts、lanes 账本、gh pr list --head）读真未合 lane 的 owner 与状态
- 脏项归位：对关键路径跑路径限定 git log --all -- <path> 定位拥有提交，逐文件 hash 比对后再 restore/删除重复副本
- 汇总三类结论（等价重复/真未合+owner/待 owner 决策），未决项投递确认请求；不执行 push/reset/merge

## Stop conditions
- 全部提交与脏路径归入三类之一：等价重复、真未合且 owner 已识别、待 owner 决策且已投递确认请求
- 归属事实已由提交元数据+点名账本双重佐证，停止扩展搜索
- 到达 owner 决策边界（push/reset/merge）即登记并停止执行

## Verification
- 每个等价重复结论必须附 origin 侧对应提交或同 subject/patch-id 证据，不接受『看起来一样』
- 真未合结论附变更文件清单与账本/PR 面佐证（lane 状态、有无对应 PR）
- 脏项清理前后 porcelain 计数与逐文件 hash 比对留档，删除仅限已确认拥有分支的重复副本

## Counterexamples
- 未知量不是提交/改动归属，而是『某机制在哪实现/某记录内容是什么』→ 走定义面或直读账本，本卡不适用
- 提交被 squash/改写，subject 与内容都无法与上游建立等价 → 不可仅凭 subject 判等价，需内容 diff 或直接问 owner
- 交接短语已点名具名文档/路径 → 沿具名 provenance 直读即可，既不需要 git 元数据裁决，也不需要泛语料搜索
