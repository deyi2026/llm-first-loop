---
method_id: pin-workspace-topology-by-primary-receipts-over-stale-sandbox-inference-edbf4639b7a9
name: pin-workspace-topology-by-primary-receipts-over-stale-sandbox-inference
description: 续跑/恢复开局，当持久化状态对环境拓扑（worktree 是否仍存在、真实检出位置、HEAD）给出结论，而权威方纠正消息与它冲突时，不采信任何单方、也不着手重建或改主仓：先用零副作用主证据（pwd、git log、git --show-toplevel）一轮裁决。判别核心：纠正方给出可机械核对的具体事实（绝对路径+HEAD 哈希），旧结论自述依赖沙盒可见性且其派生的重建尝试已被证伪——沙盒看不到不等于宿主不存在。裁决后把正确拓扑与禁令写入新状态，再继续原任务。
aliases: worktree是不是被清掉了, 看不到目录就当不存在吗, 到底在主检出还是隔离树里, 开局先pwd钉死位置, 交接结论打架听谁的
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:797:bdf0e96c788ef2dea9c3
evidence_refs: learning:learn:1c202226d87e
created_at: 2026-12-07T01:11:59.308874+08:00
updated_at: 2026-12-07T01:11:59.308874+08:00
---
## Trigger
续跑/恢复类任务开局；持久化 task_state/交接笔记断言环境拓扑（如'worktree 已被清理''实际是主仓库检出'），而 Owner/宿主纠正消息明确称其为错误推断并给出另一套拓扑；两类来源直接冲突。

## Discriminator
冲突可即时机械裁决：纠正方提供了可核对的具体事实（精确绝对路径、HEAD 哈希前缀、show-toplevel），而旧结论自述源自'沙盒可见性'、且按它做的重建尝试已有被证伪记录——可见性缺失不是存在性证据，两条只读命令即可分辨，无需枚举重建/迁移候选方案。

## Short path
- 未知量：真实工作位置与 HEAD 是什么？第一轮并行执行 pwd + git log -3（及只读 worktree 查询），同时读取权威状态/help 收件箱；不执行任何写、重建或主仓改动。
- 回执与纠正消息逐项对表：绝对路径逐字一致、log 首行哈希含纠正方给出的前缀 → 采纳纠正方拓扑为事实。
- 若回执反而与旧状态一致而与纠正冲突 → 以回执为准，向权威方呈报差异，不擅自改主仓。
- 把裁决结果连同禁令（禁重建 worktree、禁改主仓）写入新 task_state/checkpoint，正式纠正旧结论，然后才进入原任务步骤。

## Stop conditions
- pwd/git 回执与权威纠正的路径+哈希逐字吻合 → 拓扑已钉死，停止核验，转入正常任务动作
- 主证据无法裁决（只读命令不可得，或与双方均冲突）→ 标记为宿主侧未知并 fail closed：不写、不重建，呈报等待权威输入
- 已产出含裁决结论与禁令的持久化状态 → 本方法使命完成，不为'再确认一遍'重复拓扑命令

## Verification
- 回执工作区路径 == 纠正方给出的绝对路径；git log 首行 == 纠正方给出的 HEAD 哈希前缀
- 树状态与状态笔记兼容（干净、仅预期 untracked）；后续所有读写均解析到已钉死的 worktree 根而非主检出
- 新持久化状态中旧结论已被显式纠正且附回执出处

## Counterexamples
- 无冲突：回执、状态笔记与权威方三者一致 → 不要为'保险'再跑一轮拓扑命令，直接干活；重复核验本身是 post-sufficiency 动作
- 冲突的是代码语义（函数签名、运行行为）而非环境拓扑 → 裁决手段是读源码定义/真实运行 schema，不是 pwd/git
- 权威纠正不给可核对事实（无路径/哈希）且该资源在所有任务根之外够不到 → 只能如实标记宿主自有未知并呈报，不得用沙盒可见性倒推补齐
