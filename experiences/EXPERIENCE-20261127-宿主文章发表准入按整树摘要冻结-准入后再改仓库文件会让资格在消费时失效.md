---
title: 宿主文章发表准入按整树摘要冻结：准入后再改仓库文件会让资格在消费时失效
scenario: 用宿主 review_admission（文章发表类）为知乎/头条发布做发布前独立审查，审查 PASS 后执行发布动作时被宿主闸以 parent_mismatch 拒绝执行。
root_cause: 准入资格的覆盖范围是整树内容摘要，审查完成到消费资格之间树发生变化 → 资格失效；宿主闸把「无可用资格」与「别家会话有资格」分别报为资格缺失与 parent_mismatch。
solution: 宿主文章发表准入按整树内容摘要冻结，资格在消费时会校验当前树；顺序必须是：先收口全部仓库改动（脚本、回执、产物全部写完）→ 再 action=start 发起准入 → action=status 核验 completed+PASS → 立刻执行发表动作（该动作本身不得再写仓库文件）。若在准入后改了任何文件，须重新发起一次准入。当前性验证：发布前先跑 git status --porcelain 与 sha256sum 关键产物，确认自准入以来工作树无改动；复现：故意在准入后改动任一文件再执行发表动作，宿主闸应报「不存在覆盖当前产物、目标及父会话的有效独立审查资格」。
evidence: 本班实测：首轮准入 subagent_d5d217e55663 PASS（candidate_sha256=6a4448f2…）后我又写了 3 个发布辅助脚本与回执，宿主闸随后以「不存在覆盖当前产物、目标及父会话的有效独立审查资格 / parent_mismatch」拒绝执行发布命令；改为先收口全部改动、重新准入 subagent_ae065f38876c（PASS，candidate_sha256=8c97a869…）后立即发布成功，公网验收 ALL_PASS。
tags: [review_admission, 宿主准入, 知乎发布, 规则二十八, tree-scope]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T11:47:05.063734+08:00"
updated_at: "2026-11-27T11:47:05.063734+08:00"
---