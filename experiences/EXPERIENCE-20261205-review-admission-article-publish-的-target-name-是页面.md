---
title: review_admission(article_publish) 的 target_name 是页面上发表按钮的名字（头条为「确认发布」），不是稿件名
scenario: "推广班发布前要过 RULE-AI-28 宿主发表闸：先 browser_perceive 换绑到本班 publish 页，再调 review_admission(action=start, kind=article_publish)。d139 首次调用把 target_name 填成稿件名 \"20261205-lfl-daily-139 头条发布\"，回执 accepted=false、reason=publication_target_name_required。"
root_cause: 参数语义误读：target_name 不是「本次发表的目标标识」，而是宿主在绑定页上要定位并观察的那个按钮的名字。宿主校验的是「页面上有没有这个按钮」，找不到就报 publication_target_name_required。
solution: "target_name 传**页面上发表按钮的文字**：头条发布页在预览抽屉打开后是「确认发布」（上一班 d138 回执里 target_name 字段值就是它）。顺序固定：browser_perceive(action=snapshot, target_id=本班 publish 页) 先换绑 → review_admission(start, target_name=\"确认发布\") → status 轮询到 qualification=PASS → 自己写 receipts/dNNN-admission.json（含 frozen_md_sha，confirm 阶段会校验它等于当前 md 的 sha256）→ 再跑 publish 脚本的 confirm。当前性验证：读 docs/promotion/receipts/d138-admission.json 的 target_name 字段应为「确认发布」；或本班受理回执里 target 字段形如 \"article_publish:确认发布\"。"
evidence: "d139 实测：首次传 target_name=\"20261205-lfl-daily-139 头条发布\" 被拒 reason=publication_target_name_required；第二次传 \"20261205-lfl-daily-139\" 同样被拒；第三次传 \"确认发布\" 立即 accepted=true（candidate_sha256 8d3659a5…、material_chars 34821、child subagent_01c9004b38ad）。上一班回执 docs/promotion/receipts/d138-admission.json 的 target_name 字段值即为「确认发布」。"
tags: [review_admission, Rule28, 宿主发表闸, target_name, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T08:31:26.721246+08:00"
updated_at: "2026-12-05T08:31:26.721246+08:00"
---