---
title: 改稿会让已取得的发表资格失效，且图内标题/图注 alt/正文引用三处需同步
scenario: 宿主发表资格取得后改正文导致资格作废，且图内脚注/图注 alt/正文引用三处需同步
root_cause: ""
solution: 内容与行号定稿必须早于页面注入与取资格；改稿后按 clear→prepare→title→ai→verify→preview_refresh→重取资格 重来一轮；改一处要连带核对图内脚注、图注 alt 与正文引用
evidence: STATUS-20261201-daily128.md 第 5、6、7 步；receipts/d128-admission.json（两次准入的 child_id 与 candidate_sha256）；receipts/d128research/ref_pairs_check_d128.json。
tags: [promotion, 发表, 规则二十八, 行号同步, 发布]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T09:18:56.852595+08:00"
updated_at: "2026-12-01T09:18:56.852595+08:00"
---

场景：LFL 推广班次在页面上已注入正文、随后又改了主稿（如修正一处图注行号）。

后果：宿主发表资格按整树摘要冻结，改稿后原资格在消费时失效，必须重新注入页面、重新预览、重取 review_admission 资格。本班因此多跑了一轮约 6 分钟的宿主审查。

同时暴露一个易漏点：图内脚注、图注 alt、正文里的行号引用是**三处**，改一处必须三处同步（本班 fig740 与 fig741 各有一次图内脚注与正文不一致）。

处置顺序（可复用）：先做内容与行号定稿 → 跑机检 → 生成 HTML → 注入页面 → 取宿主资格 → 确认发布。若在取资格后再改稿，按「clear → prepare → title → ai → verify → preview_refresh → 重取资格」重来一轮。

证据：2026-12-01 第 128 期，第一次宿主准入 child subagent_e6dc1e0cff4d（candidate 814567b2…）PASS 后改正文导致资格失效，第二次 child subagent_0f820bc05d71（candidate 628a6776…）PASS 才发布。