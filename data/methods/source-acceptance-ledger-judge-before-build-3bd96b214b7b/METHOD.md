---
method_id: source-acceptance-ledger-judge-before-build-3bd96b214b7b
name: source-acceptance-ledger-judge-before-build
description: 承接/收口类 Task 的 acceptance 已逐字绑定一组源记录标识符并要求『逐项对照源原文、不得缩水』时，acceptance 本身就是寻址+清单契约：候选面不是整个审计目录或方案文档全文，而是源 ID 指定的少数记录。推进顺序：摘出源 ID 清单 → 按精确 ID 一次定向检索定位源记录 → 机械展开每条 acceptance/done_when 原文成编号台账 → 逐条先判『已实现』（绑定 main/测试/部署证据），只有判为未实现的项进入实质交付范围。与『精确标识符先行搜索』互补：那条管怎么搜，这条管搜到后如何把复核收敛成台账并最小化开发范围。
aliases: 承接任务逐条对照源验收原文, 旧账收口验收台账, 源任务逐项复核先判定后开发, acceptance绑源ID先建清单, 遗留项逐条判定已完成未完成
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:758:5905ff3f9090b0da75e5
evidence_refs: learning:learn:0c85fcf905dd
created_at: 2026-12-20T10:11:48.714849+08:00
updated_at: 2026-12-20T10:11:48.714849+08:00
---
## Trigger
承接/收口类任务的 acceptance 已逐字给出源记录标识符（源 Task ID 等）与所在位置模式，且明文要求逐项对照源原文验收、不得以概括性说法一句略过。

## Discriminator
acceptance 文本自身已闭合两个未知量——『有哪些待验收项』与『在哪取原文』：每个源 ID 唯一确定一条源记录，验收粒度由源原文逐条定义。在读到该契约之后仍做全目录枚举、全量方案阅读或宽搜索，是在空间已缩定时重新扩散。

## Short path
- 从承接 acceptance 逐字摘出全部源 ID，形成待对照清单
- 用精确 ID 对声明的记录目录做一次定向检索定位源记录文件（不做全目录 ls）
- 机械解析各源记录的 acceptance/done_when 原文，展开成编号台账（cancelled/改写状态一并留痕）
- 对每条先做已实现判定：绑定当前 main commit/测试回执/部署证据；判为未实现的项才列入本 Task 实质交付
- 台账写 checkpoint；done 必须附 verified evidence，未实现项逐字保留源原文并保持 open

## Stop conditions
- 台账覆盖源 ID 展开后的每条验收，无『未对照原文』项
- 无证据的项一律不落 done，只记 open/缺口
- 实现缺口合入 main 并有门禁/测试回执后，该项闭环，不追加确认动作

## Verification
- 台账条数与源 ID 展开的验收条数一致，无遗漏、无合并缩水
- 每个 done 的证据引用可独立复核（commit hash/测试回执编号）
- 被改写过的源记录以原始账本原文为准并留痕差异

## Counterexamples
- acceptance 只有模糊描述、未给源 ID → 此时才需要先读方案文档/索引做发现，再展开台账
- 源验收项前提已失效且 Owner 明示允许简写 → 可按授权简写，但须留痕授权依据
- 源记录不可读或损坏 → 先修复寻址/取证，不凭记忆猜内容补台账
