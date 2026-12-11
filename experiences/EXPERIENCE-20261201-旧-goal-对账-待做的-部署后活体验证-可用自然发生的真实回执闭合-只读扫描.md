---
title: 旧 Goal 对账：待做的「部署后活体验证」可用自然发生的真实回执闭合（只读扫描）
scenario: lane 合入 main 后回执里留有「部署后活体验证（待做）」；部署由其他会话完成；数日后原会话被要求做旧 Goal 终态对账，限定只读、不部署不重启、不重复审查。
root_cause: ""
solution: 确认线上版本包含合并提交后，不新造候选：只读扫描合并之后的审查子代理会话，按任务文本是否含新契约区分宿主新旧代码，结构核对最终回答，并与宿主写出的签发账本按 child_id 对绑。没在线上发生过的分支如实标为只有单元测试证据。
evidence: "evidence://v1/4ac49ae13ffc22f2e52756b5e3dad6db349096ffdf0b9d4a5b84926a02496c7d（60 个合并审查子代理扫描）；evidence://v1/c1a088b763312ccac4f2969cf72e50bf6b556d260f488fbfe44fdac9047302cc 与 evidence://v1/e7e70da5a795d6947e01846dac4b42a6b235555cefe138b37a74b249c7113aae（REVISE 带 findings 的结构核对）；evidence://v1/a3618cae1433c281f1498d58c621be6a626d1c83e543b3b69f34a44ebb49c5a9（PASS 子代理）；evidence://v1/1497e16e3433cc076a3bcccb1fac1ef56904ff54ad01fd4d4621bc21546c5fa5（PR 终态、发布目录、签发账本对绑、lane 终态）；evidence://v1/eaad8d898a0f535bd960862fefa0c728ee2bd1df2f0aece8c390087f62fdecd8（线上版本）"
tags: [goal对账, 活体验证, 只读核对, merge_review, 旧Goal收口]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-01T11:53:09.415115+08:00"
updated_at: "2026-12-01T11:53:09.415115+08:00"
---

适用：演进或护栏类 lane 已合入，回执里留有「宿主重启后活体验证（待做）」；部署由别的会话完成；原会话事后被要求终态对账，且限定只读、不部署不重启、不重复审查。

做法（2026-12-01 对 GOAL-20261126-282a0162 实测有效）：
1. 先确认线上确实包含该提交：service_control(status) 取 live git_head；git merge-base --is-ancestor <合并提交> <live head>；到发布目录 .releases/<live head>/ 里 grep 关键文本，确认没被后续提交改掉。
2. 不新造候选，复用自然发生的真实回执：只读扫描 data/sessions/<workspace>/subagent_*.json（按 mtime 限定到合并之后），用任务文本特征定位目标类子代理；用「任务文本是否含新契约」区分宿主新旧代码；对最终回答做结构核对（身份字段、计数、条目字段）。
3. 与宿主写的账本对绑（例如 verify_receipts.jsonl 的 host-review:<child_id>:<回答 sha256>:request:<ESC>:approver:web:session:…），证明运行中的宿主确实接受并签发，而不只是子代理答得好。
4. 进 scan 结果会混入「冻结 diff 恰好含同一句任务文本」的 RULE-AI-28 审查员（任务头是「Gate=git_push … candidate_SHA256=…」），按任务头区分。
5. here-doc 直接交给解释器会被灾难性硬阻断；按提示先 cat > 落盘脚本，再 python3 -I 执行。

边界：自然样本只能覆盖线上真发生过的分支。没发生的分支（这次是「PASS 却带非空 findings 被拒」）要如实写成只有单元测试证据。合并产物里的回执不会自动更新，关闭 Goal 后要提醒用户仓库内该段已过时。

根因（为什么会滞留）：活体验证的责任留在原会话，但部署由别的会话做，原会话没有可唤醒的挂点，验证项没人回来做。下次把「部署后活体验证」在收尾时明确交给负责部署的会话，或挂一个唤醒。