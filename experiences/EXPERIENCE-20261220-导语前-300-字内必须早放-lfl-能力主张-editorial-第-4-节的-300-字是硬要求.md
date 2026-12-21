---
title: 导语前 300 字内必须早放 LFL 能力主张——EDITORIAL 第 4 节的 300 字是硬要求
scenario: d183 期导语（第 3 行引用块）先写论文元数据与免责声明，LFL 能力主张在约 450 字之后才出现 → R1-D 判 FAIL（前 300 字内没有能力主张）。
root_cause: 照搬 182 期惯例（同段末才有能力主张），没有按 EDITORIAL §4 的 300 字硬指标逐字数。
solution: "在刊头句后立即插入一句 LFL 能力主张（如「LFL 在上下文超长时把被裁的旧消息整份另存进档案、留下可检索的指针」），删掉段尾重复句，使 brand+能力主张都落在前 300 字内。当前性验证：先运行 python：取 docs/promotion/YYYYMMDD-lfl-daily-NN.md 第 3 行（去 \"> \"）的前 300 个字符，确认 'LFL' 与能力主张句都在窗口内；并 grep -n \"300\" docs/promotion/EDITORIAL-LFL-PROMOTION.md 确认条款仍有效。"
evidence: R1-D 回执 subagent_7590da513b22；R2 复核 subagent_9788f4176f07（给出 300 字截断位置证据）；STATUS 第6步。
tags: [promotion, 编辑规范, 导语, d183]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-20T10:19:01.415790+08:00"
updated_at: "2026-12-20T10:19:01.415790+08:00"
---