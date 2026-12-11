---
method_id: one-shot-sandbox-denial-invariance-proof-frozen-handoff-8f696815e5fc
name: one-shot-sandbox-denial-invariance-proof-frozen-handoff
description: 授权方预设失败分支的一次性修复动作（如授权的 index-only 解除暂存）在写受限沙箱内被拒时，用同一条复合命令在动作前后各读一次冻结身份（HEAD、staged/unstaged/untracked 计数、index/patch/清单哈希、每文件 SHA）：前后逐项一致即证明失败无部分副作用，可安全暂停。按预设分支只走一次：不重试、不换命令重探同一把锁、不改围栏。随后投递恰好一次协助请求：need=block 且限定 lane/session 作用域（防止全局停工），正文携带冻结身份表、授权方唯一精确动作与禁止清单；记录 checkpoint（goal 保持进行态），附恢复后验证契约与『未做/未验』清单，使续跑者零重推导。写盘被拒时以自哈希 stdout 回执代替落盘证据。
aliases: 沙箱拒绝后怎么安全暂停等宿主, git 被沙箱挡住冻结现场交接, 一次性授权动作失败的分支处理, help_request 别把所有 lane 堵死, EPERM 之后先证明没改坏再上报, 交接单带哈希让续跑不用重查
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4934:83078491d24da9039bb9
evidence_refs: learning:learn:8b2e831e8832
created_at: 2026-12-06T18:15:15.344892+08:00
updated_at: 2026-12-06T18:15:15.344892+08:00
---
## Trigger
授权方指令中预设了失败分支的一次性变更动作（需先核验精确前提）在写受限沙箱中执行，或该动作刚被沙箱以权限/结构类错误拒绝。

## Discriminator
失败是预设的结构性拒绝（EPERM/Operation not permitted、exit 128 类；不是 File exists 锁竞争，也不是自描述前置失配），且同一命令内动作前后的冻结身份逐项一致（HEAD 不变、计数不变、index/patch 哈希不变），说明动作无部分副作用、状态仍等于授权时快照，可安全暂停交接；若前后不一致或出现新错误类别，本卡不适用。

## Short path
- 只读冻结当前身份：HEAD、staged/unstaged/untracked 计数、index 文件与 staged patch/清单哈希、每文件 SHA；写盘被拒就用带哈希的 stdout 回执替代落盘。
- 用一条复合命令执行唯一授权动作：动作前读身份 → 动作 → 动作后重读同一组身份。
- 比较前后身份；全部一致即按预设失败分支停止：不重试、不换命令探测同一把锁、不绕过围栏。
- 投递恰好一次协助请求：need=block 并精确限定 lane/session 作用域，正文含冻结身份表、授权方唯一精确动作、显式禁止清单与恢复后验证契约。
- 记录 checkpoint（goal 保持进行态），列『未做/未验』清单，声明续跑条件，阻止后继者误判状态。

## Stop conditions
- 授权动作一次成功且恢复后验证契约全绿 → 不交接，按原计划续跑。
- 前后身份不一致（存在部分副作用）→ 不得宣称安全暂停，先隔离并上报差异。
- 失败类别不符（EEXIST 锁竞争、自描述前置失配等）→ 改走对应分类/重试路径，不套本卡。
- 已投递交接请求并记录 checkpoint → 停止，不追加任何对同一锁的探测。

## Verification
- 失败回执为权限/结构类拒绝，且同一命令内前后身份逐项相等。
- 协助请求恰好一次、作用域精确限定、含唯一外部动作与禁止清单。
- 全程零重试、零替代命令探同一锁、零围栏/账本改动。
- 采信回执对副作用的显式宣告（如未提交/未推送），不做补充探查。
- 交接正文含恢复后逐项验证清单（哈希/计数/tree 一致性），续跑者无需重新推导。

## Counterexamples
- 错误是 Unable to create index.lock: File exists（EEXIST）锁竞争 → 属可清理/等待的重试类，不是结构拒绝，不应升级宿主。
- 受管入口返回自描述前置失配（如 git_index_not_clean）且修复动作落在租约授权内 → 机械译成拟补项单次修复重发，不外移宿主。
- 沙箱无写限制声明或存在已证实可写的落盘根 → 直接落盘冻结证据并校验，不必用 stdout 代偿。
- 授权方未预设失败分支，且可在授权内完成等价修复（如可写 clone 内重建提交）→ 就地完成，不升级。
- 失败已造成部分副作用（前后身份不一致）→ 先隔离差异并上报，不能按『无副作用安全暂停』交接。
