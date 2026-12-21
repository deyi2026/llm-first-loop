---
method_id: unique-hit-ends-discovery-switch-to-intra-blob-structural-reads-057d0aa8e3f0
name: unique-hit-ends-discovery-switch-to-intra-blob-structural-reads
description: 后台作业终态后要从大日志报告指定结论行时，检索/证据回执一旦显示命中 1/1、且唯一 ref 的 source 就是已入手的那份作业日志，『哪个 artifact』这一未知量即告清空；再换关键词重扫是在枚举一个已穷尽的空间，属零收窄动作。剩余未知量只剩『artifact 内第几行』，应改用 artifact 自身结构定位：尾部范围读取拿最终 ✅ 结论行与汇总，按编号门禁段（如 [3/5]）做锚点范围读拿中途阶段结论；仅当结构给不出先验时才用一次关键词检索辅助。退出码以 wait 终态回执为权威，与尾行互证。
aliases: 千行CI日志怎么只捞结论行, 别换着关键词反复搜同一份日志, 各阶段PASS行在大日志哪里, 作业跑完只取最终结论怎么读, 搜索唯一命中后就改定点读
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:ee36137f-821a-4f95-ade3-ac4afedc7845:54:e7b0dfe71ed947de5a8f
evidence_refs: learning:learn:f99370aeac57
created_at: 2026-12-21T08:17:18.626861+08:00
updated_at: 2026-12-21T08:17:18.626861+08:00
---
## Trigger
后台作业已达终态，需要从其捕获的大输出（远超当前预览所见的部分，如上千行）报告具体带标签的结论行（各门禁 PASS、最终 ✅ 行）与退出码；该日志整体已被回执唯一锁定（检索命中 1/1，或 job_output 回执来源明确），但只看过头部预览。

## Discriminator
当时已可见的回执事实：search_evidence 命中 1/1 且唯一 ref 的 source=job_output 即已入手的那份日志；job_output 回执给出总行数（1176 行）与编号门禁结构（[1/5]…）；wait 的 job_terminal 回执已给出 exit 码。这三条共同说明发现阶段已结束，未知量只剩行内位置。

## Short path
- 退出码未知量：直接取 wait job_terminal 回执的 exit 值作权威，不从日志二次推导
- 结构先验未知量：job_output 头部预览确认总行数与编号门禁骨架（[1/5]…），后续定位全部以此为锚
- 最终结论未知量：对该唯一 ref 做一次尾部范围读，拿到末行 ✅ 总结与整体汇总
- 中途阶段结论未知量（如 pyright）：按编号段算出大致区域做一次锚点范围读；仅当编号/结构给不出先验时才用一次关键词检索定位
- 互证后停止：报告的每条结论行与 exit 码方向一致（如 ✅ 通过 ↔ exit=0），全部请求项在手即收束

## Stop conditions
- 退出码与所有被要求报告的结论行（含 pyright、最终 ✅ 行）均有该唯一 ref 的指定范围读取或片段回执作证
- 用户要求的报告项已全部取自权威来源；此后不再对同一 ref 发起新的换词检索或重复读取

## Verification
- 每条报告的结论行可溯源到该 evidence ref 的具体范围读取或检索片段，而非记忆重构
- 退出码来源是 wait 终态回执，且与日志尾部结论行方向一致（exit=0 ↔ 末行 ✅ 全链路通过）
- 结论行全部到手后没有继续同 ref 的关键词重扫（检查是否存在 duplicate 检索）

## Counterexamples
- 检索命中多个 ref、或唯一 ref 不是已入手 artifact：『哪个 artifact』未知量未清空，继续用检索消歧，不要跳到定点读
- 作业失败且失败位置未知：『最终结论在尾部』的结构假设不成立，应按尾部优先的失败结论取回法定位失败阶段，必要时宽检索
- 日志无编号段落等结构、且结论行关键词形态未知：逐关键词检索本来就是正确的行定位手段
- 日志很短且主体已完整在上下文中：无需任何再读取或检索
- blob 不支持范围/水合读取：改用捕获工具自身的偏移分页，而不是靠检索片段拼凑
