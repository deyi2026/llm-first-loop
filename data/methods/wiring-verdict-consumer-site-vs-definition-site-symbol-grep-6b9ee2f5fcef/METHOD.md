---
method_id: wiring-verdict-consumer-site-vs-definition-site-symbol-grep-6b9ee2f5fcef
name: wiring-verdict-consumer-site-vs-definition-site-symbol-grep
description: 当任务要求核实某具名能力/角色是否已接入生产、或还剩哪些接线缺口时，不从描述文本、测试通过记录或自己此前结论推断，也不通读文件：在权威分支（origin/main）上对逐字给定的符号做一次 scoped grep，把命中按行形态分类——def/import 行只是'可用'，唯有出现在生产装配/入口路径中的调用行才算'已接线'；只精读调用点所在段落确认消费语义，逐角色给出 已接线/有基座但有具名缺口/未接线 三值结论。确认缺口后先查共享 lane 账本有无同域 open owner，有则把缺口规格移交给该唯一 writer，不另开竞争实现。
aliases: 这个功能到底接没接上生产主线, 是谁在真正用它而不是只是定义了, 光有定义不算集成完成, 剩余的活先找已有负责会话别自己另开, 在主分支上搜符号确认做到哪一步, 避免抢别人的活先查派工账本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:5582:413c65081609f9b0e6f9
evidence_refs: learning:learn:118269a73544
created_at: 2026-11-26T22:07:53.080216+08:00
updated_at: 2026-11-26T22:07:53.080216+08:00
---
## Trigger
任务书要求核实'是否已完成生产接线/集成'或列出剩余接线工作，且文本或既有回执中逐字出现具体符号名（函数/配置键/注册项）

## Discriminator
grep 回执中每条命中行的形态当时即可自分类：'def ...'/'import ...' 行只是定义可用性；调用行（foo(...)）且位于 factory/装配/入口文件才是接线证据。本集 6 条命中里 factory.py L257 的消费行使 Reviewer 判'已有基座'，pool.py L526 唯一调用点使 role_candidates 判'仅 execution 消费'——分类所需事实在 grep 回执里已完备

## Short path
- 先取一份同时含 PR 状态与 origin/main SHA 的回执，钉住权威分支真值
- 对逐字符号在 origin/main 的运行时源码目录做一次 scoped grep；按行形态把命中分为定义/导入 vs 调用
- 只精读调用行所在段落（生产装配函数），确认消费语义与配置流向
- 逐角色输出三值结论：已接线 / 有基座但存在具名缺口 / 未接线，每条附 file:line 证据
- 对确认的缺口，grep 共享 lane 账本找同域 open owner；命中则把缺口规格经 interop 通道移交给该 owner（留消息 id），不新开 writer
- 落 checkpoint 与交付回执：每项给 owner/SHA/测试运行证据，未完成项明确标注未完成

## Stop conditions
- 每个具名角色都已获得带调用点 file:line 证据的三值结论，无需继续枚举更多文件
- 全部剩余缺口要么移交给已确认 open 的现有 owner lane，要么显式列为未完成；不开始实现已有 owner 认领的缺口
- 完成项已有合并/闸门证据（merge commit、CI、push 闸 PASS），未完成项无完成冒充

## Verification
- 每条接线结论引用权威分支的调用点 file:line，而非自己先前摘要、测试通过文本或文档描述
- 空 grep 结果不得作为'未接线'证据，除非 refspec 是普通短引用（origin/main）：带引号 glob 的 refspec 配 2>/dev/null 会静默失败，须先用短引用重查一次再下负结论
- 移交回执含消息 id 与 owner session id，且目标 lane 的 open 状态与 owner 已从账本回执核实

## Counterexamples
- 符号只在测试/文档中命中，或调用点位于测试脚手架而非生产入口——结论为'未接线'，但本卡只给判定，不直接推导代码改动方案
- 被审计分支不是权威分支（陈旧 mirror、feature 分支）：命中分类整体失真，必须先钉权威 ref；本集第一次带引号 glob 的 grep 基本无命中即属此类陷阱
- 符号命中大量散布在无关子系统，仅靠定义/调用分类不足以收敛——改用命中分布分流（先 producer 线索直读实现）的既有方法
- 任务只给行为性需求、无逐字符号可 grep：本卡不适用，需先从设计文档/入口层定位候选符号
