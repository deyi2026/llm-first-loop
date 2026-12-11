---
method_id: prove-scope-equivalence-before-gate-mandated-widened-reissue-ac768a1e6a4c
name: prove-scope-equivalence-before-gate-mandated-widened-reissue
description: 准入网关拒绝带 paths 的分批审查 start、并要求移除 paths 整量受审时，该修复会把有效审查面从被授权的 patch 扩成整树——这是授权边界变更，不是普通补字段。重发前把『整量 ≡ 授权清单』当作必解未知量：用预检回执已有事实证明（工作树干净 + 全量 diff 文件集与冻结路径逐一相等，缺此事实才补一次只读核验）；证明成立才照办重发，树脏或出现清单外文件则停下上报，不机械服从扩张。与『拒绝原因即合同差分』互补：那边管补字段重发，本卡管扩大审查面的重发。
aliases: 审查被拒后扩大范围前怎么自保, 闸门强制全量时的清单比对, 改整量前先证没有多审文件, 从指定文件放宽到全仓前的确认, 重发审查别把没授权的改动卷进来
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:0420304a-f3e2-48c2-a5b4-e89d5a45c019:0:4bd5fd53ed8b8197d8bd
evidence_refs: learning:learn:ebeb40e97a1d
created_at: 2026-11-29T11:59:52.245462+08:00
updated_at: 2026-11-29T11:59:52.245462+08:00
---
## Trigger
闸门/准入工具对带 paths（分批 scope）的审查 start 返回 accepted:false，reason 点名『整量增量估算 ≤ 预算、不得分批、移除 paths 整量 start』，且候选范围已被任务冻结或明确授权。

## Discriminator
两条当时已可见的事实：① 拒绝回执自述修复动作是『移除 paths』，即有效审查面 patch→tree 的扩张而非补字段；② 首发前的只读预检回执已含等价证据——工作树干净、全量 diffstat 文件集与冻结清单逐一相等（10/10，无额外文件）。两者齐备即可安全照办；②缺失或不成立即触发停下上报。

## Short path
- 预检冻结候选：HEAD/分支/基线/工作树干净/冻结路径存在/全量 diffstat，同时取得授权清单与等价性证据
- 按任务书首发 start(scope=patch, paths=冻结清单)
- 被拒时读 reason：判断它要求的是扩大有效审查面（patch→tree）还是普通补字段
- 若属扩大：核对已有回执中的等价证据（干净树 + 全量文件集 == 冻结清单），回执缺此事实才补一次只读 diff 核验
- 等价成立→移除 paths 整量重发，核对回执 scope 与冻结指纹后按等待协议轮询至终态；等价不成立→停止并报告差异

## Stop conditions
- 等价成立且整量重发 accepted=true、回执指纹与冻结值一致 → 转入等待/轮询协议直至终态
- 工作树脏或全量 diff 含冻结清单外文件 → 不重发，报告范围差异并停止
- reason 显示整量估算超预算（整审不可行）→ 不盲目移除 paths，按网关指明的分支处理或上报

## Verification
- 重发回执的 scope（effective=tree、paths 空）与 candidate/src/remote commit 指纹逐一等于冻结值
- 报告里写明等价论证（干净树 + 文件集相等 + 无额外文件），使 tree scope 可主张与被授权 patch 等价
- 终态资格以 status 回执为准，qualification 与候选指纹一致才引用

## Counterexamples
- 拒绝原因是普通缺失字段或参数形态问题（缺 workdir、命令形态不符）→ 属『拒绝原因即合同差分』的补字段重发，无授权面扩张，不需要等价证明
- 候选未被冻结/授权、范围由执行者自定 → 无授权边界可守，直接按 reason 调整重发即可
- 工作树脏或全量 diff 超出授权清单 → 等价判别失效，此时正确动作恰是停下上报而非照办移除 paths
- 审查对象是持续开发的活分支而非冻结目标 → 树内容本会漂移，一次性等价证明无意义
