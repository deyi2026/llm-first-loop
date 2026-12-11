---
method_id: probe-handoff-completion-predicate-on-artifacts-before-waiting-b97a1e70ea29
name: probe-handoff-completion-predicate-on-artifacts-before-waiting
description: 续跑/交接指令中的时态断言（如“某 producer 仍在进行”）在写入即已陈旧：对方可能早已产出满足条件分支的工件。先用最小探针判定谓词——目标 commit 是否存在、tree 是否等于合同冻结值、关键脚本 sha256 是否等于合同指定原版指纹（而非陈旧 runtime 指纹）、回执日志 mtime/尾部是否终态绿色——再决定行动：满足则按冻结钉子执行合同 then-分支；不满足则进入有界等待并重探；指纹不匹配则是真实阻塞，如实保留，绝不换 gate、伪造指纹或重跑被禁测试。受管 push 返回 Everything up-to-date 时视为 push 腿已被其他写者完成：核验远端 ref 与 PR 状态后进入下一腿，不重推。
aliases: 接手任务先核实前任完成到哪一步, 交接说还在跑先查产物, 用commit和回执判断进度, 同树提交与门禁指纹核验, 续跑指令条件分支直接探针
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:2041:a5479ea0cba71a0e672a
evidence_refs: learning:learn:3758e745ea94
created_at: 2026-11-29T09:46:34.847698+08:00
updated_at: 2026-11-29T09:46:34.847698+08:00
---
## Trigger
收到的交接/续跑指令断言某 producer（另一会话/子代理/正式运行）『仍在进行』，并给出工件条件及其 then-分支（如『若生成同树 commit 则对最终 SHA 发起指定准入审查、PASS 后受管 push』），且对应 worktree/回执在本机可见。

## Discriminator
条件分支的工件是否已可观察：目标 commit 存在、tree 等于冻结值、parent 等于合同基线、关键脚本 sha256 等于原版指纹而非陈旧 runtime 值、回执尾部/mtime 为终态绿色。全部满足 ⇒ 『仍在进行』的说法已失效，直接执行 then-分支；指纹落在合同点名的陈旧值上 ⇒ 真实阻塞；工件尚不存在 ⇒ 真在运行，等待。

## Short path
- 从指令上下文定位 producer 现场目录/分支（日期命名等窄线索），不做全目录枚举
- 一次性探针完成谓词：commit 存在 + tree 等于冻结值 + 回执 mtime/尾部终态
- 对合同点名的关键脚本做哈希比对，确认是原版指纹而非陈旧 runtime 指纹
- 谓词满足即按合同执行 then-分支：对最终 SHA 发起指定准入审查，按协议等待 PASS 后受管 push
- push 返回 Everything up-to-date ⇒ 视为 push 腿已由其他写者完成，核验远端 ref 与 PR 状态后转入下一腿（CI watch/受管 merge），不重推
- 任一探针项与合同不符 ⇒ 如实保留阻塞并停止，不做分支替代或修复

## Stop conditions
- 谓词满足且 then-分支执行完毕（审查 PASS、远端/PR 确认、CI 全绿、merge 完成），并在报告中声明未做的边界项
- 探针发现 tree/指纹与合同冻结值不匹配 → 真实阻塞，停止并如实上报，不做任何修复动作
- producer 真未完成（无目标 commit、回执仍在增长）→ 有界等待加周期性重探，不提前执行 then-分支

## Verification
- 最终 SHA/候选指纹与合同冻结值及审查回执逐项一致
- ls-remote 与 PR head 等于最终 SHA；CI checks 全 pass 后才受管 merge，且 origin/main 祖先链包含该 commit
- 指纹比对以合同文本为唯一依据，比对结果明确写入最终报告

## Counterexamples
- producer 真仍在运行：无目标 commit、回执 mtime 持续刷新 → 等待才是正确动作；提前执行分支等于违反『不重复测试/不绕过审查』合同
- 工件存在但指纹恰为合同点名的陈旧 runtime 值 → 这正是要保留的真实阻塞，绝不通过换 gate 脚本或伪造指纹『让它过』
- 指令未提供可观察钉子（无冻结哈希、无回执路径）→ 本方法退化为盲目探查，应改查权威来源
- 首次 ref 查询即显示远端已等于目标 SHA 或已合并 → push 腿已完成，应改走『远端状态优先』的既有逻辑；本方法只管本地完成谓词与钉子核验
