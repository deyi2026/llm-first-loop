---
method_id: resolve-pipeline-effect-executor-from-embedded-design-contract-d647dfcaf33f
name: resolve-pipeline-effect-executor-from-embedded-design-contract
description: 受管管道的抢槽/确认类工具在 schema 中显式声明『本工具不执行 git 操作』时，『谁执行真实副作用、按什么策略』这个未知量用一跳定点读解决：直取管道实现模块头部嵌入的设计契约（执行器落地状态、槽生命周期、合并语义），而不是按名字模式枚举候选脚本、重读已看过 schema 的工具实现、或翻散落文档。契约若明示执行器未落地且由持槽方在临界区内按既定策略（如 --no-ff 且父=当前 main head）执行，即照做并在洁净的目标分支 worktree 执行、逐项核验提交身份；若契约要求等待执行器或额外授权则 HOLD 上报。契约缺失或含糊才降级为定向 caller 检索。
aliases: 谁执行真正的合并, 工具不执行git操作谁来合并, 受管队列合并执行入口, 抢槽后按什么方式合并, 执行器没落地怎么合并
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:4326:87fc5ef361e810a8c7d2
evidence_refs: learning:learn:a62bc8e349c6
created_at: 2026-12-05T18:10:21.111159+08:00
updated_at: 2026-12-05T18:10:21.111159+08:00
---
## Trigger
阶段转换工具的 schema/回执显式包含能力否定声明（如『不执行 git 操作』『仅登记』），而管道下一真实副作用（如临界区合并）的执行主体与策略仍是未知量。

## Discriminator
进入发现前已有两条事实可把『所有候选执行者』缩成一跳：① schema 的能力否定声明说明注册工具面里没有执行器，终态动作只登记 merge_commit；② 管道实现模块的路径已出现在前序回执的 import/引用中，其头部嵌入设计文档正是执行器状态与策略的权威定义面，当时即可定点读取，无需先枚举候选。

## Short path
- 读阶段工具 schema，标出能力否定声明与终态动作语义（confirm 抢槽 / done 登记）
- 用已知实现模块路径做一跳定点读，直取其嵌入设计契约中『执行器状态 + 合并策略』段落
- 契约明示执行主体与策略 → 停止发现，选洁净的目标分支 worktree（不在脏根执行）按策略合并
- 机械核验提交身份：双父=(合并前 main head, lane head)、树与 lane head 一致、done 登记、槽释放、lane 落终态
- 仅当契约对执行器沉默或含糊时，才做定向 caller 检索（谁调用终态登记函数），不做名字模式目录枚举

## Stop conditions
- 嵌入契约已回答执行主体与策略 → 停止发现，直接执行
- 机检判 needs_human=true → 停止，生成真实可操作审批卡
- 契约表明执行器未落地且未把执行指派给持槽方 → HOLD 上报，不自行合并

## Verification
- merge commit 为 --no-ff 双父提交且 parent1=合并前 main head、parent2=lane head
- 合并后树与 lane head 树完全一致（diff 为空）
- 队列项终态、槽已释放、lane 落终态；执行发生在洁净的目标分支 worktree

## Counterexamples
- 管道模块没有嵌入设计文档或对执行器保持沉默 → 不能凭沉默断定『人工执行』，先做定向 caller 检索确认
- 契约或注册表表明存在已落地的自动执行器 → 必须调用执行器，持槽方手工 git 合并违反受管约束
- 工具 schema 没有能力否定声明（工具本身就执行副作用）→ 直接调用，无需读任何契约
- 当前授权只覆盖『队列默认』而契约要求额外执行者身份/凭证 → 不得从沉默推断执行权限
