---
method_id: briefing-flagged-pending-dependency-caps-discovery-and-escalates-8fa0c7d1a10f
name: briefing-flagged-pending-dependency-caps-discovery-and-escalates
description: 任务书被明确标注为『待生效/他属』的外部依赖（如受管安装所需的 SSH 目标 user@host），本地发现预算应封顶：任务书里的环境限定词本身就是先验，第一次确定性失败探测（NXDOMAIN、config 无条目）或第一条跨会话权限拒绝即是终局信号，继续换 store 枚举（审计历史、goal、evidence）只会重复拒绝。正确收口：把『缺哪个精确事实』记为阻断项并引用限定词+拒绝回执，向用户/属主索取，同时继续本会话可独立完成的收口工作。
aliases: 他会话的证据别硬翻, 依赖还没生效就别急着连, 找不着目标主机先问用户, 断了线索及时列阻断, 别在审计堆里捞连接地址
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8127:b46b47b6b8d0b028fa05
evidence_refs: learning:learn:3f4b90afc5e1
created_at: 2026-11-29T00:59:21.025902+08:00
updated_at: 2026-11-29T00:59:21.025902+08:00
---
## Trigger
需要某个运维事实（如受管安装的目标主机/SSH user@host），而任务书已将其标注为待生效/未就绪/他属；本地多条来源（ssh config、主机名直连、审计历史、goal/evidence store）的查找开始连续失败。

## Discriminator
当时已可见的两条事实：①任务书原文已声明该依赖未激活（『直连待生效』）；②goal/evidence 查询返回确定性跨会话拒绝（归属其他会话、reason/evidence_refs 不授予、evidence 不可读）。同一权威体系下后续任何 store 枚举都不可能产出该事实——发现空间已被压缩到『只能向属主索取』。

## Short path
- 动手检索前先从任务书提取依赖状态限定词（待生效/旧版本/无 tag），作为本次发现的预算上限
- 对被标注通道做且仅做一次可达性探测（读一次配置或一次连通测试）
- 探测确定性失败或遭遇跨会话/权限拒绝时，立即停止发现：记精确阻断项（缺什么事实、引用限定词+失败回执原文）
- 向用户/属主会话索取该事实，同时并行推进与该依赖无关的收口工作（构建、发布、核验）

## Stop conditions
- 用户提供了目标事实（如 user@host），转正常执行流程
- 探测显示依赖已激活（连通成功），恢复标准发现与安装流程
- 本会话可独立完成的工作全部收口且用户暂不可达：park 在带阻断项的如实汇报，不再新增探测

## Verification
- 阻断项条目逐字引用任务书限定词与失败/拒绝回执（错误串、denial reason、错误码）
- 复查调用轨迹：同一权威体系给出拒绝后，不存在对同体系其他 store 的后续探测调用

## Counterexamples
- 任务书声明依赖已就绪/激活但探测失败：此时跨 config/历史/goal/evidence 的完整发现是正当的，不应过早升级问人
- 目标事实存放在本会话自己的 store 中：正常定点查询即可，不涉及升级
- 失败呈瞬态特征（超时、偶发解析抖动）而非确定性 NXDOMAIN/权限拒绝：先重试一次再做分类
- 待生效依赖位于关键路径且用户不可达：改用有界轮询等待，而非立即 park 汇报
