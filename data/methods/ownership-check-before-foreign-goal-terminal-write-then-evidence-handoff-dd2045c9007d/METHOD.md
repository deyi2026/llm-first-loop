---
method_id: ownership-check-before-foreign-goal-terminal-write-then-evidence-handoff-dd2045c9007d
name: ownership-check-before-foreign-goal-terminal-write-then-evidence-handoff
description: 受派工/接力的 helper 会话被要求给一条 Goal/Task 补终态证据（checkpoint/complete 类账本写）时，第一个未知量不是证据内容，而是『本会话是否属主』：账本归属是确定性写门维度，一条只读 get_goal 即回执 owner_session_id。属主==本会话→正常写；属主为他人→不发起写（拒绝不可参数化修复，reason/evidence_refs 不是授权令牌），把本回合确定性回执汇总为证据包，附属主可零推导执行的精确写动作，如实回报。写已被权限类拒绝（如 cross_session_write_denied）时同样不重试、不绕行，直接转只读对账+交接。
aliases: 替别的会话补 goal 终态证据, 写别人名下的 goal 被拒, 收尾时发现 goal 不是我的, 派工记账证据交接给属主会话, 权限拒绝不重试转只读对账
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:71f865ab-26e9-48b6-a472-59919d6b8543:154:0c8e8fcb299f0979a5f9
evidence_refs: learning:learn:e56274bdb2f7
created_at: 2026-12-02T14:04:40.322779+08:00
updated_at: 2026-12-02T14:04:40.322779+08:00
---
## Trigger
受派工/接力的会话被要求对一条非本会话发起的 Goal/Task 补终态证据（checkpoint/complete 类账本写），或对该目标的写已被权限类 reason_code（如 cross_session_write_denied）确定性拒绝。

## Discriminator
任务起点已可观察：合并/执行由另一方完成、本会话只是派工链上的记账方，目标账本归属大概率非本会话；且归属是零成本可判的确定性维度——一条只读 get_goal 的回执直接给出 owner_session_id。失败回执本身亦自证该门为权限类且不可参数修复（『reason/evidence_refs 是任务证据，不是授权令牌』），区别于可补参重发的字段差分类拒绝。

## Short path
- 只读 get_goal(goal_id)/task_frontier：解决唯一未知量『本会话是否属主、实体当前版本与状态』
- owner_session_id==本会话 → 直接 checkpoint/complete，附注册表内真实证据 refs
- owner 为他人 → 不发起任何写：把本回合确定性回执（HEAD/reflog/祖先、队列终态与版本、槽释放、help resolved）汇总成证据包
- 证据包附属主可零推导执行的精确动作与参数（对象 id、目标状态、refs 清单）
- 若写已发生且被权限类拒绝：不重试、不改参、不绕行，直接跳到只读对账分支
- 如实回报三段：已完成的写、未做的写及原因、只读对账结果；停止

## Stop conditions
- 归属已由 get_goal 回执确定，写/交接分支已选定且只读对账完成
- 权限类拒绝已落地：任何重试或参数化变体都违抗确定性闸门，立即转交接
- 证据包每项均有本回合可审计回执支撑，无缺口即收口

## Verification
- 执行了写：回执 version 必须递增且状态字段落地；未执行：ledger 无变化
- 交接分支：证据包内不得出现任何未在回执中出现过的断言；归属只认 owner_session_id 字段
- 实际动作与拒绝回执给出的出口指引一一对应（只读核对/属主处理/受管授权迁移）

## Counterexamples
- Goal 本就由本会话创建拥有（owner_session_id==self）→ 直接写，不走核对与交接流程
- 同系统先前回执已证明接受参数式跨会话写 → 无需先核对归属（本集回执明确相反：『本版本不支持参数式跨会话写入』）
- 拒绝 reason 是命名缺失字段类可修复差分（缺字段/格式错）→ 按合同差分补参重发，不是权限交接
- 属主会话已终止且用户已批准受管授权迁移 → 走迁移流程取得写权，而非永久只读交接
