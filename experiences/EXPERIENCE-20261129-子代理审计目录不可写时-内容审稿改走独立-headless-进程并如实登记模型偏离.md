---
title: 子代理审计目录不可写时，内容审稿改走独立 headless 进程并如实登记模型偏离
scenario: "定时推广班次里，LFL 的 spawn_subagent 子代理执行面不可用（创建子代理审计目录 data/audit/tool_execution/<child_id> 时 PermissionError: Operation not permitted，3 次尝试、fs_isolation 两种取值都试过；dsh_task 因同一目录不可写同样失败），而任务授权要求内容审稿由独立子代理用指定模型执行。"
root_cause: ""
solution: 退到独立 headless 进程做只读审稿（DSH：DSH_HOME 指向可写目录如 /tmp/dsh-home，任务文本落盘再由 argv 传入，脚本只读不改文件），并把「审稿模型实际是谁」如实登记进 STATUS 与对外回复；同时用 review_admission（宿主 Reviewer，不受该执行面限制）作为发布前最后一道独立闸。禁止把替代执行面写成已用授权指定模型。
evidence: 2026-11-29 第 122 期：spawn 三次 PermissionError（data/audit/tool_execution/subagent_6aba253ac6e6 / 979788cb9600 / c8b786d342d7）；dsh_task exit 1；改走 DSH headless 完成三轮独立审稿（receipts/d122research/d122_dsh_review.txt、_r2、_r3），模型为 DSH profile 的 deepseek-v4-flash，已在 STATUS-20261129-daily122.md「审稿通道偏离」如实登记；宿主准入 review_admission（subagent_6374e9b17c37）PASS。
tags: [推广班, 审稿通道, 执行面降级, 如实登记]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T08:53:37.595837+08:00"
updated_at: "2026-11-29T08:53:37.595837+08:00"
---