---
title: 知乎话题候选必须按文本精确匹配取值，且受控搜索框的残留值要用 native setter 清空
scenario: 在知乎写稿页设置「文章话题」：按候选列表取词会挂错（列表里 AIAgent 同排还有 AIAgent架构 / AIAgent实战 / 微信AIAgent，取末位即误挂「微信AIAgent」；AI安全 同排有 AI安全治理 / AI安全和隐私 / AI安全伦理）；另外搜索框是受控组件，上一轮遗留的旧值不会被 Ctrl+A+Backspace 清掉，导致查询串变成「LFAIAgent」而搜不到候选。
root_cause: ""
solution: "① 候选按**文本精确匹配**取值（相等才取，不取首也不取末）；② 输入前用 native setter（HTMLInputElement.prototype.value 的 set）+ input 事件清空受控输入框，再 Input.insertText 输入关键词；③ 话题库没有的自造词（如 LFL）按先例剔除，不回退为正文 #话题# 文本；④ 删除误挂 chip 用 chip 容器内的兄弟 BUTTON（× 按钮）。当前性验证：跑 `python3 docs/promotion/receipts/d124zhihu/_zh124_topics_fix.py state`，CHIPS 应恰为 [\"AIAgent\",\"AI安全\"]。"
evidence: "实跑：首轮 CANDS 显示 AIAgent 候选含 AIAgent/AIAgent架构/AIAgent实战/微信AIAgent，取末位 → 误挂「微信AIAgent」「AI安全伦理」（已删除）；改精确匹配后正确挂上 AIAgent、AI安全。残留值实测：FOCUS 打印 FOCUSED:LFL / FOCUSED:LFAIAgenAI安全，native setter 清空后 CLEARED:\"\" 且候选正常返回。LFL 实开搜索无话题库候选（候选里只有正文里含 LFL 的标题 span），故剔除。"
tags: [知乎, 话题, 精确匹配, 受控输入框]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T21:56:11.180546+08:00"
updated_at: "2026-11-29T21:56:11.180546+08:00"
---