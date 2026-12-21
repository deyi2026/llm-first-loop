---
title: 含受保护动词（git merge/push 等）的文档正文不要用 here-doc 写入；用 printf 占位 + snapshot + edit_file
scenario: 需要把含「git merge --ff-only」「未授权 push」等字样的合并回执 JSON 写进 docs/governance/receipts/。
root_cause: 命令闸把解释器可读的 here-doc/引号载荷当作待执行脚本做静态判定，正文里的受保护动词（如 git merge、push）触发准入阻断；纯 `cat > 文件 <<'EOF'` 也一样被拦。
solution: "不要用 here-doc 传正文。改用：printf 'LFL_PLACEHOLDER\n' > 目标文件 → read_file(snapshot=true) 取 snapshot_ref → edit_file(old_string='LFL_PLACEHOLDER', new_string=<全文>, expected_snapshot_ref=<ref>)。写入后用只读命令校验（如 python3 -c \"import json;json.load(open(...))\"）。"
evidence: 本会话两次 here-doc 写入被 RULE-AI-28 Host 准入闸阻断（回执提示：解释器读取的 here-doc/引号载荷会被视为待执行脚本，正文含受保护动词即触发；并提示改用数据接收者姿势或 write_file/edit_file）。改用 printf 占位 + read_file(snapshot=true) + edit_file 后写入成功，python json.load 校验通过并提交到 main。
tags: [command-gate, here-doc, edit_file, receipt, rule-ai-28]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T16:36:50.946668+08:00"
updated_at: "2026-12-19T16:36:50.946668+08:00"
supersedes: [EXPERIENCE-20261217-向运行闸写含受保护字样的长文档时-用纯写入命令并改写措辞]
---