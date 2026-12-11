---
method_id: plan-identity-fork-decides-review-recovery-before-attempt-651f410c2a64
name: plan-identity-fork-decides-review-recovery-before-attempt
description: 批量审查 plan 的账本中已有终态负面结论（revise_or_fail/fail）时，恢复空间的全部候选在动手前即可由身份契约一次性定案：同 plan_id 重派被运行代码硬阻，无需尝试验证；PASS 复用校验键含 plan_id+批身份+全量diff哈希，因此任何产生新计划身份的变更（head/owner/models/上限/wire/配置粒度）都使旧 PASS 全部作废。据此『升级工具/改配置后廉价复用』路径不存在，直接执行既定 fallback：正规 help/queue 唤醒恢复专项＋逐项最小审批请求，并跳过账本行写入者溯源。
aliases: 审查被revise卡住还能复用旧pass吗, 同身份重开审查被拦怎么办, 改配置后旧的审查通过还算数吗, 升级工具能否绕过重审, 账本里有负面结论要不要追写入者, 批量审查计划恢复路径判定
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8451:e9edced2839710348ec2
evidence_refs: learning:learn:02f10d0c4d92
created_at: 2026-12-08T16:42:07.686337+08:00
updated_at: 2026-12-08T16:42:07.686337+08:00
---
## Trigger
用户要求恢复/续作一个被终态负面审查结论卡住的批量审查 plan，且候选方案里出现『同身份重开审查』或『升级工具/改配置后复用既有 PASS』之一。

## Discriminator
两个动手前已到手的事实：①运行版本入口面与守卫代码表明同 plan_id 下任何 REVISE/FAIL 终态记录硬阻重派；②PASS 复用按 plan_id+批身份+full_diff 哈希校验，且 plan 载荷字段表可枚举。两者把恢复空间互斥二分：身份不变→派发被禁；身份改变→旧 PASS 作废。

## Short path
- 读 plan 账本终态构成，确认至少一条真实负面终态，in_flight 前身行一并保留为证据
- 在运行版本代码根（非陈旧 worktree）读入口面：动作枚举、同身份重派守卫、PASS 复用校验键与 plan 载荷字段表
- 机械推导分叉：同身份→禁派发且不必试；任何会改载荷字段的变更→旧 PASS 不可复用，只能全量重审或由在审 lane 在自身登记路径内自修
- 跳过账本行写入者溯源：append-only 审计行的作者身份不是『入口是否存在』的决策输入，不为其发起宽搜索
- 立即执行既定 fallback：正规 help/queue 唤醒原恢复专项（附全部实核事实与回执副作用），生成逐项最小审批请求；不代签、不重派、不改账本

## Stop conditions
- 分叉已由入口面+账本构成+复用键定案→停止继续审计，转入 fallback/审批
- 账本无任何负面终态→本方法不适用，改走 PASS 回执链复用路径
- 存在满足重分类条件的结构化证据（如『未取得结论』类）→按重分类路径走，不走全量重审

## Verification
- 结论引用运行版本代码根中精确的动作枚举/守卫函数/载荷字段名，可独立复核
- 账本终态逐字引用，append-only 原行保留为证据未被改写
- 报告每个已执行动作的回执及副作用（如 help 计入阻塞对机检放行的影响）

## Counterexamples
- 账本全 pass 且候选身份不变：PASS 经回执链合法复用与签发，套用本分叉会错误触发全量重审
- 负面结论属结构性失败且有结构化证据证明『未取得结论』（审查者死亡/ unsettled 终态）：重分类路径可合法解除，硬阻分叉不成立
- 体系无 plan 载荷绑定与复用键（普通逐 PR 评审）：判别面不存在，不得硬套该框架
- 真实负面结论内容本身待 owner 重新裁决：本方法只定案『程序上无廉价恢复』，不代替对结论内容的改判
