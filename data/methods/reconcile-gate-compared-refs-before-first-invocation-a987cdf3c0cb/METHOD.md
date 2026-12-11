---
method_id: reconcile-gate-compared-refs-before-first-invocation-a987cdf3c0cb
name: reconcile-gate-compared-refs-before-first-invocation
description: 调用'账本记录 vs 本地物理状态逐项比对'的 fail-closed 闸（合并审查类）前，先用手头回执盘点闸会比较的每一对值并逐对核对；对可无损对齐的对（如 tree diff 为空已证明 reset 不改文件）先完成 fetch+reset 对齐并回读验证，再调闸一次。两侧值已可见不等时，不把必然被拒的闸调用当探测用——那会换来一次失败记录、一轮错误假设核实（猜'main 又前进了'去 fetch）和事后读源码定位。无法无损对齐的被比对对象（共享检出上他人在途 staged、他人持有状态）不强行处置：留证、通知属主、按预案暂停。
aliases: 账本和本地HEAD不一致先对齐再过闸, update-branch后本地refs没跟上导致闸报stale, 过闸前先核对所有被比对的引用, 别拿必然被拒的闸调用当探针, 共享树有他人staged改动时快进别硬试
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:edeb7b39-7953-4aa2-86e7-4f6d737a6cac:3223:7f3e16902a7e88c4b31e
evidence_refs: learning:learn:9d5d20ec40a6
created_at: 2026-11-27T16:50:00.737340+08:00
updated_at: 2026-11-27T16:50:00.737340+08:00
---
## Trigger
准备调用一个把账本/回执记录的 base/head 与本地分支 ref、worktree HEAD、检出基线等物理状态逐项比对的 fail-closed 闸，而此前刚在单侧改动过引用（第三方把远端分支挪到新 commit、账本 head 已更新到本地尚未持有的值）。

## Discriminator
调闸前手头回执已同时给出两侧可比对的值且可见不等：本机门禁回执显示本地 HEAD 仍是旧值，lane 更新回执显示账本 head 已指向远端新值；且 update-branch 回执的 remote..local tree diff 为空已当场证明对齐无损。不等性是用已有事实可判定的，不需要靠闸拒绝来发现。

## Short path
- 从最近回执盘点闸会比较的每一对值（账本 base/head vs 本地分支 ref、worktree HEAD、repo_root 检出基线），只用手头已有事实逐对判断相等性，不发探测调用
- 对可无损对齐的对（tree diff 为空已证明 reset 不改任何文件）：fetch 后 reset --hard 到目标值，回读验证 HEAD==分支 ref==账本 head、树零变化
- 全部可比对齐后才调用闸一次；若仍被拒，读该闸谓词实现一次，枚举其余被比对输入，能对齐的对齐、不能对齐的进入暂停分支
- 遇到无法无损对齐的对象（共享检出有他人在途 staged 工作、快进会被脏 index 拒、挪指针绕过正是守卫防的事故）：不强行，留证+通知属主+按预案暂停

## Stop conditions
- 所有被比对对已用回执级证据验证相等 → 调用闸，通过即进入下一步
- 某被比对对象无法无损对齐或需处置他人/共享状态 → 留证、通知属主，不绕过不挪指针
- 闸通过后不再重复核对同一对值

## Verification
- 调闸前每对相等性有回执级证据（回读 rev-parse/账本状态行），不是假设
- 对齐操作后验证树与对齐前 diff 为空（无损性保持），且各 ref 值等于账本记录值

## Counterexamples
- 本地与目标 head 存在真实分叉（tree diff 非空、对齐会丢真实工作）：不得强行 reset 对齐，先核查分叉内容
- 被比对对象属他人持有的共享状态（共享检出 index、他人 lane）：不处置、不绕过，直接留证升级
- 手头事实不足以判定两侧是否相等（没有回执同时给出两侧值）：此时一次闸探测可接受，本方法前提不成立
- 闸的合同只验远端状态、根本不比对本地 ref：无需任何本地对齐
