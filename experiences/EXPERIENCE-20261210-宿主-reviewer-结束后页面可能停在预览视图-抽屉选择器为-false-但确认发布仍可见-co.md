---
title: 宿主 reviewer 结束后页面可能停在预览视图（抽屉选择器为 false 但确认发布仍可见），confirm 前先只读诊断页面状态与内容未变，而不是盲目重跑 preview
scenario: LFL 推广班走宿主发表闸（review_admission kind=article_publish）后要点击页面的「确认发布」。154 期的经验是 reviewer 运行结束后预览抽屉被关闭、第一次 confirm 返回 NO_CONFIRM，处置是重跑 preview 再复核内容。155 期遇到的是另一种形态：reviewer 结束后页面停在预览视图，drawer 选择器判 false，但「返回编辑」与「确认发布」两个按钮都可见且未禁用，编辑器（.ProseMirror）仍在 DOM 里、内容与提交前一致。
root_cause: 宿主 reviewer 与父代理用的是两条不同的浏览器通道，reviewer 结束后页面可能停在预览视图（编辑器仍在 DOM 里、确认发布按钮可见），也可能回到编辑视图（抽屉关闭、按钮不可见），两种形态需要先诊断再决定动作。
solution: confirm 前先做只读诊断，不要凭「抽屉关闭」就假设按钮不可用，也不要盲目重跑 preview（预览页上再点「预览并发布」可能把视图切回去）。诊断三项：①页面里 .ProseMirror 是否还在、editor_chars / editor_imgs / captions 顺序 / 标题 / aiChecked 是否与 verify 闸一致；②可见按钮集合里有没有「确认发布」及其 disabled 状态；③按钮坐标是否与 preview 阶段记录的一致。本班三项都通过后直接 confirm 成功（CONFIRM CLICKED，页面跳到作品管理页）。可复用判据：confirm 的前置条件是「内容逐项未变 + 目标按钮可见可点」，而不是「抽屉必须开着」。
evidence: "本班回执：docs/promotion/receipts/d155research/_diag_confirm_d155.py 与 _diag_state_d155.py 的只读诊断输出（drawer:false、visible_btns=[返回编辑,确认发布]、editor_chars=11714、editor_imgs=10、caps=图868..图872、aiChecked=true）、docs/promotion/receipts/d155research/pub_confirm_d155.json（CONFIRM CLICKED、post_url 跳到作品管理页）。对照 154 期的 EXPERIENCE-20261210-宿主 reviewer 运行后会关闭预览抽屉，confirm 前须重跑 preview 并复核内容未变（本班未出现 NO_CONFIRM，路径不同）。"
tags: [宿主发表闸, 确认发布, 页面状态诊断, CDP, 发布链路]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-10T14:05:46.735017+08:00"
updated_at: "2026-12-10T14:05:46.735017+08:00"
---