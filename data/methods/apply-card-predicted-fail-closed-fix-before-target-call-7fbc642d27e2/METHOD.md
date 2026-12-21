---
method_id: apply-card-predicted-fail-closed-fix-before-target-call-7fbc642d27e2
name: apply-card-predicted-fail-closed-fix-before-target-call
description: 开局检索命中的 verified 经验卡若已逐字点名本回合即将调用的工具、其已知 fail-closed 错误码及机械修复参数合同，且参数值已能从当前回执直接取得时，先把修复编译进下一次调用的前置动作与参数形态，再发起目标调用。本集该卡在失败调用前已命中两次、完整 40 位哈希已在 shell 回执可见，合并审查入口仍按默认参数触发预言中的身份不全错误，随后又多出同卡重复水合、一次保守哨兵拒绝与一次宽搜索超时。与『拒绝 reason 当合同差分』互补：那个方法在拒绝发生后生效，本方法用已在上下文中的卡片预言把可预言的拒绝本身省掉。前提：卡片 verified、点名具体工具+错误码、修复参数当前可取得。
aliases: 别把已读到的坑再踩一遍, 经验命中后直接改参数再调, 旧坑预警先兑现成动作, 报错可以先避免不用试, 过闸前先核对登记值
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:30185322-292a-47a4-8486-fb2bb8f4cefe:358:41555a309cd8547329fd
evidence_refs: learning:learn:f3bee9181793
created_at: 2026-12-19T16:43:32.930071+08:00
updated_at: 2026-12-19T16:43:32.930071+08:00
---
## Trigger
本回合检索已命中 verified 经验卡，其 scenario 逐字点名即将调用的工具与已知错误码（如合并审查入口报身份不全），并给出机械修复参数合同（身份字段必须传 git rev-parse 的完整 40 位哈希），且该参数值已出现在当前回执输出中。

## Discriminator
三条件同时成立：卡片逐字点名同一工具名+同一错误码；修复以机械参数规则表述（完整 40 位哈希，而非泛泛建议）；目标参数值已由当前回执显示。齐备时该报错是可预言的合同差分，不是需要试出来的新信息；任一不成立（仅相似场景命中、卡片非 verified/超龄、参数值缺失）则不构成预言，正常调用以回执为准。

## Short path
- 开局状态/拓扑核验照常执行（coordination 账面、git rev-parse 取 main 与分支完整哈希、worktree 状态）
- 经验/规则检索命中后，先提取卡片对即将发生调用的预言：工具名、错误码、参数合同，并从当前回执取参数值
- 先执行卡片点名的最小前置动作（确认/补正账本登记的身份字段为完整 40 位），再调用目标工具
- 以回执为准推进后续流程；同一错误若仍复现，才转入『拒绝 reason 当合同差分』式事后归因

## Stop conditions
- 预言的报错未出现、目标调用回执成功——不再追加防备性核对
- 已从权威回执取得该阶段所需事实（审查 PASS、合并完成、发布受理）——停止状态类查询

## Verification
- 调用参数与卡片合同逐字一致（哈希长度/格式满足工具侧的 fullmatch 类校验）
- 成功回执中的 identity 字段与 git rev-parse 输出逐字符一致

## Counterexamples
- 卡片仅命中相似场景、未逐字点名工具+错误码：不能当确定性预言，正常调用并以回执为准，避免无据前置
- 卡片非 verified，或标注 stale_after_card_edit/超龄且工具合同可能已变：修复参数先用当前合同或一次廉价探针确认再套用
- 卡片修复依赖当前上下文缺失的值（如需他人属主会话或特定 env 装配）：不可机械套用，按卡片分流到替代入口
