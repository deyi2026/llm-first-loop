---
method_id: gate-rejection-receipt-delta-anomaly-check-before-rebase-or-batched-revi-939f3af0e825
name: gate-rejection-receipt-delta-anomaly-check-before-rebase-or-batched-review
description: 受管推送/交付闸返回命名确定性拒绝且回执自带量化测量与补救协议（如分批受审、全部 PASS 且并集覆盖后放行）时：先逐字消费回执，确认这是可补救的门禁合同而非终局失败；再把闸测增量与本回合已证实的分支自身增量做数量级对比。出现差分异常时，唯一未知量是『闸对谁求差』，用一次定点祖先读解决（先钉权威远端，再 merge-base/behind 计数），然后二选一：基线陈旧→rebase 后按合同重绑审查再单次推；基线正常→直接消费回执的分批协议。不以字符数推断代替祖先读，不并行铺开多套收尾流水线，交接里每条事实必须能回指本 run 回执。
aliases: 推送被审查时长闸拒收, 闸测增量和分支自己 diff 对不上, 分支落后 main 该不该 rebase, 回执自带分批审查方案怎么消费, 分叉太久 push 变成巨量审查, 收尾交接别写没有回执的结论
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9952:457b62f93cf6a034c57a
evidence_refs: learning:learn:06ae576dbcd3
created_at: 2026-12-04T15:53:29.979846+08:00
updated_at: 2026-12-04T15:53:29.979846+08:00
---
## Trigger
受管 push/交付类闸返回 accepted:false，reason 是逐字命名的确定性预检失败并附量化测量（est vs hard_max、被审字符数），同时回执内捆绑一条可行补救协议（split_plan/review_admission 分批受审、联合消费）。

## Discriminator
回执当场给出三个判别事实：①失败维度与数值逐字在案，闸测的 push 增量可精确量化；②同回合早前的 diff 回执已证实分支自身增量量级（如 5 文件 +780/-16），与闸测增量相差一个数量级以上，差分必有一个未解释来源（最可能是基线陈旧）；③回执自带补救协议，说明拒绝可原地消费而非终局。三者把下一步从『自由设计收尾方案』缩成『一次祖先关系定点读』。

## Short path
- 逐字消费拒绝回执：失败维度、量化测量、捆绑协议与放行条件，先确认 push 未被终局拒绝
- 把回执的闸测增量对比本回合已证实的分支自身增量，判断是否存在数量级差分异常
- 存在异常时先钉死权威远端（remote URL/唯一权威名），再做一次 merge-base/双向 rev-list 计数的定点读，解决『差分来自哪里』这唯一未知量
- 分支：确证 behind 且 main 侧主导差分→rebase 到权威 main，按 lane 合同重绑新 SHA 的审查后单次 push（增量回到分支自身量级，必过预检）；不 behind→按回执协议逐批发起审查准入，全部 PASS 后 push 放行
- 交接或收尾只写能回指本 run 回执的事实；无回执支撑的 SHA/分叉断言不进入交接

## Stop conditions
- 闸测增量与分支自身增量同量级（无差分异常）→ 不查祖先、不 rebase，直接按回执分批协议走
- 一次祖先读已确证 behind/ahead 与差分来源 → 立即锁定单一补救路径，停止生成备选收尾流水线
- 全部批次 PASS 且并集覆盖全量增量，push 放行 → 停
- 祖先读显示确定性失配且修复超出本 run 授权 → 停在交接，但交接仅含带回执 provenance 的事实

## Verification
- 所选补救路径必须与回执逐字命名的失败维度对齐（时长预检→路径须降低被审字符量或满足分批合同）
- rebase 决策必须有 merge-base/behind 计数回执支撑，不得以字符数数量级推断代替
- 交接文档中每条事实（SHA、分叉/落后断言）可回指本 run 的某条工具回执，否则标注为未核实

## Counterexamples
- 回执只有 reason 码，无量化测量也无补救协议 → 前半段不适用，按单一修复周期处理即可
- 闸测增量与分支自身增量同量级、无异常差分 → 不查祖先，直接消费分批受审协议
- 配置多个 remote 且权威远端未钉死 → 先解决远端权威性，禁止直接比 behind
- 分支自身改动本来就是超大交付（大文件/大文档批次）→ 差分不指向基线陈旧，rebase 无收益
