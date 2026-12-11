---
title: 写 LFL 侧对照前必须核「挂载一次」这类约束到底约束的是谁
scenario: 写「外部论文 vs 自家系统」对照章节时，引用了 src/llm_loop/browser/page_binding.py 第 51 行的一句话，把它写成「浏览器页只允许从空状态挂载一次，重复挂载或替换直接抛 RuntimeError」，并据此得出「LFL 钉住通道、不轮换」的结论。独立审稿指出：一次性挂载的是 mutation actuator 而不是页面，且控制器支持显式换页——方向和对象都错了。
root_cause: ""
solution: 写 LFL 侧对照、引用任何一条「只允许一次/不允许替换/必须显式」类约束前，先问两句：这条约束约束的是谁（对象是谁）、谁不能改它；然后把源码里同一 docstring 的相邻边界条目一起读掉（本班真正的证据在同文件第 8 到 12 行的边界四条里，不在被引用的那一行）。核完再决定这句话能不能支撑结论——本班核完后的结论是「LFL 不做随机轮换但也不禁止换页，换页必须显式并重新 attestation」，与原结论方向不同。
evidence: "R1-B 回执 subagent_09225ec4dc17：「B25 FAIL: 一次性挂载的是 mutation host 而非浏览器页，且控制器支持显式换页，正文把钉住通道说反了」；父代理核 src/llm_loop/browser/page_binding.py 第 8 到 12 行（边界：不自动选择页面、换页必须显式发起、target_id 不在清单则确定性失败、换页后两 host 既有绑定丢弃并重新 attestation）与第 50 到 54 行（attach_mutation_host docstring：仅允许从 None 挂载一次，重复挂载/替换 ⇒ RuntimeError，防静默换芯）；修订后 R2b 回执 subagent_45238851f8c1：「R2-06 PASS: 第 8–12 行支持显式换页与换页后重建绑并重走 attestation，第 51 行支持仅从空状态挂载一次，原『页面只挂载一次』说法已消除」。"
tags: [LFL对照, 代码指针, 审稿纠错, 推广发布, 事实核验]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-08T13:50:01.761082+08:00"
updated_at: "2026-12-08T13:50:01.761082+08:00"
---

当前性验证：先 `sed -n '8,12p;50,54p' src/llm_loop/browser/page_binding.py` 确认边界四条与 attach_mutation_host docstring 仍在原行号、且「仅允许从 None 挂载一次」约束的对象仍是 mutation actuator；若文件已改，按当前内容重写对照句，不要沿用本卡行号。