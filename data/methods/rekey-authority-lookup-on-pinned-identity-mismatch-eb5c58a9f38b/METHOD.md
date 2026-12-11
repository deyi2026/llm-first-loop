---
method_id: rekey-authority-lookup-on-pinned-identity-mismatch-eb5c58a9f38b
name: rekey-authority-lookup-on-pinned-identity-mismatch
description: 协作指令已钉死受管记录的精确身份字段（version、head sha、owner），而按隐式上下文键（当前会话/latest/单条查询）取回的首条权威记录与任一钉死字段机械不一致时，第一未知量是'查询键错了还是前提错了'。裁决靠重查而非枚举：以钉死字段为谓词过滤权威账本，命中即绑定真实目标，取回记录归因为同会话旧代记录并仅在交付中更正归属；无命中才升级宽枚举或回查用户。绑定后立即继续 CAS/续权等既定步骤，不再扩大发现范围。
aliases: 查串了：取回的记录跟指令说的不是同一对象, 按head哈希当谓词直查受管账本, 先取回的是旧代记录先别采信, 身份字段对不上先换查询键别全量扫, 会话名下多条记录如何认准指令那条
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8028:e7fb250cdf45776fa6cd
evidence_refs: learning:learn:a780dcea8bb0
created_at: 2026-12-08T11:30:23.825043+08:00
updated_at: 2026-12-08T11:30:23.825043+08:00
---
## Trigger
指令文本钉死受管记录的精确身份字段（version/head sha/owner），而首个按隐式上下文键（当前会话、latest、单条记录查询）取回的权威记录与任一钉死字段不一致。

## Discriminator
取回记录与指令钉死字段的逐字差异在当时即可机械核对（version 与 head 两项同时对不上），且钉死字段在首个工具调用之前就已在指令文本中，足以直接充当账本查询谓词，把'全部记录里哪条是目标'缩成一次谓词命中，无需宽枚举或对取回记录做物理复核。

## Short path
- 先从指令中机械提取钉死身份字段（version/head/owner），把它们作为第一查询谓词，而不是用会话隐式键或'查我的记录'式取回
- 用谓词一次过滤权威账本，取得唯一匹配记录，并核对其余字段（owner/paths/worktree）与指令全部一致
- 把隐式键取回的记录归因为同会话旧代/兄弟记录：不动它、不阻塞，仅在交付中更正'先前核的是旧记录'
- 身份绑定后立即用匹配记录的字段继续既定后续（按其 version 做 CAS、续权请求绑定该 head/owner），不再扩大发现
- 仅当谓词查询无命中时，才升级为全量枚举或向用户回查前提是否过期

## Stop conditions
- 账本中存在与全部钉死字段逐字一致的记录：身份已绑定，停止发现，进入后续动作
- 按钉死字段查询无任何命中且账本自检一致：前提可能过期或复制有误，转宽枚举/用户确认，不得强选近似记录充当目标

## Verification
- 匹配记录至少 head_sha 与 version（或 owner）两项与指令逐字一致
- 不一致已被明确归因（键错/旧代记录），不遗留'账本与前提矛盾'的未裁决悬案
- 后续 CAS 的 expected_version 与记录 id 全部取自匹配记录，而非隐式键取回的记录

## Counterexamples
- 指令只给角色性指称（'当前那条'/'最新工作'）而无任何精确字段：隐式键与 latest 启发式合法，必要时全量枚举才是正路
- 按钉死字段查询无命中且账本内部自洽：更可能是用户前提过期或粘贴错，应回查用户而非采信取回记录或强行匹配
- head sha 匹配但 version 高于指令钉死值（他人已推进）：version 钉死降级为对比信号，以内容 sha 为强判别，重取当前 version 后再做 CAS
