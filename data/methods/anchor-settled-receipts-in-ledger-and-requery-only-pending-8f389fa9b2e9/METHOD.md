---
method_id: anchor-settled-receipts-in-ledger-and-requery-only-pending-8f389fa9b2e9
name: anchor-settled-receipts-in-ledger-and-requery-only-pending
description: 长收口 run 中，接续回执已给出完整单元状态表后，后续回执只分两类：不可变终态事实（子代理 completed+verdict、global spawned、凭证签发、lane 终态落定）与零信息的『尚未结算』心跳。每个终态回执到手即写入 task_state 账本（已核事实+引用/未决/下一步），之后每个唤醒先读账本、只对未决清单里的项发起等待或查询，已入账事实不再重发任何精确调用。重复调用与 repeat_guard 膨胀的根源正是『已核事实未入账、每次唤醒靠重查重建状态』；账本锚定让每条事实恰好查询一次，等待期退化为对未决清单的差分推进。
aliases: 收到终态回执先记账本别再轮询, 等待子任务时怎么减少重复状态查询, 中断恢复后先翻账本再动手, 已确认的结果不要重复核实, 长流程收尾期间的重复调用治理
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:6492:70c807f52cc39d72be17
evidence_refs: learning:learn:82700ab694c6
created_at: 2026-12-11T11:40:53.578774+08:00
updated_at: 2026-12-11T11:40:53.578774+08:00
---
## Trigger
多阶段收口（在途子审查→global→人工审批卡→机检/提交/合并/部署流水线）、跨多次 wake、存在审批卡有效期等时间压力，且接续回执已枚举全部已通过与在途项清单。

## Discriminator
回执自声明信息类别：终态回执（completed 附 verdict JSON、spawned、verify_ref 签发、lane 终态、repeat_guard『已核』提示）是不可变已核事实；『尚未结算；可稍后再次查询』心跳不含任何新未知量。接续回执的已通过/在途清单本身就是已核/未决分区——唯一剩余未知量只是『未决 child 何时到终态』。

## Short path
- 接续回执到手即把全表（已核+引用、未决清单、global 状态）写入账本，不等全部完成再补记
- 每个唤醒先读账本未决清单，只对未决 child 发起查询/等待；非终态心跳不处理、仅等待
- 终态回执到达即入账并从未决划掉，对该 child 不再发任何后续查询
- 未决清空立即触发下一阶段（spawn global、申请审批卡并连同有效期入账、凭证签发后转流水线），每步回执同样即时入账
- 回执给出命名参数差分（如 missing=reason）时机械补齐重发一次，不猜其他字段、不重查无关状态

## Stop conditions
- 账本未决清单为空且末级回执为终态（lane 落定 merged / 部署受理并出 verify 回执）即停止一切状态查询
- 时间敏感工件（审批卡）一经签发即消费其 ref 进入下一步，不重复等待已入账事实

## Verification
- 账本每条已核事实附回执 ref；后续不再出现同一精确调用的重复计数/repeat_guard 触发
- 流水线各步回执状态与账本一致推进（如 ready_for_confirm→merging→merged）
- 审批卡在有效期内被消费；任何『已核』断言都能当场给出账本引用

## Counterexamples
- 非终态回执附 steer/干预通道且子代理方向可疑：这是父级动作信号而非纯等待，不能照本方法挂起不管
- 唤醒后要核的事实从未有过回执（如首次核对某 CI job 与当前冻结树的精确绑定）：必须真实查询并计算差分，不能拿账本旧条目顶替
- 等待期间外部推进了 base/main 等身份锚：旧账本条目对该绑定失效，须先重核身份再继续
- 审批卡过期：按回执只需重新申请签发、不重做已完成审查，这属换签路径而非重复查询问题
