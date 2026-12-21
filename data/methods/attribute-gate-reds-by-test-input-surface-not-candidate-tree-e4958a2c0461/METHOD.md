---
method_id: attribute-gate-reds-by-test-input-surface-not-candidate-tree-e4958a2c0461
name: attribute-gate-reds-by-test-input-surface-not-candidate-tree
description: 候选分支验证门禁出现少量红时，先确证失败用例的实际输入面（fixture/overlay 拼的是哪棵树），再与候选 diff 求交集；交集为空 ⇒ 红是基线/环境漂移而非候选回归。典型形态：joint e2e 用 fixture 把另一条 lane 的旧 worktree 拼成源码树；基于文件存在性的 skip 守卫被该树上新出现的未跟踪文件激活，使长期跳过的用例变成实跑失败。结论须实证输入树状态（缺失模块、触发文件），处置列选项交用户，不先改候选/判据，也不以『门禁在候选 worktree 里跑』推断失败属于候选。
aliases: CI红归因与本轮改动无关, 用例overlay别的worktree炸了, 未跟踪文件激活了跳过用例, ModuleNotFoundError不是这次改出来的, joint e2e到底跑在哪棵树上, skip守卫被磁盘上的文件触发
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:950:eea569f7cf0b5e7e9fbf
evidence_refs: learning:learn:0fd12f550ab2
created_at: 2026-12-18T15:18:02.508162+08:00
updated_at: 2026-12-18T15:18:02.508162+08:00
---
## Trigger
对候选提交跑全量门禁（CI/R9/pytest）返回少量红项，尤其是续跑场景按旧卡接手后准备从候选改动入手定位红因时。

## Discriminator
红项是 import/加载类失败（如 ModuleNotFoundError）且涉事模块完全不在候选 diff 中；joint/e2e 类用例常自带 fixture 组装源码树——『失败用例实际消费哪个源码树』是第一未知量；门禁进程运行在候选 worktree 并不等于失败来自候选树。

## Short path
- 先取候选相对 base 的 diff --stat / diff，建立候选 delta 清单（通常仅几个文件）
- delta 与红的错误机制（import 失败涉事模块）求交集：空交集则候选归因假设冷却，不先动候选
- 直读失败用例的 setup/fixture，实证其实际输入面（overlay 自哪些 worktree/目录）
- 核查输入树真实状态：缺失模块是否存在、基于存在性的 skip 守卫是否被未跟踪文件翻转
- 判定为基线/环境漂移后报告机制+证据，列处置选项（修夹具/登记 known-red/属主收口/带红合并）交用户裁定

## Stop conditions
- 输入面与候选 delta 交集为空且环境突变点已实证 → 归因完成，转入处置报告，不再扩大检查
- 输入面包含候选改动文件或用例直接运行在候选树上 → 撤回环境漂移假设，转正常候选调试
- 交集判断无法由回执确证时，在 base 上实跑同一用例一次再下结论
- 所需事实已被权威回执验证且处置选项已呈报用户，停止

## Verification
- 直接重跑失败用例文件，失败形态（exit 码/import 错误）与门禁回执一致
- fixture 路径指向候选树之外，且目标模块在输入树中确实缺失
- 『base 在同状态下也会红』由输入面机械推导（base 的涉事文件同样不在 overlay 内）或由实跑支撑

## Counterexamples
- 用例直接运行在候选 worktree（无 fixture 拼装），或涉事 import 在候选 diff 内 → 候选归因成立，正常调试 diff
- fixture overlay 包含候选改动的文件（如候选同时改了被覆盖的文件）→ 输入面不与候选相交，本方法不适用
- 红项数量多、失败横跨多个子系统 → 不是小样本交集问题，先做基础设施/二分分诊
