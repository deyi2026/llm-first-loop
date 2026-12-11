---
title: 宿主发表闸必须把绑定页换绑到本班 publish 页，否则报 publication_button_not_observed
scenario: LFL 推广班次用 review_admission(kind=article_publish) 走发表闸：目标页的「确认发布」按钮真实存在、可见、checkVisibility 为真，但申请仍被拒，reason=publication_button_not_observed。
root_cause: ""
solution: "review_admission(kind=article_publish) 取的是 host-bound page 的语义快照，绑定页不由本班脚本决定。先用 browser_perceive(action=pages) 读 binding_page_id；若不是本班 publish 页，用 browser_perceive(action=snapshot, target_id=<publish 页 page_id>) 换绑（该调用只执行换绑），再申请即可。本班 2026-12-02 午班 d131 实测：绑定页原为作品管理页 3174D311682B…，换绑到 publish 页 CA8C5D5A23E… 后按钮被观测到并进入审查。"
evidence: docs/promotion/STATUS-20261202-daily131.md 第 7 步；browser_perceive action=pages 回执显示 binding_page_id=3174D311682B4E48A5DD3F43705DB408（作品管理页），换绑后 review_admission 受理 material_chars=37689
tags: [promotion, review_admission, browser_binding, toutiao]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-02T14:04:28.676253+08:00"
updated_at: "2026-12-02T14:04:28.676253+08:00"
---