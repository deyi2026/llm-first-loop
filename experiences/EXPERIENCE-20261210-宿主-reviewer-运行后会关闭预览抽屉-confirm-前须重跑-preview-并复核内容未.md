---
title: 宿主 reviewer 运行后会关闭预览抽屉，confirm 前须重跑 preview 并复核内容未变
scenario: "LFL 推广班头条发布链：preview 打开抽屉并定位到「确认发布」按钮（862,763）→ browser host 换绑 → 宿主发表闸 review_admission → PRECONFIRM 复核 UNCHANGED → confirm。本班第一次 confirm 返回 NO_CONFIRM。"
root_cause: 宿主闸的 reviewer 在冻结材料上运行期间或之后，页面的预览抽屉会被关闭（可能是 reviewer 侧的导航/按键副作用）。抽屉一关，「确认发布」按钮就不在 DOM 的可见按钮里，按文本+offsetParent 的选择器命中不到。
solution: "confirm 返回 NO_CONFIRM 时不要改用坐标点击等旁路，先做只读诊断：列出门面上所有含「发布/预览/确认」的按钮及其 disabled/offsetParent/visibility/坐标，以及 drawer 是否存在。本班诊断显示 drawer:false、只剩「预览/定时发布/预览并发布」——抽屉被关闭了。正确处置是重跑 preview 重新打开抽屉，并**先复核内容逐项未变**（chars/imgs/captions/aiChecked/标题与准入前一致、按钮复位到同一坐标），确认无误后才 confirm。当前性验证：先 grep -n 'NO_CONFIRM' docs/promotion/receipts/d154research/_publish_d154.py 确认该失败分支仍在，再 python3 docs/promotion/receipts/d154research/_diag_confirm_d154.py 应能列出全部候选按钮与 drawer 状态。"
evidence: "本班第一次 confirm 回执 NO_CONFIRM；诊断回执 docs/promotion/receipts/d154research/_diag_confirm_d154.py 的输出 drawer:false、候选按钮只有「预览/定时发布/预览并发布」；重跑 preview 后 pub_preview_d154.json 的 confirm_btn 复位到 (862,763)、state 的 chars=15585/imgs=10/captions=5/aiChecked=true 逐项未变；第二次 confirm 回执 CLICKED 且页面跳转 profile_v4/graphic/articles"
tags: [推广班, 头条发布, CDP, 预览抽屉, review_admission]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-10T09:14:26.226546+08:00"
updated_at: "2026-12-10T09:14:26.226546+08:00"
---