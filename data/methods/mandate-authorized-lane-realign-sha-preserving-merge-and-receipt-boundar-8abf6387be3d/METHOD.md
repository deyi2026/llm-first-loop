---
method_id: mandate-authorized-lane-realign-sha-preserving-merge-and-receipt-boundar-8abf6387be3d
name: mandate-authorized-lane-realign-sha-preserving-merge-and-receipt-boundary
description: 受管 lane 的评审 PASS/回执绑定旧 (base,head) SHA，而 main 已被他人 lane 推进、门禁确定性拒绝旧凭证，且任务书明确授权对齐时：在原登记 worktree 用 merge --no-ff 把新 main 并入 lane 分支（不用 rebase，原 head 保留为 parent，旧回执祖先链不断），以 patch-id --verbatim、diff 字节哈希、路径交集、merge-tree、merge-base 五项机械证明等效与安全，再按 expected_version CAS 更新 lane base/head。回执复用按树边界裁决：路径不交只保证合并安全，不等于旧整树测试覆盖含他人改动的新树。随后仅对新基线发起一次评审与一次 scope=local_merge 签发申请，停在人工闸，不自动批准。
aliases: 审查过了但 main 又前进了怎么办, lane 基线落后怎么合法对齐, 保留原 SHA 用 merge 别 rebase, patch-id 逐字等效校验, 旧回执还能不能复用, CAS 改 lane 基线再重审一次
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:325:2a04dbd236709f789a76
evidence_refs: learning:learn:5bd86cf6e6df
created_at: 2026-12-03T08:06:30.372560+08:00
updated_at: 2026-12-03T08:06:30.372560+08:00
---
## Trigger
合并/交付接续中，lane 的评审 PASS 与测试回执自带 base_sha/head_sha 身份绑定且基线已旧（main 前进、他人 lane 已合并），门禁以确定性错误码拒绝旧凭证，任务书明确授权『对齐新 main、保留原 SHA、CAS 更新 lane 基线』。

## Discriminator
动手前已可见的三组事实：①回执载荷含精确 base_sha/head_sha 字段→凭证是 SHA 身份绑定，基线一动即失效，旧 PASS 不可复用也不必重跑旧审；②祖先探针确认 lane.base 仍是 main 祖先（纯漂移，非分叉）；③双方 changed path 清单互斥→内容等效可机械证明。这把『重新全量审查 vs 绕闸』缩成『一条可逐项验证的对齐链』。

## Short path
- 一次定点读核对真实状态：当前 main、lane 账本 base/head/version、祖先关系；确认漂移后再动，不发起注定被拒的旧凭证门禁调用
- 在原登记 worktree 内 git merge --no-ff <新main> 进 lane 分支——选 merge 而非 rebase，使原 head SHA 保留为 parent，旧回执祖先链不断
- 机械证明等效与安全：patch-id --verbatim 新旧 diff 相等、diff 字节 sha256+cmp 一致、双方路径交集为空、merge-tree 无冲突、merge-base(新main,新head)=新main
- CAS 更新：lane_update(expected_version=旧值) 写入新 base/head，观察 version 递增确认无并发写者
- 回执复用按树边界裁决：路径不交≠旧整树测试覆盖含他人改动的新树；核实门禁是否消费整树回执，不覆盖则如实声明边界并按需重跑
- 仅对新基线发起一次合并评审，PASS 后只提交一次 scope=local_merge 签发申请，回报 ESC/精确 base/head/有效期，停在人工审批闸

## Stop conditions
- 任务书未授权对齐（仅交接凭证）→ 不改 lane 基线，按 HOLD 上报精确失配值与必拒码
- 等效证明任一项失败（patch-id 不等、路径交叠、merge-tree 冲突、祖先不满足）→ 如实报阻塞，不伪造等效、不绕闸
- 复用机制正式拒收 → 引用具体拒因并给最低必要门禁，不伪造凭证
- 签发申请进入人工审批等待 → 停止动作，不自动批准、不合并 main、不 push、不重复部署

## Verification
- patch-id --verbatim 新旧相等，diff 字节 sha256 与 cmp 逐字节一致
- 双方 changed path 交集为空；merge-tree --write-tree rc=0 无冲突
- merge-base(新main, 新head) == 新main，满足门禁基线祖先要求
- CAS 返回 version 递增且 base/head 已为新值，worktree clean、未 push
- 新评审 PASS 载荷绑定精确新 base/head；签发申请含 ESC id 与冻结有效期

## Counterexamples
- 双方改动路径有交集或 patch-id 不等：内容真实重叠，等效链失效，须对新合并范围重新审查而非套用本方法
- 任务书只交接凭证、未授权对齐：此时对齐本身就是越权，应 HOLD 上报而非执行本流程
- 门禁存在整树回执消费者（定向检索能命中）：路径不交不足以复用旧全量测试回执，必须对新树重跑该门禁
- 仓库或闸要求线性历史（禁 merge commit）：保 SHA 的 merge --no-ff 不可用，须按其规则 rebase 并重签全部 SHA 绑定
