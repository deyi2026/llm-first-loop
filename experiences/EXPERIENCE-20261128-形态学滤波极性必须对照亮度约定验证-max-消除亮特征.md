---
title: "形态学滤波极性必须对照亮度约定验证（max≠\"消除亮特征\"）"
scenario: "CTP reader v1.0 缺墨桥接滤波在 L3 真实照片上 24/24 全灭（边框环拒读、环单元中位灰 210-255），与\"桥接白缝\"的设计意图完全相反；极性修正（min→max）后同批照片 0→9/24 解码。"
root_cause: ""
solution: "写任何形态学滤波前，先显式声明亮度约定（前景=低值还是高值），再按\"目标特征的前景极性\"选择聚合算子并做双向对照实验；把对照实验作为回归锁（本仓已加 test_photo_scale_ink_stripes_decode_after_bridging + 极性注释）。"
evidence: ctp/probe/runs/l3_consensus/results.json（dilation 全灭 vs opening 9/24）；data/audit 中 6f2841947 提交；rectify.py _suppress_ink_stripes 修复注释；R9 审查 subagent_dc595aab3d7b 材料含此对照
tags: [ctp-reader, morphology-polarity, image-filter, fail-closed]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T18:39:54.195048+08:00"
updated_at: "2026-11-28T18:39:54.195048+08:00"
---

形态学/排序滤波的"膨胀/腐蚀"方向取决于亮度编码约定：本仓黑=低值白=高值，"桥接黑区内的白缝"需要 min（暗扩张）→ max（边界还原）= 亮区开运算；单 max 是亮区膨胀，效果恰好相反（白缝变宽、黑区被吃）。判据不是滤波器名称而是"窗口聚合算子对前景极值的语义"。修复后必须用排序滤波极性双向对照（本例 dilation 0/24 vs opening 9/24）验证方向正确，再谈参数调优。同类风险：任何"消除 X 特征"的滤波，先在小图上人工核对该特征确实被消除、且背景特征未被放大。