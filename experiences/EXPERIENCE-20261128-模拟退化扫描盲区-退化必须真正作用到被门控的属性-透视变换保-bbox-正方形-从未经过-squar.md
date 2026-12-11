---
title: 模拟退化扫描盲区：退化必须真正作用到被门控的属性（透视变换保 bbox 正方形，从未经过 squareness 门）
scenario: 对带多重门控的识别器做容差标定时，模拟退化的实现方式可能恰好绕过某道门：CTP 靶标 v0 reader 的离轴透视容差被 L2.5 扫描高估了一个数量级以上，直到真实照片测试才暴露。
root_cause: ""
solution: "施加模拟退化前，先从源码列出 reader 的门控序列与每道门检测的属性，逐一核对退化实现是否真正改变该属性；被门控属性未被退化的条件，其结论只能标注为\"对 X 类形变成立\"，不得泛化为该退化维度的容差。若某维度的真实失真模式与模拟实现不一致，以真实样本实测为准并回改容差表。"
evidence: "ctp/probe/runs/l3/probe-results.json（24/24 not square）；ctp/src/ctp_reader/image.py:24（SQUARE_TOLERANCE_PX=2）与 116-121（门先于采样）；ctp/probe/robustness_sweep.py:44-52（t_perspective 保 bbox 正方形）；ctp/probe/runs/l3/crop-geometry.json（逐码 bbox/宽高差/窗口）；拒读回执 exit=0 双轨各 24 rejected。"
tags: [模拟退化, 容差标定, fail-closed, 透视, squareness, CTP探针, 方法论]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T16:23:33.366836+08:00"
updated_at: "2026-11-28T16:23:33.366836+08:00"
---

症状：L2.5 模拟退化扫描给出"离轴透视 ≤6% 全过"，随后 L3 真实照片 24/24 拒读（全部 no_tag_found: dark region is not square）。根因：扫描的 t_perspective（robustness_sweep.py:44-52）是左缘上下内压 keystone，暗区 bbox 保持正方形——reader 的第一道几何门 SQUARE_TOLERANCE_PX=2（image.py:24,116，abs(width_px-height_px)>2 即拒、先于边框采样）从未被触发；实测的是 keystone 下的采样鲁棒性，不是真实倾斜（整码压缩/拉伸→宽高比变化）的容差。真实照片行梯度 +11%→−5%，原生宽高差 2-38px，24 码仅 3 码 ≤2px，且这 3 码窗口 <MIN_WINDOW=900 进不了 reader，放大越线又同比放大宽高差——双约束无解。修正动作：probe-report §L2.5 更正 + robustness-summary.md 更正标注 + 拍照建议 v3（正对性是比旋转更硬的约束，翻拍架/扫描仪级正对；不靠放大凑窗口）。