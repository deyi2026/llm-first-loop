---
method_id: lossless-absorption-and-residue-adjudication-before-own-lane-release-0f58d480d881
name: lossless-absorption-and-residue-adjudication-before-own-lane-release
description: 作为被后继组合接管的 lane 属主，收到『确认无损接管并合法释放自己重复占用』类任务时：路径登记面完整只是必要条件，不构成释放依据。按三层裁决——提交层（base..HEAD 是否为空）、路径层（登记路径对后继求 MISSING）、内容层（逐路径哈希+行级 diff）；每条差异分类为：后继超集=无损、后继改写但有可归因演进留痕=有意取代、我方独有行无对应=未覆盖。工作树中未登记的脏文件单独裁决：用 mtime 对照上游已合并取代提交的时间线+与 main 提交版的行数方向，判陈旧残留（保留不删）或未竟工作。全部有归属才用 expected_version 关闭自己的 lane；否则不关，输出精确未覆盖项与各自归属。释放依据是『自身重叠硬阻断后继闸门』，不依赖后继自身终态。
aliases: 关掉自己分支前怎么确认改动没丢, 被整合分支接管后敢不敢关自己的lane, 脏文件是陈旧残留还是没做完, 路径登记都在里面就等于无损覆盖吗, 字节级差异逐条取证再释放占用, 接管完整性核查后正规关闭自己
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6944:7f3c036f803d899a2d4d
evidence_refs: learning:learn:5f9394f23786
created_at: 2026-12-07T20:00:24.418917+08:00
updated_at: 2026-12-07T20:00:24.418917+08:00
---
## Trigger
受管多 lane 仓库中，自己是某非终态 lane 的属主，任务声称本批工作已被后继组合接管（后继登记路径数远大于本 lane），要求核验无损后释放自己的重复占用；账本回执显示本 lane head_sha/verify_ref 为空、登记路径集远小于后继，且 worktree 存在 dirty 项（含未跟踪文件）。

## Discriminator
当时在手事实即可分流出四条互斥分支，无需宽枚举：(1) base..HEAD 为空 ⇒ 提交层不可能丢失，争议只在工作树字节；(2) 路径级 MISSING=[] 不等于无损——porcelain 脏项数超过登记路径数、且若干注册路径字节哈希不同 ⇒ 必须下探内容层逐条 diff；(3) 每条差异路径的 diff 本身自分类：后继行数超集=无损、后继改写但带演进注释/提交留痕=有意取代、我方独有行无对应=未覆盖；(4) 未登记脏文件：我方 mtime 早于上游已合并的取代提交、且 main 提交版行数远大于我方 ⇒ 陈旧残留而非未竟工作。

## Short path
- 读自己 lane 账本行（version/status/head_sha/verify_ref/登记路径）与后继登记面，拉取关闭入口正式 schema
- git 核 worktree：HEAD 是否等于 base、base..HEAD 是否为空、porcelain 全量清单（含未跟踪项）
- 路径层：登记路径对后继路径集求 MISSING；同时逐路径字节哈希比对，分出 equal/differ 两桶
- 内容层：对每条 differ 路径做行级 diff 并三分类——超集/有意取代（须指认到具体注释或提交留痕）/我方独有行=未覆盖
- 未登记脏文件单独裁决：查哪些非终态 lane 登记了它；比对我方 mtime 与上游已合并取代提交时间，并与 main 提交版做行数方向比对→判陈旧残留（保留不删并报告）或未竟工作
- 核释放行动理由：自身登记路径重叠是否硬阻断后继合并闸（引用闸门代码行）；后继自身非终态（待修复/verify_ref 空）不阻断释放，但未结算项如实转报归属；确认自己是 owner 后用 expected_version CAS 关闭自己的 lane
- 输出：已释放声明（不宣称合并 main）+精确未覆盖项清单（各带归属 lane/owner/状态）+边界声明（未删文件/未触碰他 lane）

## Stop conditions
- 三层证据全部裁决完毕且无未覆盖项→执行关闭并停止核实，不再『再确认几个』
- 出现任一未覆盖项（MISSING 非空、独有提交、我方独有行无取代留痕、脏文件判为未竟工作）→不关闭，转最小合法接续/移交报告
- 每个分类都已有权威回执（账本行/git 回执/diff 回执）落表支撑→停止追加核验
- 任何变更回执失败→停止后续变更，按已有证据报告

## Verification
- 每条『有意取代』分类可指认到逐字 diff 与具体演进留痕（注释/提交），非遗漏断言
- 关闭回执显示 version 前进、status 为预期终态、owner 为自己，与关闭 reason 一致
- 报告中每个未覆盖项都带归属 lane 与当前状态，可由其属主独立验证；未删除任何文件，head_sha/verify_ref 为空的事实与『未宣称合并』一致
- 未触碰非本 lane 的任何对象；声称的边界逐条与回执对应

## Counterexamples
- 登记路径 MISSING 非空（后继确实未含某路径）→不是无损接管，本方法不得用于关闭；先抢救/移交该路径
- base..HEAD 非空（存在独有提交）→提交层已有丢失风险，不得按本方法直接关闭
- 未登记脏文件的 mtime 晚于上游已合并的取代提交，或 main 提交版反而更小→可能是未竟工作而非残留，不得判陈旧
- 差异路径中我方独有行承载某契约而后继无替代实现且无演进留痕→判未覆盖，不关闭
- 后继已终态且我方路径字节全等、worktree 干净→无需逐条 diff，按常规流程关闭即可；本方法的深度裁决在此是过度动作
