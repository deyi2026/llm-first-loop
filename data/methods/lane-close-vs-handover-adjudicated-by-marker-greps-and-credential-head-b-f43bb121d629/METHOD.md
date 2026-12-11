---
method_id: lane-close-vs-handover-adjudicated-by-marker-greps-and-credential-head-b-f43bb121d629
name: lane-close-vs-handover-adjudicated-by-marker-greps-and-credential-head-binding
description: 收口/盘点自家历史 lane 时，『当前 main 是否已语义覆盖本 lane 增量』决定正规关闭还是保全+正式交接；这一未知量不能拿提交数、差异行数或祖先关系代替。从本 lane 增量 diff 中挑 2~3 个它引入的具名标记（新错误码/函数名/回执字段），对 main 侧对应文件逐个检索：全 0 ⇒ 无等价实现 ⇒ 有真实增量，禁止盲目关闭/删除/重置，保全分支、HEAD 与证据，向指定接收会话投递含提交清单、差异面、凭证与缺项、接收方式选项的正式交接提案并落盘状态。同时逐份凭证核对签发时绑定的 head：签发后 lane 又新增提交（即使纯 docs）即原凭证不可直接复用，只报告真实缺项，不自行重跑或重签。
aliases: 老分支成果怎么处置, 主线上是不是已经有人做过了, 过期的审查凭证还算数吗, 收口还是移交, 别人重写过没有
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3480:d546505ed372b794752f
evidence_refs: learning:learn:06bac0e95381
created_at: 2026-12-06T22:40:18.698268+08:00
updated_at: 2026-12-06T22:40:18.698268+08:00
---
## Trigger
指令要求盘点自家历史 lane 的未合入增量，并以『当前 main 是否语义已覆盖』决定正规 lane_close 还是保全+正式交接，同时明确禁止盲目关闭/删除/重置、禁止重做已有开发或全量测试。

## Discriminator
本 lane 增量自身引入的具名标记在 main 侧对应文件中的检索计数（全 0 = 无语义等价实现；标记必须确实取自 lane 增量 diff，不能是任务文本臆测的词）；以及每份凭证签发绑定的 head 是否等于 lane 当前 head（账本 verify_ref 为空、或签发后新增提交 ⇒ 凭证不可直接复用，属真实缺项）。

## Short path
- 一次复合只读命令核 worktree HEAD/dirty 与 lane vs main 的提交及 numstat 差异面，确定『有多少未合入增量』
- 读 lane 账本行取权威状态（status、verify_ref、paths、base_main_sha），确定凭证与 head 的绑定关系
- 从 lane 增量 diff 中选出 2~3 个具名标记，对 main 侧同名文件逐个检索：全 0 ⇒ 无覆盖 ⇒ 排除正规关闭
- 逐份核对凭证签发 head 与当前 head：签发后新增提交（含纯 docs 回执）⇒ 列为真实缺项，不重跑不重签
- 有真实增量 ⇒ 分支/HEAD/工作树原样保全，向指定接收会话投递正式交接提案（提交清单+差异面+凭证缺项+接收方式选项）并落盘状态

## Stop conditions
- 任一标记在 main 侧命中 ⇒ 覆盖候选成立，转入直读 main 实现做行为级语义比对，不得凭检索计数直接下覆盖结论
- 正式交接提案已持久化（有 id 与落盘路径）且状态已落盘 ⇒ 本轮盘点结束，等待接收方确认
- 标记全 0 且存在与当前 head 绑定完整的凭证 ⇒ 才进入正规 lane_close 流程
- 遇到真实权限/基线缺项 ⇒ 只在报告中如实列出，不申请额外授权、不自行签发

## Verification
- 覆盖结论只由工具回执支撑（检索退出码/计数、diff numstat），报告逐条注明出处，不做推断性断言
- 交接回执可追溯：有持久化 id 与落盘路径
- 缺项清单每条对应具体凭证及其签发 head 与当前 head 的差异

## Counterexamples
- main 侧检索到标记 ⇒ 很可能已有等价实现，应直读 main 实现比对语义后再裁决；直接走交接会重复已完成工作
- lane 增量全部是纯 docs/回执且凭证绑定当前 head ⇒ 无代码可交接，走正规关闭而非交接
- 标记取自任务文本而非 lane 真实增量 diff ⇒ 检索全 0 无裁决力，不能据此判无覆盖
- 未知量纯机械（tip==head、是否祖先且 unmerged=0、worktree 干净、owner 闲置）⇒ 用既有机械前置探针方法，不需要语义标记检索
