---
title: 宿主审查期间头条预览抽屉会自行关闭，点确认发布前要复核并重开抽屉
scenario: 第 131 期：宿主发表审查耗时约 6 分钟，期间头条编辑器的预览抽屉自行关闭；点「确认发布」时脚本返回 NO_CONFIRM_BTN，但点前复核 PRECONFIRM 显示编辑器状态与已核验快照逐项一致（chars/imgs/captions/h1/empty_h1/AI/标题/图注顺序全同）。
root_cause: ""
solution: 抽屉关闭不等于正文变化：先跑点前复核确认编辑器状态 UNCHANGED，未变更则重开预览抽屉（点「预览并发布」再定位「确认发布」）再点，不要重新注入正文——重新注入会改变已审稿内容并使宿主资格失效。当前性验证：跑 `python3 docs/promotion/_d131_publish.py preview` 后再跑 `python3 docs/promotion/_d131_publish.py confirm`，回执应出现 PRECONFIRM … UNCHANGED 与 CONFIRM CLICKED，并跳转到 /profile_v4/graphic/articles。
evidence: "docs/promotion/STATUS-20261202-daily131.md 第 7 步；发布会话回执 docs/promotion/receipts/d131-toutiao-local.json 的 phase=submitted、after_url=https://mp.toutiao.com/profile_v4/graphic/articles"
tags: [promotion, toutiao, publish_chain, preview_drawer]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-02T14:04:41.911055+08:00"
updated_at: "2026-12-02T14:04:41.911055+08:00"
---