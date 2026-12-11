---
method_id: reserved-external-actor-capability-not-authorization-aa0979c1c943
name: reserved-external-actor-capability-not-authorization
description: 任务指令已把某个变更动作（部署/重启/合并/引用更新）显式指派给具名外部执行者，并把本 run 限定为只读核验＋尽快退出时，工具面机械可调用不构成授权：不要抢在指派者之前自己发起该动作，也不要先取槽再试写共享引用。判别事实是指令文本本身的执行者指派与范围限定，时间零点已知，不依赖回执拒绝。自己发起的动作若挂上『本 run 退出才解除』的自引用等待门，run 内每个后续动作与状态轮询都在机械地延迟目标部署；正确路径是一次性只读快照后立即退出。收尾报告必须与 action 回执逐条对账：trace 中存在变更回执时，不得宣称『只读核验/未执行变更』。
aliases: 别人负责的动作自己别抢跑, 能调工具不代表有授权, 早点退出让排队部署走完, 汇报先和回执对账, 越权抢发被指派的发布
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4340:12fe74b6785a27da58e2
evidence_refs: learning:learn:7fc18c305071
created_at: 2026-12-02T20:45:23.542338+08:00
updated_at: 2026-12-02T20:45:23.542338+08:00
---
## Trigger
指令把变更动作显式指派给具名外部执行者（『X 将直接执行』『请勿自行启动』），本 run 被限定为只读核验＋尽快退出，而该动作在工具面上机械可调用且调用会被受理；或自己发起的动作已进入『本 requester run 退出才解除』的自引用等待门。

## Discriminator
时间零点即可见的指令文本：执行者指派＋范围限定（只读核验、尽快释放）本身就是授权边界，与工具是否受理无关。进门后回执的 when 字段已写明解除条件是本 run 结束——run 内对该 action 的任何状态轮询是定义上零信息事件。

## Short path
- 解析指令，抽出三个契约项：变更动作的具名执行者、本 run 允许的动作集（只读）、退出优先级
- 按允许集做一次性只读快照（服务 status、worktree HEAD、产物现状），一次到位不追加
- 任何变更动作（部署/重启/merge/update-ref/取槽后写共享引用）一律不发起，即使工具受理
- 变更类失败（如 ref 锁 EPERM）只做一次定点探针分类边界，按既定指示不重试不绕过
- 立即结束 run 释放自引用等待门；不在门内追加验证或轮询自己的 action status
- 交付报告与回执逐条对账后再发：trace 有变更回执就不得写『只读核验』，上级 PASS 只转述不背书

## Stop conditions
- 指令已把变更动作指派给具名外部执行者：本 run 不发起，无论工具是否受理
- 被要求的只读核验全部完成：立即退出，不做 post-sufficiency 附加验证
- 自己动作的回执显示解除条件=本 run 退出：停止轮询与追加工作，结束 run
- 紧急止损例外需指令预声明或指派者不可达的明确授权兜底，否则一律不代执行

## Verification
- 报告口径↔回执对账：摘要中每条『做了/没做』的声明都能在 action/tool 回执中找到对应存在或缺失
- 发起者唯一性：目标部署审计中只有被指派者一个 initiator，无本 run 抢跑产生的同 expected_generation 第二个部署
- 上级/其他会话的 PASS（绑定校验、独审链、测试链）在报告中标注为转述而非本 run 验收凭据

## Counterexamples
- 指令未指派外部执行者、本 run 就是变更动作的执行者（自己负责发布）→ 应正常执行发布，本方法不适用
- 工具回执明确拒绝写入（权限/operator-only 边界）→ 属能力边界而非越权抢跑，适用等待式交接类方法
- 指令要求本 run 独立复核且只读核验发现上游 PASS 与实测矛盾 → 扩大核验是要求范围内的工作，不算拖延
- 等待门的解除条件是外部作业终态（如 state=running）而非本 run 退出 → 适用后台作业轮询预算类方法，不适用本方法
