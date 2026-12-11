---
method_id: write-freeze-compliance-proof-via-empty-write-receipt-and-foreign-state--56fc5a8573c5
name: write-freeze-compliance-proof-via-empty-write-receipt-and-foreign-state-preserve
description: 收到『停写＋保全现场＋交接』型纠偏令后，合规报告由机械回执构成而非叙事声明：第一步先读写侧审计回执确立本 Run 写入足迹。回执为空（已写路径=0、越界=0）这一事实随即成为判别器——此后 git status 等只读盘点观察到的任何脏状态（未暂存删除、他人暂存条目）必然非本 Run 产生，唯一正确动作是原样保全并披露归属依据，绝不 restore/clean/commit（这些本身就是被禁写入）。现状问题用定点权威面只读读取并附出处；没读到的面显式列入『未核验』，不做估算；交接改动逐条标注『未实施』后收口。
aliases: 停写交接怎么证明自己没写过, 工作树里的删除不是我做的怎么报告, 冻结期间看到未提交改动要不要恢复, 只读审计报告怎么写才可信, 保全现场别动别人的改动
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3497:45d6eb8795e19193b278
evidence_refs: learning:learn:38abf5cd0c2b
created_at: 2026-12-02T12:47:52.680353+08:00
updated_at: 2026-12-02T12:47:52.680353+08:00
---
## Trigger
纠偏/派工指令冻结一切写入，要求回报『当前实际写入状态＋未提交文件＋现状/守卫证据』后明确停写并交接，同时要求不影响他人（业务 owner）在途交付。

## Discriminator
写侧审计回执显示本进程已写路径集合为 0、越界写入为 0，且该回执在盘点工作树之前/独立取得——因此后续观察到的每一条工作树脏状态都不可能由本 Run 产生，只能归类为『外来/前序状态：保全＋披露』，排除 restore、清理、追查删除者等动作分支。

## Short path
- 先解『我写了什么』：读写侧审计回执（verify_path_scope 类），拿到已写路径集合与越界计数
- 再解『现场有哪些未提交状态』：对被点名工作树/主工作区跑 git status --porcelain 只读盘点
- 用第 1 步的空回执逐条归属：所有脏条目=外来/前序状态 → 原样保全并披露，不做任何恢复/清理/提交
- 对被点名的现状问题（分级接线、守卫缺口）按 origin/main 等权威 ref 定点只读读取源码并附出处
- 报告分三段收口：带出处的已核验事实 / 显式『未核验』清单（不做估算）/ 标注『未实施』的交接清单；停写结束

## Stop conditions
- 写入足迹回执、未提交清单、现状证据三类齐备且全部只读取得 → 收口回报并结束
- 某证据面读取被打断或不可达 → 该项降级为显式『未核验』条目，不为它重试或扩大搜索范围

## Verification
- 每条『本 Run 未做 X』声明都对应一条机械回执（已写集合=0、porcelain 原样、无 commit/push/reset）
- 每个脏状态条目都附归属依据：写入回执为空 ⇒ 非本 Run 产生
- 报告显式三分：带出处已核验事实 / 未核验清单 / 未实施交接项，三者不互相冒充

## Counterexamples
- 写入回执非空（本 Run 确有写入）：脏状态须逐条对账已写路径集合归属，不能一律推给『他人』；违规写入必须如实上报而非掩盖
- 用户要求的是修复/清理现场而非保全：恢复与清理本身即被要求的写入，『保全外来状态』规则不适用
- 现场由并发活跃写者持续产生变化：单次 porcelain 快照不足以归属，需先取活跃写者/锁持有证据再下归属结论
