---
method_id: classify-straggler-receipt-by-gate-fields-and-tracked-refs-not-name-0c08b16efd97
name: classify-straggler-receipt-by-gate-fields-and-tracked-refs-not-name
description: Owner 裁决把某类产出豁免出审核/提交/push，而仓内规则文本仍写『一律写某正式落点』、现场还有落在该目录的遗留产物时：只用三件在手的可观察证据定类——产物自带的机器可读类型字段、被审对象自述的交付状态、对回执与被审标识的一次已跟踪文件引用 grep 计数；文件名与所在目录不作证据。零真实代码引用→复制进 ignore 覆盖的本地归档（原路径映射+逐文件 sha256/size/mode/mtime+恢复命令），副本哈希逐字节等于原件后才移除原件，已跟踪历史零改动；有真实引用→保留原位并给精确引用。再对声明该落点的规则文本定义面（skill/规则行/README）做 hunk 级最小纠偏，隔离树内跑目录守卫测试与 ignore 契约检查。
aliases: 多出来的回执怎么归类, 哪份回执才算代码交付证据, 裁决和仓内规则打架听谁的, 搬走文件前先对副本哈希, 免审产物怎么安置
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:1176:f66f4ce43f27f5ea847d
evidence_refs: learning:learn:8de190a0acad
created_at: 2026-12-06T15:07:35.742011+08:00
updated_at: 2026-12-06T15:07:35.742011+08:00
---
## Trigger
存在类别豁免裁决（某类产物不入库/不审/不推），但规则文本仍声明所有产物写同一正式落点，且现场有遗留产物需裁决去留；或需清点『真实代码回执』与豁免产物的边界

## Discriminator
①产物头部的类型字段（gate/rule，如 gate=article 指向文稿闸）②被审对象（issue 字段指向物）自述的报告类型/交付状态/是否已发表 ③git grep 对回执标识+被审标识在已跟踪文件中的引用计数。三者齐备前不定类；未跟踪产物的定位直接走 git 枚举，工作区内容搜索对未跟踪文件可能零命中

## Short path
- 未跟踪产物定位：git status --porcelain / ls-files --others 定点枚举目标目录，不重试工作区搜索
- 读产物头部类型字段与 issue 指向，解析它审的是什么
- 读被审对象自述（报告类型/交付状态/是否发表）
- 一次有界 grep：回执标识+被审标识在已跟踪文件中的引用，数出真实代码/治理引用
- 零引用→哈希校验后移入 ignore 覆盖目录：manifest+SHA256SUMS+恢复命令，副本哈希=原件才移除原件
- 有真实引用→保留原落点并逐条给精确引用，不按名字豁免
- 隔离树内对规则文本定义面做 hunk 级最小修订，跑目录守卫测试

## Stop conditions
- 分类已由类型字段+自述+引用计数三重证据钉死，不再扩大核查面
- 归档副本与原件哈希一致且 shasum -c 全部通过，移除原件后已跟踪历史零改动
- 守卫测试隔离树内全绿、正式落点 check-ignore 契约未变
- 未跟踪真实代码回执数已清点并回执给交接对象

## Verification
- 副本 sha256 与原件逐字节一致后才移除原件；shasum -a 256 -c 全 OK
- git grep 回执标识/被审标识命中数与结论一致：零命中才归档，命中则逐条给出精确引用
- 隔离树内目录守卫测试通过；git check-ignore 对正式落点仍无命中（机械保障契约未破）

## Counterexamples
- 回执被已跟踪文件真实引用（代码审查/合并门禁或交付文档引用它）→ 它是交付证据，保留原落点并入库，不归档
- 类型字段缺失或与被审对象自述矛盾、内容无法定类 → 不按假设归档，把分类问题交回裁决方
- 没有豁免裁决、规则文本仍是现行权威 → 名义上像豁免类的产物仍按文档写正式落点，不预先迁移
- 被审对象是即将公开发表的正文本身 → 豁免不覆盖内容/平台安全审查义务，发表前仍须有效 PASS 回执
