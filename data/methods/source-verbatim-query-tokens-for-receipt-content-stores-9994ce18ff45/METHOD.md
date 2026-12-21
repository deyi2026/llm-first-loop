---
method_id: source-verbatim-query-tokens-for-receipt-content-stores-9994ce18ff45
name: source-verbatim-query-tokens-for-receipt-content-stores
description: 向以原始回执/日志为记录内容的检索面（如 search_evidence、记忆库）定位某次已发生事件的细节时，查询 token 必须能在某份已见源文本中逐字核对（文件路径、断言文本、错误码）。临场自创的叙事标签、翻译或概括词（如“首轮红”“并行全量”）对字面匹配索引是不可见 token，一个即可把整条查询拖成假阴性 miss。miss 后的第一动作是拿 miss 回执回显的查询串逐词对照手头源文本、剔除不可证 token 后重发，而不是换检索面；命中 file:line 与断言全文后即停发现，转入决定性动作（单文件复跑），不再做全目录搜索。
aliases: 搜证据要用回执原文词, 查不到先检查查询词, 自己编的说法搜不到记录, 别拿叙事词去搜日志, 日志库检索逐字匹配, 证据搜索词从哪抄
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2319:d2d5908945ea041fc68f
evidence_refs: learning:learn:27ce17df96b5
created_at: 2026-12-19T00:03:55.761562+08:00
updated_at: 2026-12-19T00:03:55.761562+08:00
---
## Trigger
需要在回执/日志型检索面中查找一条已发生事件的记录，且含该事件逐字片段的源文本（如 CI job 回执）已在手；查询动机来自已读回执中的结论（如 FLAKY-PASS 汇总行），而不是凭空探索。

## Discriminator
首次查询串本身就同时含两类 token：逐字源 token（tests/unit/test_review_risk.py、FAILED）与自创叙事词（“首轮红”“并行全量”）。前者证明手头 R9 回执已提供可逐字引用的失败素材；后者在任何已见源文本中都不出现——回执型检索面按字面匹配，不可证 token 会拖垮整条查询。这一组成在发起查询前即可对照手头回执自查。

## Short path
- 从手头 CI job 回执摘取失败事实的逐字片段（文件路径、断言行、errno）——解决未知量：首轮红到底红在哪个断言与位点
- 仅用这些可证 token 构造检索（或按 recency 列表直接取已入账条目）——解决未知量：库里是否有对应 evidence 登记
- miss 时先剔除自创词重发，不换检索面——解决未知量：是查询词问题还是记录缺失
- 命中后停发现，转入决定性动作：对点名文件用项目 venv 单文件复跑（pytest -q）——解决未知量：抖动还是确定性回归
- 复跑绿且位点与首轮红一致 → 判环境性抖动；随后 lane 路径登记、checkpoint 回填证据、报告 FLAKY-PASS 与 base 过期，停等用户裁决

## Stop conditions
- 命中条目已含 file:line 与断言全文且同源 job_output 已入账——不再发起全目录 search_files 或继续换措辞全库搜索
- 剔除不可证 token 后仍 miss → 该记录可能真不存在，改用 recency/list 类入口而非继续猜词
- 单文件复跑回绿且失败位点对上 → 抖动判定完成，转入登记与证据回填

## Verification
- 命中条目内容覆盖查询所用全部 token（如 test_review_risk.py:164、assert 'high' == 'medium'）
- miss→重发后 hit 数从 0 变为 5/5、match_char 明确，证明差异来自 token 修正而非碰运气
- 复跑（30 passed）针对的正是首轮红同一文件，排除换文件假阳

## Counterexamples
- 目标事实尚未出现在任何已见回执中（真正的新发现）——没有可逐字核对的素材，此时语义/概括查询才是正解
- 检索面明确支持语义/embedding 召回——自创词可被语义命中，不必强制逐字
- 要找的是工作区未知文件或未登记产物，而非已发生事件的记录——文件级检索合适，本方法不适用
