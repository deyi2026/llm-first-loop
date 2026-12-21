---
method_id: structural-gate-rejection-remedy-voids-frozen-candidate-stop-and-escalat-7f67a4ef4c80
name: structural-gate-rejection-remedy-voids-frozen-candidate-stop-and-escalate
description: 门禁工具以命名 reason_code 确定性拒绝、权威实现已把失败定性为结构性条件（如锚点祖先关系不满足），且唯一补救会改写受任务硬约束保护的冻结产物标识（HEAD/树/哈希）时：剩余未知量只有一条机械核对和一个副作用判断。用一次内容检索定位实现、一条只读 git 命令闭环结构事实；确认补救与硬约束冲突后立即停止，不做绕行尝试或 docs/全库枚举，交出单一精确的授权问题。字段级可自愈拒绝、瞬时失败、补救无副作用、锚不可解析等情形均不适用本方法。
aliases: 分支落后远端主干 审查门直接拒绝, rebase 会换掉送审冻结材料 要不要问人, first-push 锚 不是 HEAD 祖先, fail-closed 拒绝 没有合规自动推进路径, 改基线与不许动候选冲突 只能人工拍板
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:372b9ccf-bce6-4d53-bbb2-473317632a4d:124:31c324ab4769aa5be4ae
evidence_refs: learning:learn:2d62b90eaad8
created_at: 2026-12-21T13:22:31.021417+08:00
updated_at: 2026-12-21T13:22:31.021417+08:00
---
## Trigger
门禁/预检工具返回零写入、受管状态未变的命名 reason_code 拒绝，且实现或回执表明失败是结构性条件、其唯一补救必然改变受硬约束保护的冻结候选标识。

## Discriminator
当时已可见事实的合取：拒绝回执的错误码自描述结构条件并点名锚标识；实现 docstring 明示 fail-closed 且唯一补救是改写 HEAD 父链的 rebase；admission history 快照 found:false/live_qualification:false 排除复用在途资格。三者把剩余未知量收窄为『一条只读祖先核对 + 补救是否触碰冻结标识』，docs 枚举与仓库级 status 扫描对裁决无增量。

## Short path
- 从冻结候选 checkpoint 取回标识面（worktree、HEAD、write-tree），确认未漂移
- 对全库唯一的 reason_code 字符串做一次内容检索定位实现（既有错误码 provenance 边方法）
- 定点读实现段落：判别失败类别（结构性 vs 参数性）、唯一补救及其副作用域
- 在点名 worktree 执行一条只读 git 命令（merge-base --is-ancestor + 双向独有提交列出）闭环结构事实
- 判断补救是否触碰冻结候选标识并与硬约束冲突：冲突即停止，汇总两次拒绝回执与单一授权问题交用户；不尝试 merge/参数绕行，不做 docs find 或全库 status 枚举

## Stop conditions
- 已机械核验结构性拒绝成立且唯一补救与硬约束冲突：停止升级，全程零写入
- 补救不触碰冻结标识（如纯 fetch 类零副作用操作即可改变锚解析）→ 先执行零副作用操作并重试门禁
- history 显示在途审查/资格仍存活 → 不重发不重核，转轮询等待
- 拒绝为参数/字段级自愈（合同差分）→ 不进入本方法，补齐后重发

## Verification
- merge-base --is-ancestor <锚> <HEAD> 退出码与错误码断言一致，并附两侧独有提交清单
- 最终答复中每条事实可指认到具体回执或命令输出，无推断充当事实
- 停止时冻结标识与 checkpoint 冻结值一致（HEAD/write-tree 未变），全程仅只读 git 操作

## Counterexamples
- 错误码指向缺失字段/未绑定材料等调用方可自愈项：这是合同差分重发场景，直接修复重发，不需升级
- 补救无副作用、不改变冻结标识（如仅 fetch 远端使锚前进为祖先）：先做零副作用操作再重试，而非停下问人
- 拒绝是瞬时的（超时/远端不可达）：走重试与连通性诊断，不是结构性裁决
- 锚不可解析（空远端）：虽是结构性拒绝，但补救是环境配置，升级问题的内容完全不同
- 实现/文档只是泛泛描述、未点名结构性条件与补救：先按错误码 provenance 边定位权威实现，不能直接跳到升级
