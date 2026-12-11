---
title: 引用仓库文件行号时指针要落到实现处而不是注释处——注释块会指向别处
scenario: 正文要写「某处逻辑是 fail-closed」，于是按 grep 到的注释块行号下指针；但那段注释本身又指向真正的实现函数，注释行与判定行不在同一处。
root_cause: grep 命中的是注释块；注释块的内容（字段语义）与要断言的行为（实现判定）不是同一处，审稿人按「读者能否复核到实际判定」判为指针不精确。
solution: 指针同时给两段：注释块行号（说明契约）与实现处行号（说明实际判定），例如「review_host_admission.py 第 104 到 108 行与第 5840 到 5857 行」；写完再实开实现处确认那句话真的在那里。
evidence: 第 125 期 R2 审稿抓到 P2b：正文引 review_host_admission.py 第 104 到 108 行（approved_head 字段注释），真正的派生 fail-closed 判定在第 5840 到 5857 行（_derive_full_test_from_push，5856 到 5857 写明「无覆盖记录、push 记录缺 approved_head、树漂移、git 不可用一律返回 None（调用方保持原拒绝，fail-closed）」）；已补双段指针，R3 复核一致。
tags: [推广, 行号指针, 仓库引用, 审稿]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-30T08:51:04.796815+08:00"
updated_at: "2026-11-30T08:51:04.796815+08:00"
---