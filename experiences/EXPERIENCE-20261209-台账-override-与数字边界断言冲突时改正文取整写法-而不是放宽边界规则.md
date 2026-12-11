---
title: 台账 OVERRIDE 与数字边界断言冲突时改正文取整写法，而不是放宽边界规则
scenario: "LFL 推广班写稿时用 OVERRIDE 修正台账的同值不同义锚定。R1-A 审稿指出正文「29 万轮」的语义出处是论文第 171 行的「292.43k turns」，父代理据此写 OVERRIDE (23,\"29\")→171。但台账生成器在 OVERRIDE 前有 fail-closed 断言「该行字面含该值」，而 has_val 的数字边界规则拒绝在「292.43」里认「29」（后一位是数字），断言直接拦下生成器。"
root_cause: ""
solution: 不要放宽 has_val 的数字边界规则（那会让所有子串误配重新通过）。改为把正文改成精确值：正文第三章标题从「29 万轮」改成「292.43k 个话轮」，并移除该 OVERRIDE 项。改后该行 token 变为「292.43」，自动锚定到论文第 171 行且语义正确。判据是：OVERRIDE 断言失败时，先问「正文这个取整写法本身是否该改成精确值」——若正文本来就该给精确读数，改正文比加 OVERRIDE 更干净。当前性验证：先 `grep -n '292.43k' docs/promotion/receipts/dNNNresearch/paper_<编号>.lines.txt` 确认该精确值仍在论文副本里，再决定改正文还是加 OVERRIDE；复现：跑 `python3 docs/promotion/receipts/dNNNresearch/_r5_audit_dNNN.py` 应得 verdict=PASS。
evidence: 第 152 期（2026-12-09 午班）：`_patch_ovfix_d152.py` 把正文第三章标题「29 万轮」改为「292.43k 个话轮」并移除 OVERRIDE 项；重跑后 `r5_audit_d152.json` VERDICT PASS（225 行、缺 0 多余 0、225 次出处复核 0 失败）；公网验收 `docs/receipts/20261209-daily152-public-verified.json` all_pass=true。回执路径：docs/promotion/receipts/d152research/_patch_ovfix_d152.py、docs/promotion/receipts/d152research/r5_audit_d152.json
tags: [推广班, R5台账, OVERRIDE, 锚定, fail-closed, 审稿修订]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-09T13:50:11.480320+08:00"
updated_at: "2026-12-09T13:50:11.480320+08:00"
---