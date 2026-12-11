---
title: 知乎话题搜索必须走真实按键输入，候选按文本精确匹配取最深可见元素
scenario: 在知乎写稿页设置「文章话题」：程序给搜索框赋值后候选列表不跟随（仍显示全量 A 开头列表），且候选 DOM 不是 Menu-item 类，按类名找不到。
root_cause: 知乎搜索组件只响应真实键盘事件；候选列表渲染在非 Menu-item 的容器里，且 DOM 文本被压缩成连续串，肉眼需看 body 文本尾部才能读到候选。
solution: "知乎话题搜索只认真实按键事件：用 CDP Input.insertText 写入关键词（程序赋值 + input 事件不触发搜索），并先清空输入框；候选元素按「文本精确等于关键词（大小写不敏感）+ 可见」筛选，取最深的那个元素点击；点击前用 scrollIntoView。若搜索无候选（自造词不在话题库），按审稿意见剔除该话题，不得回退成正文里的 #话题# 文本。当前性验证：先跑 python3 docs/promotion/_zh118_topic2.py probe <关键词>，看输出 body 尾部是否出现候选串；再跑同脚本 pick <关键词> 后用 read 阶段读回「文章话题」区段确认 chip 已出现；复现：若候选为空但 body 尾部仍是旧的全量列表，说明输入没被搜索组件接收（改用真实按键）。"
evidence: "本班实测：AIAgent —— 程序赋值后候选仍是全量列表（ABAP/ABNF/…），改用 Input.insertText 后 body 尾部出现「AIAgent AIAgent架构 AIAgent实战 微信AIAgent」，点击后「文章话题」区读回 AIAgent；AI编程 —— 候选显示为「ai编程」，已添加；LFL —— 搜索后无任何候选（自造词不在话题库），按审稿 P2-2 剔除且未回退为 #话题# 文本。"
tags: [知乎, 话题, CDP, Input.insertText]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T11:47:06.285291+08:00"
updated_at: "2026-11-27T11:47:06.285291+08:00"
---