---
title: search_files 的 pattern 是文件名过滤器，正文检索必须走 content
scenario: 想确认代码里是否存在某字符串（如「待升级」「进程锁」「deployment_generation_changed」），用 search_files(pattern=关键词) 得到零匹配，差点把「参数用错」误判成「代码里确实没有」。
root_cause: ""
solution: "search_files 的 pattern 是 glob 文件名过滤器（配合 content 才是「先限定文件再搜内容」）。搜正文必须写 pattern=\"*.py\"（或 *.ts/*.tsx）+ content=\"关键词\"。零匹配时先怀疑参数语义，再下「不存在」的结论；同一目标用两种参数各试一次即可自证。另注：全仓大范围 grep/search_files 会触发 60s 超时，优先 root 收窄到 src/llm_loop 子树。"
evidence: "实测（2026-11-28）：pattern=\"deployment_generation_changed\" → 0 命中；pattern=\"*.py\" + content=\"deployment_generation_changed\" → 命中 src/llm_loop/runtime/cli_processes.py 与 cli_admission.py。"
tags: [tooling, search_files, false-negative]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T16:22:08.705119+08:00"
updated_at: "2026-11-28T16:22:08.705119+08:00"
---