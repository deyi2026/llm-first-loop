---
title: 轴对齐网格定位器的旋转容差是隐性硬约束——正方形包围盒会骗过 squareness 检查
scenario: "CTP 靶标 v0 reader（轴对齐包围盒定位+网格采样）在 L2.5 模拟退化扫描中暴露几何容差远窄于光度容差；此前真实照片 14/24 拒读，长期误因归为\"暗带干扰\"，实际几何错位（旋转/离轴）是主机制之一"
root_cause: 轴对齐定位器对旋转不鲁棒是结构性限制；旋转正方形的包围盒恰好仍是正方形，绕过了 squareness 检查，最终由边框环暗校验兜底拒读
solution: "量化容差并改写操作规程：对齐类约束（旋转<3°、离轴压缩<6%）列为唯一硬约束并给出可视对齐手法（网格线对齐码边、正上方俯拍）；光度类约束降级为\"无需担心\"。扫描伪影条件显式标注不进容差表。不改 reader（v0 fail-closed 是设计），离轴鲁棒列为 v1 独立演进项。"
evidence: "runs/robustness/robustness-summary.md（12 条件×6 crop 全量结果+伪影标注）；probe-results.json 各条件 attempts 明细（rot10: no_tag_found@border vs cut 两机制）；ctp_reader/image.py:97-156 locate_tag/_verify_border 源码；rot 二分 1/2/3 过、5/10/30 拒"
tags: [ctp, reader-v0, fail-closed, 容差量化, 扫描方法论, 几何对齐]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T16:02:36.949676+08:00"
updated_at: "2026-11-28T16:02:36.949676+08:00"
---

现象：L2 光栅化探针全过，但加入模拟拍摄退化后旋转 5° 即 6/6 全拒。机制核验（ctp_reader/image.py locate_tag）：定位器取暗像素轴对齐包围盒定格宽与原点，再按轴对齐网格采样边框环。旋转 θ 的正方形包围盒仍为正方形（边长×(cosθ+sinθ)），squareness 检查必然放行，但格宽高估同倍数、原点落在码外 → 边框环（本应全暗）采到白底，拒读 no_tag_found "border cell (1,1) is not dark"。错误信息 "non-axis-aligned or not a tag" 表明是有意 fail-closed 设计。
判据边界（400dpi crop 实测，全 6 crop 一致）：旋转 ≤3° 过 / ≥5° 拒；透视上下边压缩 ≤6% 过 / ≥12% 拒；模糊 σ4px、曝光×0.4、JPEG q25 全过（光度学维度鲁棒，几何维度脆弱）。
方法论：报告"某条件下不工作"前必须 (1) 看底层错误码而非汇总码（ALL_WINDOWS_FAILED 下藏 no_tag_found@border vs cut 两种机制）；(2) 读定位器源码确认采样几何；(3) 扫描条件设计要核对前置约束（MIN_WINDOW=900 使 tight 裁剪条件根本没进 reader——管线伪影不是容差证据，须显式标注）；(4) 二分法找边界而不是只测单点。
适用边界：结论只适用该 v0 轴对齐定位器；模拟边界数值无墨迹扩散/纸张纹理，真实拍摄可能更紧。