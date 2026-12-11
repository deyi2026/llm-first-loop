---
method_id: explicit-permission-denial-retires-access-path-89ec12f93070
name: explicit-permission-denial-retires-access-path
description: 在每次回执都横幅声明写受限（仅工作区/缓存可写）的沙盒环境里，命令因创建作用域外资源失败且回执明确报 EPERM/Operation not permitted 带具名路径，属授权类失败：该回执本身就是『此访问路径在当前权限下不可用』的权威答案，重发同一命令必然复现。正确行为：执行前机械核对写目标与声明作用域；目标超界时改用只读等价物（如以 HEAD+staged 清单+diff 哈希重算身份，代替需写 index 的 plumbing）；已执行被拒则记录并绝不重试，以缩小但诚实的证据基线继续任务，交付物明示哪些面未复核。瞬态类（残留锁占用、超时、网络抖动、ENOENT）不属此类，仍可重试或有各自语义。
aliases: EPERM 不要重试, 沙盒写入被拒怎么办, 授权错误就是最终答复, 改用只读等价校验, git index.lock 写不了
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e83f2f47-51b3-492f-900e-925484bb0da5:33:ee1792d0e78ab015aa61
evidence_refs: learning:learn:6ae49451e45a
created_at: 2026-11-28T13:58:02.478019+08:00
updated_at: 2026-11-28T13:58:02.478019+08:00
---
## Trigger
命令/工具回执明确返回 Operation not permitted、EPERM 等授权类失败并具名被拒路径（如主仓 .git 下 git index.lock 写入被拒）；或即将执行的命令其写目标从环境横幅声明的允许写作用域即可预见为超界。

## Discriminator
两条当时已可见的判别事实：(1) 每张回执的沙盒横幅写明『仅允许写工作区与缓存目录』，而待写的 git index 位于作用域外的主仓 .git——失败在执行前即可预测；(2) 失败回执明确报『Operation not permitted』+具体路径，这是授权/策略类而非锁竞争、超时、ENOENT 等瞬态类——前者重试无成功机会，后者可能。错误类别本身就把『重试』从候选动作中排除。

## Short path
- 执行任何需写命令前，把其写目标与回执横幅声明的允许作用域做一次机械核对
- 目标超界则不执行：改用不触被拒资源的只读等价物（冻结 HEAD+staged 清单+diff 哈希作身份依据，代替 write-tree 类需写命令）
- 已执行且收到 EPERM 回执：记为权威否定事实，绝不原样重发同一命令
- 以降级但诚实的证据基线继续原任务链，后续步骤照常推进

## Stop conditions
- 只读证据（冻结 HEAD/staged 清单/哈希）已满足准入合同对身份一致性的权威要求，即停止身份复核，进入下一步
- 未复核面对门禁/PASS 判定是前置且无只读等价物时，停止并上报真实阻塞，不静默替换证据
- 确需作用域外写入时，走正常授权/提升机制请求，不绕过沙盒

## Verification
- trace 中不存在参数相同且已知必失败的重复调用
- 最终报告显式分列『已核面』与『未核面』，不以弱证据冒充强结论（如实写明 tree 哈希未复核及其替代依据）
- 替代证据是只读、可重算的，并绑定冻结工件的身份标识

## Counterexamples
- 『Unable to create index.lock: File exists』是并发进程/残留锁的瞬态类，清理 stale lock 后重试是正确动作，不适用本方法
- 网络抖动、超时类失败按退避重试语义处理；可选引用工件的 ENOENT 走『停止发现』语义，均不是授权类
- 同一操作稍后将在有正确权限的宿主上下文执行：本轮只记录并延后，不把该路径永久作废
- 被拒资源是产出必需事实的唯一手段且无只读替代：不得降级继续，应停下上报阻塞
