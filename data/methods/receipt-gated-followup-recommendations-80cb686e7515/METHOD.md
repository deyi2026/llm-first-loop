---
method_id: receipt-gated-followup-recommendations-80cb686e7515
name: receipt-gated-followup-recommendations
description: 把『后续安排建议』类模糊咨询转成有界闸检+路由作答：先从权威状态面列出候选动作（目标收口、本地↔远端分叉收敛、残留 worktree 清理、共享树 HEAD 卫生），对每个候选只跑最小机械闸检（部署回执的收敛与 restart_required、rev-parse+ls-remote+双向 log+merge-base 的分叉拓扑、merge-base --is-ancestor 退出码、worktree 干净度、协调面预登记判据）。闸结果路由姿态：闸开且归属本会话→列『我可立即做』；归属他人会话→给理由请用户定人，不跨会话代做以免夹带未审产物；闸闭（已收敛/已 merged/分支已并入 main）→进『不建议做』清单。每条建议引用其回执字段；另用已部署 git_head 与分叉两端的绑定给分叉分级（不影响运行但卡下一轮 PR vs 需立即处理），决定优先级。
aliases: 给建议前先核闸面, 下一步建议的优先级依据, 分叉该谁来收敛, 旧 worktree 能不能删, 哪些事不要做清单
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:3786:ce2769a463cca79858a9
evidence_refs: learning:learn:8badb428326f
created_at: 2026-12-19T22:54:42.341078+08:00
updated_at: 2026-12-19T22:54:42.341078+08:00
---
## Trigger
用户在受管多会话仓库（有部署控制面/协调面/保护 main）中请求『后续安排建议/下一步做什么』类咨询，而非直接下达动作指令。

## Discriminator
每个候选动作在作答前已存在可机械核验的闸面及其结果：部署回执（restart_required、代收敛、已部署 git_head 与本地 main 的一致性）、双向 log+merge-base 刻画的分叉拓扑、merge-base --is-ancestor 退出码、worktree 工作树是否干净、协调面预登记的收口判据与建议动作。这些当时已读到的回执字段本身就把『该建议什么/不建议什么/该谁做』从开放枚举缩成逐条路由。

## Short path
- 列出候选动作：目标收口、分叉收敛、残留 worktree 清理、共享树 HEAD 归位
- 对每个候选只跑最小闸检：一条部署/协调 status；rev-parse main + ls-remote origin main + 双向 log + merge-base；每个旧分支一次 is-ancestor；每个 worktree 一次 status
- 按闸面结果路由：闸开且归属本会话→『可立即做』；跨会话→说明夹带风险并请用户定人，不代做；闸闭→写入『不建议做』并引回执依据
- 用已部署 git_head 与分叉两端的绑定给分叉分级（运行态无影响 vs 阻塞下一轮 PR 的 base/机检），据此排优先级
- 按优先级作答，每条附依据并注明快照非事务、动作前须权威重查

## Stop conditions
- 每条建议均已有回执支撑即停，不再追加确认性调用（分叉已由双向 log+merge-base 刻画后，不重读 origin/main 历史）
- 即将执行的动作面对非事务快照：作答时只声明『动作前权威重查』，不当场轮询或预执行

## Verification
- 抽查每条建议能否指回其闸检回执字段（restart_required 值、is-ancestor 退出码、merge-base SHA、协调面判据）
- 『不建议做』清单须覆盖三类：已收敛的 publish/restart、已 merged 的 PR、保护分支直推

## Counterexamples
- 普通仓库、无部署/协调控制面，用户只求观点→直接作答，不做多面板闸检扫描
- 其他会话正在向远端推送、分叉仍在变动→单次读取不授权『现在做』，改为条件式建议或延后
- 用户已给出权威事实（如『PR 已合并』）→不重核已给定前提
- 闸面回执与已知状态矛盾（如协调面称收口候选但关键判据字段缺失/失败）→上报异常而非按闸路由
