---
method_id: immutable-binding-lane-migration-close-move-reopen-with-identity-parity-0de456691b74
name: immutable-binding-lane-migration-close-move-reopen-with-identity-parity
description: 当 lane 等受管身份对象的关键绑定字段不可变，而外部签发器硬性要求 workspace 位于 repo/.worktrees 且等于 lane.worktree 时，唯一正规拓扑是：先以 checkpoint+源码证实约束，只读 preflight（在飞 child、目标路径、同 branch/worktree 占用、Goal/Task 归属）；按 SHA 清单核验候选内 untracked 辅助文件后迁出候选外独立保全；lane_close CAS 且 reason 写明『仅路径迁移未交付』（不标 merged、不关 Goal/Task）；git worktree move 不带 force（失败先保全原树）；lane_open 逐字沿用 branch/goal/task/session/role/base/paths 并回读账本核 paths sha 与旧 lane 一致；用与安装签发器同字节的仓库脚本重新生成未签名请求并机械核验。物理树位置改变 ⇒ 新身份：旧 PASS/凭证不签发到新 lane，仅做一次必要新审查。
aliases: worktree 搬家后 lane 怎么继承, 签发器要求 workspace 在 .worktrees 下怎么办, 候选目录迁移后重新签 lease, 物理搬工作树保留审查证据, 旧测试 PASS 搬了目录还算数吗
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4835:7d03878e385ba21688e5
evidence_refs: learning:learn:88b928150b71
created_at: 2026-12-06T16:21:58.822130+08:00
updated_at: 2026-12-06T16:21:58.822130+08:00
---
## Trigger
需要把一条在途受管 lane（连同候选工作树）合法迁到新 worktree 路径以重新获得签发/准入资格，而其绑定字段（lane.worktree）不可变、外部签发器硬性要求 workspace 位于 repo/.worktrees 且等于 lane.worktree。

## Discriminator
任务开始前已可见的两组事实合取：①上一轮 checkpoint 与 lane.py 源码均表明该绑定字段不在 _MUTABLE_FIELDS（不可 in-place 改绑，直改账本/伪造 session 被禁）；②签发器源码硬校验 workspace.parent==repo/.worktrees、(worktree/.git).is_file、realpath==自身、uid 归属一致。⇒ 唯一可行拓扑是 close→物理 move→逐字身份 reopen；且物理树位置改变意味着新身份，旧凭证不随业务连续性迁移。

## Short path
- 未知量『绑定字段能否 in-place 改』：读上轮 checkpoint 并定点核源码（_MUTABLE_FIELDS、签发器 workspace 硬校验）→ 证实不可 ⇒ 唯一拓扑 close→move→reopen，不走 update/直改账本/伪造绑定
- 未知量『现在迁移是否安全、身份字段是否齐全』：只读 preflight——在飞 child=无、目标新路径不存在、在途 lane 无同 branch/worktree、账本当前行与 Goal/Task 归属匹配
- 未知量『迁移会不会丢辅助资产』：按既有 SHA 清单逐文件核候选内 untracked 原件字节 → 整体迁入候选外独立保全目录 → 复验逐文件 sha 一致
- 未知量『旧 lane 能否合法让位、物理树能否安全搬家』：lane_close CAS（expected_version，reason=仅路径迁移继承未交付，不标 merged、不关 Goal/Task）→ git worktree move 无 force，失败预案=先保全原树再用正规新 lane 恢复
- 未知量『新身份登记是否与旧身份等价』：lane_open 逐字沿用 branch/goal/task/session/lane_role/base/paths 到新绝对路径，lane_update CAS 置 active+head → 回读账本比对 paths sha 与旧 lane 完全一致
- 未知量『面向新身份的签发请求』：用与安装签发器同字节（sha 相同）的仓库脚本生成未签名请求，机械核验 keys 闭集/TTL/快照与账本+git 逐项一致，交 Owner TTY 命令即停

## Stop conditions
- preflight 发现目标路径已存在/被占、有在飞 child/job 或同 branch/worktree 在途 lane → 停止迁移，先解决占用
- 源码/回执证实绑定字段可 in-place 更新或签发器对该路径无硬形状约束 → 不迁移，直接走正式 update
- 新 lane 身份等价（paths sha 与旧 lane 一致）且未签名请求全项核验通过 → 停止，等授权方批准

## Verification
- lane_close/lane_open/lane_update 均有正式 CAS 回执，回读账本核对 worktree=新绝对路径、owner_session 不变、version 递增
- paths 清单 sha 与旧 lane 完全一致；HEAD/index/staged 迁移前后不变、untracked=0
- 保全目录逐文件 sha 复验全 OK，源目录消失、既有证据/副本目录未动
- 请求文件 raw==canonical+换行、TTL 未过期、snapshot 字段与账本+git 逐项一致，上报绝对路径与 sha256

## Counterexamples
- 只是登记记录把 worktree 写错（如 ~ 相对路径）而物理树从未移动：属缺陷修复，身份逐字一致使旧 PASS/独审回执按身份绑定继续有效——不适用『物理迁移 ⇒ 新身份 ⇒ 不签发旧 PASS』分支（见 prior-run-idempotency-probe-then-immutable-field-lane-close-reopen）
- 绑定字段在 _MUTABLE_FIELDS 内、或闸门约束只是建议性改道而非 schema 硬校验：直接 update/改道即可，close+reopen 会白白打断 lane 连续性并触发不必要的新审查
- 目标新路径被其他在途 lane 占用、或存在在飞 child/他人占用：先解决占用，不得强行 move
- 候选身份尚未冻结（HEAD/index/staged 仍在变）：先冻结身份再迁移，否则新请求快照绑不上、迁移白做
