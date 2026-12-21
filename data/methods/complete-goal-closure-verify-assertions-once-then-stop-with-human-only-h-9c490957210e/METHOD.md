---
method_id: complete-goal-closure-verify-assertions-once-then-stop-with-human-only-h-9c490957210e
name: complete-goal-closure-verify-assertions-once-then-stop-with-human-only-handoff
description: 持续执行章程要求自主推进、尽量减少人工参与，而任务/Goal 状态面已自报终态完成（open=0、全部 done、goal_completion_ready）时，收口裁决不再动用发现面枚举：未知量只剩两问——完成断言是否可信、剩余项归谁执行。对每条 checkpoint 断言做一次具名权威面核对（git 主干含候选合并、具名回执看 lane/审查/R9 终态、安装缺口用符号 grep 与 SHA 对比）；对剩余项逐条对照原始授权禁止项与治理文档验收章节的执行者点名。全部点名为 root 安装、sudo 切换其他账户、/dev/tty 人工确认、Web 人工审批、生产账本禁读等授权外动作，即范围内无剩余未知量：停止并产出结构化交接（已完事项+证据引用、剩余事项+条款依据、续作前置与免重做范围），不制造替代动作凑'少打扰人工'。
aliases: 任务说完成了还能干点啥, 剩下的活是不是只能人做, 交接人工验收前要核对什么, 怎么判断已经没有可自主推进的事, 别为了少打扰人硬凑替代方案
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:372b9ccf-bce6-4d53-bbb2-473317632a4d:868:9183780cf10d339fa9ad
evidence_refs: learning:learn:28bfc73ca212
created_at: 2026-12-21T15:38:33.451741+08:00
updated_at: 2026-12-21T15:38:33.451741+08:00
---
## Trigger
章程式指令（'自主推进/尽量减少人工参与/按最优决策推进完成'）叠加任务状态面自报完成：open=0、全部 done、goal_completion_ready=true 或等效 checkpoint 完成断言在先，需要裁决是否还有授权内可自主执行的动作。

## Discriminator
当时已可见的两类事实：(a) 状态面完成断言自带具名 checkpoint/回执，可逐条到权威面各核对一次；(b) 剩余条目被权威程序文本逐条点名为模型授权外动作——原始授权明确禁止安装/重启/代批/推远端/读改生产账本，验收章节点名 root 安装、sudo 切换其他见证账户、/dev/tty 人工确认、Web 人工审批；辅以机械证据（安装体新符号 grep 计数=0、已装与主干签发器 SHA 不同）。这把'继续找活干'的候选空间缩成'核对断言一次+逐条归类剩余项'。

## Short path
- 读一次任务/Goal 状态面，确认 open=0、全 done、goal_completion_ready=true——未知量从'做什么'收窄为'断言可信吗、剩余项归谁'
- 每条 checkpoint 断言做一次具名权威面核对：git log/status 看 main 含候选合并、具名 evidence/回执看 lane merged 与审查/R9 终态；不重跑已通过门禁
- 列出剩余项，逐条对照授权禁止项与验收章节执行者点名归类；全部授权外即范围内无剩余未知量，安装缺口用一次机械核验（符号计数/SHA 对比）收尾
- 停止推进，产出结构化交接终答：已完事项+证据引用、剩余事项+人类独占的具体条款依据、续作前置（获授权后从当前 main 接续，无需重做已过审查/R9/合并）

## Stop conditions
- 状态面自报完成且逐条断言经权威面核对无矛盾
- 剩余项全部被授权文本/验收章节点名为人类独占动作
- 出现用替代动作凑'减少人工参与'的冲动（测试模拟冒充生产验收、代批、未授权安装、读生产账本试跑）时立即停

## Verification
- 终答每条完成断言可指到具名 ref（checkpoint/evidence、git SHA、lane/审批回执）
- 每条'剩余不可做'引用具名条款依据，而不是'估计很难/风险大'
- 安装/版本缺口附机械证据（目标符号 grep 计数、已装与主干 SHA 对比）
- 核对动作有界：每断言一次，不为'再确认'重复枚举仓库、工作树、show-ref 或证据库

## Counterexamples
- 状态面 open>0 或存在未满足 done_when：还有授权内未知量，先推进再谈收口
- 剩余项只是'估计麻烦'而权威文本未点名授权外：不得归类人类独占，继续找授权内路径或走 escalation
- 本轮消息已明确授权安装/安排人工：该条目转为授权内，'人类独占'结论不适用
- 断言与权威面矛盾（如 lane 实际未 merged、main 不含候选）：先修复断言与事实差，不发交接终答
