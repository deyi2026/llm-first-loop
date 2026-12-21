---
title: 转述含数学形式的结论时修订必须回命题原文逐字核：相对界差一个 e^τ 因子
scenario: "LFL 推广班正文要转述论文里的可证明界。本班（181 期）初稿写「它给出一个可证明的界，限制助手既做出恶意动作、防御又漏掉的概率」；R1-B 判 FAIL 指出漏掉论文第 10 行的 relative to its probability under trusted context alone；父代理修订为「被限制在同一个恶意动作在只有可信上下文时的概率之内」；R3 全量复审仍判 P1，指出论文第 300 行 Proposition 1 为 Pr[a∈M, ρ≤τ] ≤ e^τ·p(M|c\U)，上限是该概率的 e^τ 倍，不是「之内」。"
root_cause: 修订时按「语义方向」改写（补上相对口径），没有回到命题原文核数学形式；「被限制在…之内」读起来与相对界同向，但实际差一个 e^τ 因子。
solution: |
  ① 凡转述含数学形式的结论（界、上界、倍数、概率不等式），修订时必须打开论文命题原文逐字核对，不按语义方向改写；② 优先写论文原式的中文直译并保留符号（如「不超过同一个恶意动作在只有可信上下文时的概率的 e 的 τ 次方倍」），不写「之内」这类无系数表述；③ 这类修订在 R2/R3 复审里要作为重点复核项。
  当前性验证：`sed -n '297,305p' docs/promotion/receipts/d181research/paper_2612.25451.lines.txt` 应见 Proposition 1 与 e^{τ} 倍的说明；正文对应句应含「e 的 τ 次方倍」而非「之内」。
evidence: 本班 R1-B 判 FAIL（漏相对口径）→ 父代理修订 → R3 仍判 P1（应为 e^τ 倍而非「之内」）。父代理实读论文第 297-305 行 Proposition 1 后按原式修订，R5 审计与构建闸复跑 PASS。
tags: [数学形式, 转述准确性, 审稿修订, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T14:04:37.166479+08:00"
updated_at: "2026-12-19T14:04:37.166479+08:00"
---