---
method_id: underdisclosed-gate-receipt-consume-path-as-reuse-contract-2fb183f4a549
name: underdisclosed-gate-receipt-consume-path-as-reuse-contract
description: 一次性审查资格的 status 回执只是披露子集（qualification/sha/reviewer/kind/scope 加几句口径），缺 target、approved_base、有效期、consumed 等绑定字段。任务若问“能否复用到另一动作或状态迁移、何时失效”，答案不在回执里、也不在重复探测里，而在闸门实现的消费路径：逐条枚举消费时校验（identity 字段、commit 后 fingerprint 容错分支、TTL/内存态、跨 kind 桥接、独立准入旁路），并对每条可现场核验的谓词做只读核验；容错分支还会暴露顺序陷阱（如先 push 空 delta 会白耗一次性资格），这只能从代码读出。回执不可见字段如实标注为核验缺口，不当作已验证。
aliases: 凭证没写明的授权边界去哪确认, 旧审查通过能否拿去推别的动作, 消费那一刻到底检查什么条件, 授权会在什么情况下作废, 先提交还是先推送的顺序陷阱
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:371:c721bd3e6a680ec1ab08
evidence_refs: learning:learn:1fc262b33ef5
created_at: 2026-11-29T23:17:09.492155+08:00
updated_at: 2026-11-29T23:17:09.492155+08:00
---
## Trigger
闸门/准入工具回执确认资格存在且 PASS，但任务要求裁决“绑定、有效期、能否复用到另一动作或状态迁移”，且回执字段清单缺少这些裁决所需输入（绑定面、TTL、是否已消费等）。

## Discriminator
回执是披露子集：字段覆盖小于问题所需输入，缺的正是绑定/时效字段；同时资格签发方可按工具名在本地源码定位。裁决语义的唯一权威是消费路径代码，不是回执口径，也不是重读回执或宽内容搜索。

## Short path
- 按指令先用闸门自身查询（如 status）取回执，确认存在性与当前有效性——资格状态归闸门管
- 对照问题清单盘点回执字段，点名缺失的裁决输入（绑定面、TTL、consumed）
- 按工具名定位实现文件，直读消费/校验路径：枚举消费时逐项检查（identity 字段、fingerprint 容错分支、TTL/内存态、跨 kind 桥接、独立准入旁路）
- 对每条可现场核验的消费谓词做只读核验（HEAD vs 基点、暂存树哈希 vs 声明树、远端 refs、gate 文件字节 vs 常量）
- 汇总已核事实与必须同时成立的条件；回执不可见字段显式列为缺口；停止，不做状态变更

## Stop conditions
- 消费路径检查项已枚举完，可现场核验的谓词全部核毕
- 资格状态本身存疑（可能已消费/过期/进程重启）——不得从代码推断状态，回到闸门查询
- 所需事实已由权威面覆盖，继续读实现只会加宽搜索

## Verification
- 每条结论可指回三类权威之一：闸门回执、消费路径代码行号、现场只读命令输出
- 回执不暴露的字段显式标注“未直接核到”，推断值与实测值分开陈述
- 跨动作复用结论双向核对：不可桥接的方向与根本不需要资格的独立通道都要给结论

## Counterexamples
- 未知量是资格还在不在/是否已被消费：只能问闸门（start/status），读源码还原状态是禁用旁路（ask-the-gate 卡的领地）
- 回执已含全部裁决字段且任务不跨动作/状态迁移：直接按回执执行，不必读大段实现
- 闸门是黑盒、本地无实现可读：按合同文档或拒绝回执自述的补救通道处理，不猜消费语义
- 复用窗口是否命中取决于工件身份哈希匹配：先零成本比对冻结哈希与当前工件（review-reuse 卡的领地），不是读代码
