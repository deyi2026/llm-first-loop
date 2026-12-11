---
title: review_admission 分类 mismatch 排障：判定以工具层回执为准，静态复现只作假设；代际更替后唯一判据是重试
scenario: 2026-11-28 R9 full_test 准入：review_admission start 对 bash scripts/ci_gate.sh 全部变体返回 review_kind_command_mismatch；但同版代码 classify_host_shell 静态复现判 full_test、_target 静态探针可过分类关——运行中服务行为与可核代码相悖，且失败发生在 gen461、web 重启到 gen463 后从未重试。
root_cause: ""
solution: "分层归因：① 判定事实以工具层真实回执为准（服务自述、静态复现都只是假设，不得互推翻）；② 用 event_stream 锚定失败发生的运行代际，对照当前部署代际判断是否已被后续版本覆盖；③ 对\"可能已被重启/发版修复\"的故障，修复与否的唯一判定是当前代际重试一次，而非推理。"
evidence: "event_stream 2026-11-28T17:52:52/17:52:56 失败锚定 gen461；web service_control status 17:55:18 重启 gen463 head=1bea6c371 pid=46621 restart_required=false；mirror(≈7040c5617) classify_host_shell 静态复现=full_test、_target 静态探针过分类关（同版代码与运行行为相悖）；gen463 代码未核。"
tags: [r9, admission, 诚实归因, 分层证据, fail-closed]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T20:25:24.954744+08:00"
updated_at: "2026-11-28T20:25:24.954744+08:00"
---

判定顺序：工具层真实回执（失败 reason_code + 时间戳）> 运行代际锚定（event_stream 找失败发生的部署代）> 静态代码复现（只作假设，不推翻回执）。重启类修复不能停留在推测：失败若发生在旧代、重启后未重试过，唯一判定方式是重试一次（低成本、一次调用）。本例：17:52:52/56 失败锚定 gen461（7040c5617），17:55:18 web 重启至 gen463（1bea6c37，.releases 下 review_host_admission.py:937 在、未核内容），重试与否直接决定"已修复/未修复"结论，不应因"重启≠修复手段"而放弃探路。