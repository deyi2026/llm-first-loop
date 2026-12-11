---
method_id: read-gate-permission-surface-from-source-before-authorized-disposition-840a506705b9
name: read-gate-permission-surface-from-source-before-authorized-disposition
description: 当任务把『仅当现行规则允许时才执行』设为前置门槛（如受权代 Owner 释放他人遗留的合并队列占槽），且该受管工具的实现就在本地代码库时：资格裁决不靠猜政策、不靠直接请示审批、也不能靠试探——这类处置动作探测即执行（无 dry-run，试一次就是真实状态迁移）。正确顺序：先取工具 schema 拿声明合同（action 枚举、必填项、硬约束），再定向读实现的 action 分支与底层 store 方法，提取权限面：哪些字段承载鉴权、哪些仅展示；允许哪些状态迁移、终态是否不可逆；副作用是否溢出账本条目。权限面允许→以精确 CAS 版本+非空可归因 reason 经正式入口执行；存在本方无法满足的身份/租约门槛→不执行并精确上报。回执须与代码预测逐项吻合。
aliases: 代Owner清理失效占槽前怎么确认自己有资格, slot_owner到底算不算鉴权字段, 中止别人的合并队列项要不要额外审批, 受管入口让不让人代操作从哪确认, 没有试运行的动作先查规则还是先问审批
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:177:51e765e03a62fbd82399
evidence_refs: learning:learn:9784635a515c
created_at: 2026-12-08T23:05:25.731432+08:00
updated_at: 2026-12-08T23:05:25.731432+08:00
---
## Trigger
任务以『仅当现行规则允许时才执行』为条件，要求经正式受管入口对他人持有或已失效的条目做处置（abort/释放槽/清理），本方资格与所需参数未知；且该工具的实现位于本地工作区可读代码中。

## Discriminator
schema 与实现可本地直读，且处置动作『探测即执行』：资格问题无法靠试错回答，只能读实现的权限面。本集 schema 先声明 abort 是内建人工处置分支（必填 expected_version、abort 另需 reason、不执行 git 操作）；随后代码证实 slot_owner 仅展示不作鉴权、abort 仅需非空 reason+CAS+非终态、只清占槽字段不触 lane 本体——‘现行规则允许’由此成为可直读的代码事实，而非待审批问题。

## Short path
- 取正式工具精确 schema：action 枚举、必填参数、硬约束（如 expected_version 防覆盖）
- 用工具/模块命名词根做定向检索定位实现文件，不做全工作区内容扫描（大仓必然超时）
- 读 action 分支与底层 store 方法，提取权限面：鉴权承载字段 vs 仅展示字段、允许迁移与终态检查、副作用范围（是否触 lane 本体/自动清扫）
- 并行补齐处置前提事实：占槽时长、owner 为空、head 未并入 main、凭证到期——与资格核验互不阻塞
- 代码无身份门槛→按精确 CAS expected_version+非空可归因 reason 经正式工具执行；有无法满足的门槛→不执行，精确上报或走签发/审批路径

## Stop conditions
- 实现显示硬前置本方无法满足（终态不可逆、身份/租约绑定不符）→停止并精确上报
- 回执确认迁移成功且与代码预测一致（版本精确 +1、槽清空）→停止，回传真实终态
- 前提核验与『失效』描述矛盾（条目仍活跃、head 已并入 main）→不处置并回报差异

## Verification
- 回执版本号相对执行前读到的值精确递增 1（CAS 未被并发覆盖）
- 状态迁移与代码迁移表一致（如 merging→aborted），占槽时间戳清空
- 副作用面与代码一致：lane 本体/分支/源码未被触碰，reason 原文落账并追加事件
- schema 声明与源码实现交叉一致；冲突时以活 schema/真实回执为准，不信单侧

## Counterexamples
- gate 实现不在本地（宿主侧/远端服务）：资格只能来自声明文档或正式查询，不得凭猜
- 存在廉价 fail-closed 探测调用（拒绝不落状态）能回答『我的输入会不会过』：先探一次再按需读实现，与本法的先读后动相反（与 call-fail-closed-gate-once 卡互补分流）
- 任务书明令 review-only/禁止读实现，或拒绝码本身就是合同（命名缺失字段类）：走差分补参，不读码
- 动作含账本条目之外的不可逆副作用（删分支/关 Lane/改源码）：代码许可不替代明示授权范围
