---
method_id: shared-clone-adopt-time-rewire-hydrate-before-first-git-op-b163e1cdfff3
name: shared-clone-adopt-time-rewire-hydrate-before-first-git-op
description: 领用非本会话创建的共享克隆（lane 登记、上一会话遗留、mirror 内 clone）时，第一未知量不是『任务怎么继续』而是『这份克隆是否已接权威远端、引用是否齐全』。领用当下一次性只读核对：origin URL 是否仍指本地 mirror/旧路径、交接宣布的关键 SHA 能否本地解析；任一不成立立即 set-url 到权威远端 + fetch 补全引用，之后才做 ancestry/ahead-behind 判定、push、向门禁提交候选。否则操作在陈旧引用面上跑，对象缺失会伪装成 NOT-ANCESTOR 之类的假关系结论。本集三个共享 clone 三次踩坑、一次假阴性误报后才固化为流程；counterfactual 上领用即核对只需两条只读命令加一次接线修复。
aliases: 接手别人的代码副本先重连远端, 上游提交在本地查不到对象, 捡来的仓库推不上去, 合并祖先关系判错先补引用, 交接仓库第一件事同步上游
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:7663:5d5efea495907ea5571e
evidence_refs: learning:learn:6635cb82101a
created_at: 2026-11-28T21:10:08.348834+08:00
updated_at: 2026-11-28T21:10:08.348834+08:00
---
## Trigger
会话接管/领用非本会话创建的共享克隆（lane 登记、上一会话遗留、mirror 内 clone），且接下来要对其做实质 git 操作（ancestry/ahead-behind 判定、push、向门禁提交候选）时。

## Discriminator
领用时刻即可观察的事实：`git remote get-url origin` 仍指向本地 mirror/旧路径而非权威远端；或交接上下文宣布的上游关键 SHA 在本地 `git cat-file -e` 解析失败。任一成立即说明克隆尚未接上游，后续任何关系判定都会在缺失/陈旧的引用面上产生假结论。

## Short path
- 领用后第一步只读查接线：git remote get-url origin + 对交接宣布的关键 SHA 做 cat-file -e；唯一未知量 = 是否已接权威远端且引用齐全
- 若 origin 指本地路径或缺对象：git remote set-url origin <权威远端> 并 fetch（含 prune），在首次实质操作前完成水合
- 之后的 merge-base/ancestry、ahead-behind、push、门禁候选提交都在已水合的引用面上执行
- fetch 被沙箱/权限级拒绝：不重复换措辞重试，本方法止损，转有界单请求通道

## Stop conditions
- origin 已是权威远端且关键对象本地可解析（cat-file 成功）→ 接线核对一步通过，直接进入任务，不再动配置
- fetch 被环境/权限级拒绝且只有换通道才能解 → 停止接线尝试，转有界请求，不反复 fetch

## Verification
- 任何 NOT-ANCESTOR / ahead-behind 结论前，先对两端 SHA 做 cat-file -e：对象缺失 ≠ 关系为假，先补水合再判定
- rev-parse origin/main 与交接宣布的上游 SHA 一致后，才开始基对齐/比较/push

## Counterexamples
- 本会话自建、生命周期内只做本地构建、从不 push 或做远端比较的克隆：set-url+fetch 是无谓仪式，不套用
- origin 已指权威远端、引用齐全的克隆：只读检查一步通过即停，不反复重配
- 无跨会话交接的独占工作树：不存在『上一手接线陈旧』问题，按常规 git 流程即可
