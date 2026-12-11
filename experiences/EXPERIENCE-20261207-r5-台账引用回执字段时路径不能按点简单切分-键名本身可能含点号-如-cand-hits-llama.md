---
title: R5 台账引用回执字段时路径不能按点简单切分——键名本身可能含点号（如 cand_hits.llama.cpp）
scenario: "LFL 推广稿的 R5 伴生台账（docs/promotion/YYYYMMDD-daily-NN-sources.md）出处列引用机器回执字段，路径形如 cand_hits.write_scope.n_lines_all，由台账脚本按点切分逐级下钻取字段。本次（d147，2026-12-07 晚班）LFL 侧盘点把「llama.cpp」当作检索词，cand_hits 的键名就是 \"llama.cpp\"；台账里写 cand_hits.llama.cpp.n_lines_all 时，脚本 split(\".\") 切成 cand_hits / llama / cpp / n_lines_all，下钻到 \"llama\" 即 KeyError，机检报 FIELD_MISS 'llama'，整单 verdict=REVISE（同时另有一条真错：md 第 23 行的 128 出处应挂论文第 77 行而非第 75 行）。"
root_cause: "回执字段路径被当成「点分固定层级」，解析器按 split(\".\") 逐段下钻；但 cand_hits 的键名本身就是检索词，检索词里可能含点号（llama.cpp），于是 split 把一个键切成两段，下钻必然 KeyError。"
solution: "1) 台账/审计脚本解析回执字段路径时，不要用固定的 split(\".\") 逐段下钻；改成逐级尝试最长键名：从当前层级起，把剩余各段用点连接、从长到短试键名，命中即取并跳过相应段数。2) 凡是把「外部字符串」当 JSON 键名的回执（检索词、模型名、数据集名、文件路径），都可能含点号，解析器必须能容忍。3) 机检的 FIELD_MISS 与「值不在被引行内」是两类失败：前者是台账脚本自身的路径解析问题，后者是稿件数值与出处不符——两类都要修，不能因为是脚本问题就跳过。当前性验证：跑 `python3 docs/promotion/receipts/d147research/_make_ledger_d147.py` 应得 verdict=PASS、n_source_check_fail=0；复现失败姿势：把该脚本里的解析器改回 `for k in s[2].split(\".\"): cur = cur[k]` 后重跑，应得 fails 里出现 `FIELD_MISS 'llama'` 且 verdict=REVISE。"
evidence: "docs/promotion/receipts/d147research/r5_audit_d147.json 首跑 verdict=REVISE、n_source_check_fail=3（其中两条 why=FIELD_MISS 'llama'）；修订脚本 docs/promotion/receipts/d147research/_patch_ledger_d147.py（把 `for k in s[2].split(\".\")` 换成逐级尝试最长键名的解析）；复跑 verdict=PASS、n_rows=212、n_source_check_fail=0"
tags: [R5台账, 回执字段路径, 点号键名, 机检, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-07T20:29:56.072669+08:00"
updated_at: "2026-12-07T20:29:56.072669+08:00"
---