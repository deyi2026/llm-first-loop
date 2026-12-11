---
title: 台账 has_val 的数字边界挡不住标识符里的数字（sha256 的 256、Section 4 的 4），修订后必须逐条看台账新增行而不是只看机检 PASS
scenario: LFL 推广班的 R5 数值台账用 has_val 做「出处行字面含该值」的判定，数字边界规则只拦「前后是数字」的情形。155 期连续踩到两类同值不同义锚定：①正文写「256 条存量上限」，出处区间里 src/llm_loop/desktop/operate.py 第 492 行含 sha256（算法名），has_val 判命中，锚错到第 492 行，正确出处是第 461 行 CONFIRM_TOKEN_MAX_RECORDS = 256；②R1-C 修订给图872 的 alt 新加「另有 4 次没有报告」后，台账新增一行把 4 锚到论文第 106 行的「See Section 4 for details」（章节号），正确出处是第 1193 行「4 runs have no report」。两处机检（r5_audit 的 n_source_failed）都是 0 失败，只有独立审稿（R1-A、R2）抓到。
root_cause: has_val 的数字边界只排除「前后是数字」的情形，不排除「前后是字母」的情形；sha256 的 256 与 Section 4 的 4 在边界规则下都是合法命中。
solution: "两条防法。①OVERRIDE 按「特征串 + 值」指定语义出处，并在生成器里断言该行字面含该值（fail-closed 仍保留），本班两条 OVERRIDE 分别是（「256 条存量上限」,256）→ operate.py:461 与（「另有 4 次没有报告」,4）→ 论文第 1193 行；OVERRIDE 的观测时间按路径区分论文/LFL。②修订后不只看机检 PASS，必须逐条看台账的新增行与被改动的行：本班台账由 136 行增到 137 行，新增那一行正是错绑行，R2 的回归检查靠「逐条点名 + 看新增行」抓到。可复用的判据是：凡正文改动涉及数字，必须重跑台账并把「行数变化」当作必看项。"
evidence: 本班回执：docs/promotion/receipts/d155research/r1_findings_d155.json（A-1 的原始 FAIL 与处置）、docs/promotion/20261210-daily-155-sources.md（OVERRIDE 行）、docs/promotion/receipts/d155research/_make_ledger_d155.py（OVERRIDE_BY_NEEDLE 与按路径区分观测时间的实现）、docs/promotion/receipts/d155research/r5_audit_d155.json（n_source_failed=0，即机检全绿但两处错绑仍在）、R2 子代理 subagent_b8bfd050536e 的回归发现 R-6。
tags: [R5台账, 同值不同义, OVERRIDE, has_val, 审稿回归, 标识符里的数字]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-10T14:05:58.641777+08:00"
updated_at: "2026-12-10T14:05:58.641777+08:00"
---

当前性验证动作（可执行）：
1) `grep -n 'CONFIRM_TOKEN_MAX_RECORDS = 256' src/llm_loop/desktop/operate.py` 应命中第 461 行（若行号漂移，OVERRIDE 的目标行必须同步改）。
2) `grep -n '另有 4 次没有报告' docs/promotion/20261210-lfl-daily-155.md` 应命中图872 的 alt 行；`sed -n '1193p' docs/promotion/receipts/d155research/paper_2612.08340v2.lines.txt` 应含 `4 runs have no report`。
3) 重跑 `python3 docs/promotion/receipts/d155research/_make_ledger_d155.py` 与 `_r5_audit_d155.py`，应得 rows=137、missing=0、verdict=PASS，且台账里 md 第 147 行的 256 指向 operate.py:461、md 第 111 行的 4 指向论文第 1193 行。
反例（不要这样做）：只把 has_val 的边界规则放宽成「前后不能是数字或字母」——那会让 256 在 operate.py 第 461 行也匹配失败（该行是 `= 256`，前一位是空格，可过；但 `df=4` 这类会被误杀），正确做法是保留 fail-closed 断言 + 按语义 OVERRIDE。