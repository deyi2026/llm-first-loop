---
title: review_admission 多 page 歧义用 browser host 换绑解决，不要清理浏览器标签
scenario: "头条图文发布链路中调用 review_admission(kind=article_publish) 时，CDP 端点暴露多个 page（实测 22 个），工具报 MultiPageAmbiguityError：省略 target_id 时必须只有一个 page。浏览器里除发布页外还开着用户的活跃工作标签（chatgpt 会话、LLM-First Loop Web V2、GitHub、知乎文章、chrome://extensions），关闭它们会破坏用户环境。review_admission 的 schema 里没有 target_id 参数，无法直接指定页面。"
root_cause: ""
solution: "用 browser_perceive(action=snapshot, target_id=<发布页 page_id>) 把 browser host 原子换绑到本班发布页，再调用 review_admission 即可受理。先用 browser_perceive(action=pages) 只读盘点全部 page（确认哪些是用户标签、不能关），并用 CDP /json 交叉核对 page_id。**不要为了凑「唯一 page」去关闭标签**：用户的活跃标签不是本班产物，关闭即破坏环境。换绑后实测 material_chars 33171、accepted=true、qualification=PASS。"
evidence: "docs/promotion/receipts/d145research/_cdp_pages.json（22 个 page 盘点）；browser_perceive(action=snapshot, target_id=7F18B33E12F20281AA648264E240D3AC) 回执 {\"action\":\"rebind\",\"status\":\"ok\"}；review_admission 首次回执 MultiPageAmbiguityError(observed=22)、换绑后回执 accepted=true/child_id=subagent_610cbdc1033e/material_chars=33171/qualification=PASS；STATUS-20261207-daily145.md「第 6 步」与「局限与未核验项」两处如实登记。"
tags: [review_admission, MultiPageAmbiguityError, browser_perceive, CDP, 头条发布, 宿主发表闸]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-07T08:55:48.839013+08:00"
updated_at: "2026-12-07T08:55:48.839013+08:00"
---

判据三条：①报错文本里 observed=N 说明工具直接扫 CDP endpoint，不是 host 绑定；②browser_perceive 的 target_id 换绑是「独立动作：本调用只执行换绑」，两 host 原子换到该页；③换绑后无需重新 prepare/title/ai/verify，编辑器状态不变（PRECONFIRM 仍 UNCHANGED）。适用范围：review_admission 家族（article_publish / git_push / full_test）中任何报 MultiPageAmbiguityError 的场景；不适用于需要真正清理标签的场景（那时应先确认标签归属）。