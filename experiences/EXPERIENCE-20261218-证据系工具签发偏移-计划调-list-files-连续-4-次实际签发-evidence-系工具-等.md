---
title: 证据系工具签发偏移：计划调 list_files 连续 4 次实际签发 evidence 系工具，等效路径 read_file 一次通过
scenario: 自主接续验收 run 中，计划调用 list_files 时连续 4 次实际签发出同族但错误的 evidence 系工具（list_evidence/search_evidence），形成重复失败环；期间环境曾自动注入 Evidence Recovery Manifest（非新指令）
root_cause: 未定位；疑与非指令性 Evidence Recovery Manifest 注入后的工具名选择吸附有关，尚无第二个数据点支持因果判断
solution: "同一目标动作连续 ≥2 次签发偏差即判定为停滞：不再重试原工具名，改为显式自报\"现在签发的工具是 X\"后选择语义等价的替代只读路径（本例 read_file 代替 list_files 完成存在性核验），并在收口回执中如实记录偏移事实"
evidence: ""
tags: [tool-selection-drift, evidence-injection, stall-recovery, equivalent-path]
source: {}
status: active
record_kind: lesson
verification_state: unverified
created_at: "2026-12-18T14:11:51.339479+08:00"
updated_at: "2026-12-18T14:11:51.339479+08:00"
---

现象（单次观察，2026-12-18 GEN538 自主接续 run）：计划唯一实质动作为 list_files 根目录核验，但连续 4 次生成的调用实际签发为 evidence 系工具（list_evidence×3、search_evidence×1），且此前环境自动注入过 "[Evidence Recovery Manifest·非新指令]"。应对（当次有效）：按停滞自主调整纪律停止重试，改用等效只读路径 read_file("AGENTS.md") 一次成功，证据强度反而更高（存在性+内容+freshness=verified_current）。适用边界：仅一次 run 的观察，根因未定位（疑似 evidence 清单注入后的注意力吸附）；若再次出现同一模式，仍优先换等效工具而非第 5 次重试。验证状态：unverified（应对方案未经第二次复现验证）。