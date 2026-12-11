---
title: 宿主文章发表准入的 target_name 必须等于页面发布按钮的实际标签（知乎=发布 / 头条=确认发布）
scenario: "用 review_admission(action=start, kind=article_publish) 为知乎专栏发布取资格时，用了头条先例的 target_name=「确认发布」，被宿主拒绝：publication_button_not_observed。"
root_cause: ""
solution: target_name 必须逐字等于页面上发布按钮的可访问名（_contains_publication_target 要求 name ∈ 该按钮的 label 候选集合，_PUBLISH_LABEL_RE 接受「发布/发布文章/确认发布/立即发布/发表」等）。知乎专栏写稿页的按钮文本是「发布」，头条预览抽屉是「确认发布」；先 browser_perceive 把浏览器绑到编辑器页再发起准入。
evidence: "src/llm_loop/tools/review_host_admission.py:4254-4263（_target 分支）、:359-386（_publish_label_candidates）、:419-433（is_publication_button）、:195-199（_PUBLISH_LABEL_RE）；实跑：target_name=确认发布 → publication_button_not_observed；改为 target_name=发布 → accepted（child subagent_44d3f3a035b3，qualification=PASS）。"
tags: [review_admission, article_publish, 知乎, 发布闸, RULE-AI-28]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T21:55:54.168480+08:00"
updated_at: "2026-11-29T21:55:54.168480+08:00"
---