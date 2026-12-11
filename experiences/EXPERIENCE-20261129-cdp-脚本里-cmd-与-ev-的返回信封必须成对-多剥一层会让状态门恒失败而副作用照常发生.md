---
title: CDP 脚本里 cmd() 与 ev() 的返回信封必须成对——多剥一层会让状态门恒失败而副作用照常发生
scenario: "CDP 发布脚本里 cmd() 返回 mm[\"result\"]（已剥掉外层信封），ev() 又按 r[\"result\"][\"result\"][\"value\"] 取值，读值恒为 None：状态门恒失败（IMAGE_GATE_STOP {}、PUBLISH_GATE_STOP），而表达式副作用（粘贴、设标题）却照常生效，极易误判成「平台不认」。"
root_cause: ""
solution: "信封层级必须成对：cmd() 若返回 mm[\"result\"]，ev() 就只能取 r[\"result\"][\"value\"]（异常判定看 r 顶层是否有 exceptionDetails）；若 cmd() 返回整条消息，ev() 才取 r[\"result\"][\"result\"][\"value\"]。调试这类脚本时先单独打印原始 CDP 响应，别用「读不到值」推断「动作没生效」。当前性验证：跑 `python3 docs/promotion/receipts/d124zhihu/_zh124_pub.py state`，应打印含 title/textLen/imgs 的真实字段（不是 None）；若又是 None，说明信封又错配了。"
evidence: "实跑：粘贴与标题设置两次 ev() 打印 None，但事后 DOM 实读（title=上下文一压缩…、textLen=10430、h2=8）证明副作用已发生；images 阶段因 state() 为 {} 报 IMAGE_GATE_STOP {}。修正 cmd/ev 配对后同一脚本正常读值并完成 4 图贴入与 verify PASS（VERIFY gate=PASS）。"
tags: [CDP, 脚本调试, 信封层级, 知乎]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T21:56:10.866702+08:00"
updated_at: "2026-11-29T21:56:10.866702+08:00"
---