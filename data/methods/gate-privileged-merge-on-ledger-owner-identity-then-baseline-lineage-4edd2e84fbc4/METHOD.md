---
method_id: gate-privileged-merge-on-ledger-owner-identity-then-baseline-lineage-4edd2e84fbc4
name: gate-privileged-merge-on-ledger-owner-identity-then-baseline-lineage
description: 收到点名特定 Owner 会话的合并/confirm 批准（附分支/head/base/凭证参数包）时，把参数包当待核验声明而非事实，按两道门分流：①身份门——读权威账本的 owner 字段与会话级回执中的自身 id 比对，不是 Owner 就关闭执行分支，只做只读核验并移交；②谱系门——用 merge-base/祖先判定实测声称基线是否在 main 可达，用 name-status 核候选改动是否等于账本声明路径。核出的出入（基线不在任何 main ref、凭证未落账、closed 车道的队列残留）写成移交包里的显式对齐项，绝不静默假设、绝不抢先代执行。
aliases: 替别的会话执行合并前先核对身份, 审批点名其他会话我能不能动手, 基线不在main历史里先别排队, 队列里的ready_for_confirm残留要不要确认, 合并参数包先对账再移交, 不是我的会话就只做只读核验
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a880e99e-9067-4ac2-9159-0f4fa3fb97ee:270:a5cab81ef4fdbabcd6f2
evidence_refs: learning:learn:ce8e7112ab7e
created_at: 2026-12-01T23:38:59.909159+08:00
updated_at: 2026-12-01T23:38:59.909159+08:00
---
## Trigger
用户指令批准一次由命名 Owner 会话持有的受管特权操作（lane 合并/confirm）并附带参数包，而本会话与该 Owner 的关系尚未确认。

## Discriminator
账本条目自带的 owner_session_id 与会话级输出中的自身 session id，一次比对即二分『执行 vs 移交』；辅以 git merge-base/祖先判定判定声称基线是否存在于任何 main ref。

## Short path
- 读目标对象在权威账本中的条目，逐项核对参数包声称的 status/version/head/base 与 owner 字段
- 从会话级来源（事件流 scope、协调视图 self）取本会话自身 id，与账本 owner 字段比对，先定『执行还是移交』分支再谈其他
- 身份定论后做一次组合 git 探针：rev-parse main/branch、merge-base、对声称基线做祖先判定，核谱系与参数包是否一致
- 对候选提交跑 name-status，改动路径集合与账本声明 paths 比对，确认候选=基线+声明改动
- 非 Owner：把冻结参数与全部实测出入打包投递账本点名的 Owner 收件箱，除移交文件外零写操作，并如实声明哪些凭证无法独立核验

## Stop conditions
- 账本 owner 字段 ≠ 本会话 id：不执行 confirm/merge/账本写入，转入只读核验+移交
- 声称基线经祖先判定不在任何 main ref（或 merge-base 与其不符）：列为 Owner 排队前对齐项，不代为改动基线或强推
- 参数包某项被权威源证伪：以实测为准，并在交付中收回此前未经同环境实测的同类断言
- 全部核验项完成且移交回执落盘：停止，不等待 Owner 回复，不追加动作

## Verification
- 交付中逐项引用实测值（main 指针、merge-base、账本 version/status）而非转述参数包原文
- 候选提交改动路径集合与账本声明 paths 完全相等
- 显式列出本 run 实际发生的写动作清单（应仅移交文件）与按指令被禁止而未执行的动作

## Counterexamples
- 账本 owner 字段就是本会话且参数包与账本、git 全部一致：这是本会话的正常合并路径，直接走队列流程，不要自我移交
- 对象不受账本治理、条目无 owner 字段：身份门不适用，改走通道前置与目标绑定核验
- 用户以系统支持的显式授权把执行权转移给本会话（批准记录写明承接会话）：按显式授权执行，不再以身份不符拒绝
- closed 车道在队列中的 ready_for_confirm 残留不是执行信号：账本 close_reason 优先于队列快照，任何情况下不得对其 confirm
