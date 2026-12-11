---
title: lane_queue_submit 缺 repo_root 导致 S0 机检假失败——补权威仓根重跑即过
scenario: V13 lane-7c2cfa52 在 verify_ref 签发后排队合并：首次 lane_queue_submit 未带 repo_root，S0 机检 main_head_unknown/merge_tree_unavailable 假失败；补 repo_root 重跑即过。
root_cause: ""
solution: "lane_queue_submit 必须显式带 repo_root=<权威仓绝对路径>（可从回执 verify_layer.receipts_path 反推）；机检 fail 时先读 reason_code 与 stderr_tail 区分\"参数缺失假失败\"与\"真实冲突\"，假失败直接补参重新 enqueue，不人工清理旧队列项。"
evidence: "mq-c5257af5 fail 回执（stderr_tail=\"repo_root 未配置\"，rc=-1）与 mq-49716be4 pass 回执（同 lane/head/base/verify_ref，仅增 repo_root=~/Project/llm-first-loop-mirror，四查全 pass）同轮对比，2026-12-09 16:27。"
tags: [lane, merge-queue, S0-preflight, repo_root, 假失败]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-09T16:28:43.403889+08:00"
updated_at: "2026-12-09T16:28:43.403889+08:00"
---

lane_queue_submit 提交合并队列时若不显式带 repo_root，S0 preflight 的 base_main_current 与 merge_tree_clean 两查会因 "repo_root 未配置"（git rev-parse main rc=-1）双 fail，reason_codes=main_head_unknown,merge_tree_unavailable，队列项直接落 failed——这是参数缺失导致的假失败，不代表真实冲突。修复：从 fail 回执 verify_layer.receipts_path 反推权威仓绝对根（如 ~/Project/llm-first-loop-mirror），重发 lane_queue_submit 显式带 repo_root + head_sha + base_main_sha + verify_ref 即四查全 pass → ready_for_confirm；failed 旧队列项无需人工清理，重新 enqueue 产生新 queue_id 即可。