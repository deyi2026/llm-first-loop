---
method_id: mine-accepted-precedents-for-unnamed-managed-transition-then-read-gate-ae8727ea97af
name: mine-accepted-precedents-for-unnamed-managed-transition-then-read-gate
description: 任务点名按『现有正规机制』完成受管流转（基线刷新/合并类）却未给出入口、docs 检索落空时：『现有』二字本身保证历史已接受实例可查——先一次 git log 关键词检索＋一次账本（已完成对象的 base/head 行）读取拿到机制的真实命令形状；对过程中出现的命名错误码做一次精确串 grep 直达闸实现并通读前置检查；先例与契约在某前置硬度上冲突（如远端一致性条款疑似未强制）时，不臆断、把唯一只读权威探针声明为裁决步骤，绝不用状态变更调用或越权写入试探。宽枚举、投机入口尝试、重复诊断已实测的错配值都是反模式。
aliases: 基线陈旧怎么追平 main, 先例 commit 里抄正规做法, 前置条件是软约束还是硬门槛, 文档搜不到流程就翻 git 历史, 受管合并的正规姿势
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4949:4d0960d5ffa6a99b34fd
evidence_refs: learning:learn:b38555fd37ee
created_at: 2026-12-06T18:22:13.891338+08:00
updated_at: 2026-12-06T18:22:13.891338+08:00
---
## Trigger
任务要求使用『现有正规基线刷新/合并机制』类受管流转但未给出入口；或 docs 检索未命中、机制只体现于历史用法与代码而非文档时。

## Discriminator
任务文本的『现有』⇒同类流转的历史已接受实例必然可查（git log 同类提交、账本中已完成对象的 base/head 行）；已出现的命名错误码即精确检索串，一次 grep 直达闸的前置检查行。

## Short path
- 确认错配值已实测在手（lane base vs main SHA），把未知量锁定为『机制形状』，停止重复诊断
- git log 按流转关键词检索＋读账本中已完成对象的 base/head 行，一次拿到先例命令形状与真实 scope
- 对出现的命名错误码做精确串 grep，通读 raiser 的前置检查（状态、base/head 等值、worktree 干净）得到完整前置链
- 实测 lane scope 与 main 侧增量的路径重叠，决定内容 realign 还是仅改指针（有反向删除风险时必须真实合并）
- 先例与契约冲突的前置硬度→声明唯一只读权威探针为裁决步骤；组合精确请求（先例命令＋契约行号）后停止发现

## Stop conditions
- 先例命令形状与闸前置清单已齐→立即撰写行动/授权请求，不再任何发现动作
- 主交付已有真实回执并核验通过→绝不重做、重签或重复校验
- 某前置硬度契约与先例矛盾→只保留一个只读权威探针作为裁决，不用投机调用消歧

## Verification
- 拟执行命令能逐字对应一条真实先例提交的 message 与范围
- 每条前置断言引用实际读过的 raiser 源码行号而非推断
- 合并 vs 改指针的抉择有 scope 重叠实测数据支撑

## Counterexamples
- 全新系统首次使用该流转、无任何历史实例可查→先例检索落空，退回契约文本＋权威探针
- 任务已逐字给出官方入口与顺序→跳过先例挖掘直接按清单执行
- 先例全部早于某前置检查的引入提交→旧先例不能证明该前置是软约束，必须交给权威探针裁决
- 不可逆高危流转（如生产部署类）→先例只用于起草命令形状，闸实现通读仍是执行前硬步骤
