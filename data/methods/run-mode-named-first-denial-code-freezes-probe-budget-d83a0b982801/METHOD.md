---
method_id: run-mode-named-first-denial-code-freezes-probe-budget-d83a0b982801
name: run-mode-named-first-denial-code-freezes-probe-budget
description: 由被门控动作的第一次拒绝回执驱动：若 reason code 点名的是 run/task 的授权模式本身（如 task_review_only、会话只读、待审批），而非具体资源/参数/工具，则这一条码已是对整个凭据层的裁决，本 run 内工具面整体不可用。此时探测预算立即清零——不逐工具类试探、不重试、不换子代理/workflow 等旁路工具；转而：先对本会话在途断言做回执审计（无回执来源的断言整体撤回），只保留有来源事实，并向用户呈交单一可执行交接请求（解除门禁，或用户贴回带标签的命令输出）。与既有的『多工具类同码后停止』方法区分：那张卡等跨类重复模式成立才冻结；本方法改读首条码的语义粒度，在第一次拒绝即定案，省掉建立模式所需的探测调用。
aliases: 第一次拒绝就看出整个会话是只读的, 别一个个工具试还有没有能用的, 被权限挡住后止损探测次数, 首个 unauthorized 回执定死整个凭据面, 闸门回执自述任务只许审阅
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:2095:ad662fad1e3e32d86718
evidence_refs: learning:learn:7df67afef1b8
created_at: 2026-12-07T14:36:19.515887+08:00
updated_at: 2026-12-07T14:36:19.515887+08:00
---
## Trigger
受管 run 为推进被门控动作而发起试探，第一条拒绝回执返回，且 run 仍需判断『工具面是否还有任何东西可用』；此时观察到回执的 reason code 点名 run/task 级授权模式（task 级 *_only、review-only、待审批类），而非具体资源、参数或工具。

## Discriminator
reason code 的语义粒度：它描述『这个 run 是谁』（task_review_only=任务处于 review-only 模式，裁决覆盖整个凭据层）还是『刚才试图动什么』（只定位单次尝试，不可外推）。本集第一条回执 '[状态: unauthorized] [Task review denied] task_review_only' 返回时，该码已自述任务级模式——当时可见的事实，足以省掉其后对 execute_command/lane_queue_status/verify_path_scope/get_goal 四类工具的其余 3 次探测。

## Short path
- 明确当前未知量：本 run 工具面是否还有任何东西可用→只先发一条信息量最大的只读探测（如只读 git 诊断）。
- 读回执 reason code 的粒度：task_review_only 点名任务级授权模式→判定凭据层整体关闭，探测预算清零。
- 不再探测、不重试循环、不切换旁路工具（子代理/workflow 等）；冻结候选与任何在途状态均不触碰。
- 对本会话在途断言做回执审计：无回执来源的断言（不明 Lane ID、head 哈希、测试计数、时间戳）整体撤回；只保留来自回执与用户消息的有来源事实；证据不足处不下否定存在结论（如缺 main 条目的 worktree 清单先判为片段）。
- 向用户呈交单一可执行交接请求（二选一：解除 review-only 授权，或按给定脚本执行并贴回带标签输出），随后停止等待外部输入。

## Stop conditions
- 取得点名 run/task 模式的拒绝码回执：立即结束全部探测。
- 用户解除门禁或贴回带标签输出：回到原计划恢复执行。
- 后续回执与 run 级解读相矛盾（码变为具体资源/参数类，或同类操作突然通过）：重新裁决门禁范围，此时才允许有限探测。

## Verification
- 裁决后拒绝类探测数应为 0（本集理想轨迹应为 1 次调用而非 4 次）。
- 每条撤回的断言都能标注『本会话无对应回执』；每条保留事实都能回溯到回执或用户消息。
- 交接请求是单一、可执行、二选一的；全程未调用旁路类工具。

## Counterexamples
- reason code 只点名具体资源/参数/动作（路径超出写根、参数冲突、单个工具被禁用）：不可外推为整个凭据层关闭，应再探另一工具类或用 divergent-code 定位方法。
- timeout/5xx 等瞬态失败不是 scope 类拒绝码：应退避重试而非冻结交接。
- 码的粒度语义含混、且下一动作成本低而无害：可先做一次跨工具类确认探测再冻结，勿单凭码语义定案。
- 多数工具类同码但少数码发散：发散码才是有信息量信号，应走 divergent-code 定位方法而非全局冻结。
