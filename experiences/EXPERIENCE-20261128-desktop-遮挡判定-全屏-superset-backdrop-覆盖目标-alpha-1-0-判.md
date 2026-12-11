---
title: desktop 遮挡判定：全屏 superset backdrop（覆盖目标、alpha=1.0）判 undetermined 放行+residual，不判 occluded
scenario: "desktop_perceive/operate 的 point/click 遮挡判定：macOS 全屏/最大化窗口存在覆盖目标区域的 superset backdrop 层，alpha=1.0，几何上\"遮挡\"但并非实体窗口遮挡。"
root_cause: ""
solution: "遮挡判定把\"覆盖目标且 alpha=1.0 的全屏 superset backdrop\"归为 undetermined（放行 + residual 标注），不判 occluded；occluded 仅用于确证存在遮挡实体（如浮层窗口）的情形。判定派生收敛在单一派生点，配穷举派生表测试。当前性验证：grep -n \"undetermined\" src/llm_loop/desktop/occlusion.py 命中 superset backdrop 分支；复现：pytest tests/unit/test_desktop_point_occlusion_v01.py -q 全绿。"
evidence: desktop 族 18 文件 408 passed（含穷举派生表 324 格、R3.2 lying backend 修正、构造期拒绝）；M7.2 真机核对产物=全屏 superset backdrop→undetermined 规则；M7 live 探针（artifacts/evo20261128/live_probe_occlusion.py）真机正/负向判定证据 + apply 被 user_present 实时拒。
tags: [desktop, occlusion, m7, undetermined, 真机核对]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T20:25:42.639184+08:00"
updated_at: "2026-11-28T20:25:42.639184+08:00"
---

落地：src/llm_loop/desktop/occlusion.py（新，125 行）+ POINT_OCCLUDED 遮挡门（point/click 专属、末位新闸；occluded→拒、undetermined→放行+residual 标注、不入 world 指纹）。若把该类 backdrop 误判 occluded，正常全屏窗口上的 point/click 会被系统性误拒；误判 present 则遮挡门形同虚设。undetermined 放行+residual 是两侧错误代价平衡后的选择。当前性验证：grep -n "undetermined" src/llm_loop/desktop/occlusion.py 应命中 superset backdrop 分支（工作树 125 行版本）；复现：跑 pytest tests/unit/test_desktop_point_occlusion_v01.py -q 应全绿（穷举派生表含该规则行）。