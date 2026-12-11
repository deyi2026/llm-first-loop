---
title: 冗余结构假设要用副本位差异实测锚定，不能从版式推断
scenario: "CTP L3 照片按\"2×3 板×4 份拼版\"假设建立槽位共识，随解码率上升（opening11 后 9/24）出现同槽多值\"冲突\"——共识裁决把全部 9 票拒收，读出率被共识门压为零增益。"
root_cause: ""
solution: "先跑副本位比对探针裁决假设（b8_l3_copybit 模式），再决定是否启用共识架构；manifest 到位前，冲突窗口按\"不同 tag\"与\"错读\"两种解释并列报告，不单边定罪。"
evidence: ctp/probe/b8_l3_copybit.py + runs/l3_copybit/results.json（同槽 6 对距离 10-16 vs 跨槽 29 对 min11/mean14.8，分布重叠）；ctp/probe/runs/l3_consensus/results.json（9 个解码值全异）
tags: [ctp-reader, assumption-testing, consensus-architecture, measurement-first]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T18:40:19.152234+08:00"
updated_at: "2026-11-28T18:40:19.152234+08:00"
---

冗余副本假设（"同一版式重复印刷 N 份，同槽位必同值"）是版式推断，不是码字事实。锚定方法：取通过定位的窗口对，在矫正图上采样 36 数据位（含擦除），同槽对在 4 个相对旋转下取 known 交集上的最小汉明距离，与跨槽对分布对照——同 tag 印刷副本距离应落在损伤噪声量级（≲6），不同 tag 距离落在码族随机对典型值（36h11 d_min=11、随机对均值 ~15+）。两个分布不可区分 ⇒ 副本假设不成立，共识裁决对该输入类无票可投，读出率提升必须另寻物理来源（本例=滤波极性）。注意：这同时改写历史归因——"同槽两值"未必是错读，可能是两枚不同 tag 都读对；真值确认仍需 manifest。