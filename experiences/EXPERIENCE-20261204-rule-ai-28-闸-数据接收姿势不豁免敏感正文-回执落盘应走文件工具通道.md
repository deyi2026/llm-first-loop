---
title: RULE-AI-28 闸：数据接收姿势不豁免敏感正文——回执落盘应走文件工具通道
scenario: 部署后真实入口实测 RULE-AI-28 闸（EVO-20261125-66cb3b21 验收）时，需要把含危险命令原文的验收回执落盘为文档：cat > 文件 <<'EOF' 数据接收姿势被拒（正文含受保护动词字样即拦），与闸拒绝提示语「请改用数据接收者姿势（cat > 文件 <<'EOF' … EOF）」的建议不一致。
root_cause: 闸的安全语义是「凡可见骨架含受保护动词字样即进准入」，不区分数据/代码意图；提示语文案停留在旧版数据姿势豁免假设，未随闸收紧更新。
solution: 写含危险命令原文的文档时直接用文件工具通道：execute_command printf 写占位文件（无敏感字样，放行）→ read_file(snapshot=true) 取 snapshot_ref → edit_file 原子替换为完整内容（文件工具不经命令准入闸，且是闸提示语明确推荐的替代路径）。不要用 base64/断字等编码把戏绕闸。
evidence: "本会话 execute_command 回执序列：用例A blocked（RULE-AI-28 no_pending_qualification）、用例B success exit0、rm -rf 链 blocked、rm -rf 单独 success（No such file or directory 确认）、差分实验 blocked、edit_file 成功（docs/verification/verify-G4-livetest-EVO-20261125-66cb3b21-20261204.md sha256=202781b1be26cfbe0d860ef82e8090f23a96cb286dcff7e000719e6b1a3d14ec）。闸代码：src/llm_loop/tools/review_host_admission.py classify_host_shell(:938)/_strip_heredoc_units(:575)。"
tags: [RULE-AI-28, heredoc, 安全闸, 提示语不一致, 验收回执落盘, edit_file]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T01:18:21.351762+08:00"
updated_at: "2026-12-04T01:18:21.351762+08:00"
---

实测序列（2026-12-04，部署487 后真实入口）：(1) heredoc opener 行引导后含受保护 push 动词的命令 → RULE-AI-28 拦截（修复 EVO-20261125-66cb3b21 生效）。(2) 纯写文档（重定向+注释+echo 尾巴，正文无敏感字样）→ 正常放行。(3) 同一命令链含 rm -rf 前缀 → 拦（rm -rf 属受保护动词）。(4) rm -rf 单独执行 → 放行。(5) 纯数据接收姿势 cat > 文件 <<heredoc、正文仅一行受保护动词字样 → 拦（与闸提示语建议矛盾）。(6) 按闸提示改用文件工具通道（先 printf 占位 + read_file snapshot=true + edit_file 原子替换）→ 成功写入含敏感原文的验收回执。结论：验收回执需含危险命令原文时，直接走文件工具通道，不要试命令行 heredoc。