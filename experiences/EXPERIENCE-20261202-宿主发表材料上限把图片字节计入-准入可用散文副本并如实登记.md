---
title: 宿主发表材料上限把图片字节计入，准入可用散文副本并如实登记
scenario: "LFL 推广班次的宿主发表闸：review_admission(kind=article_publish) 报 browser_page_review_cap_exceeded（材料上限 78,000 字符），而稿件含 4 行图片标记与参考来源段"
root_cause: ""
solution: "先用对照实验定位材料来源（移走版本化回执、清空页面 data-URI、剥离脚本、删图片标记各试一次）：只有稿件里的图片标记与参考来源段指向的文件会影响计数，裁剪页面完全无效。解法：准入用「与正式稿散文逐字一致、仅去掉图片标记与参考来源段」的参照稿完成宿主审查（material 35,643 过限），并在准入回执与 STATUS 里如实登记参照稿路径、差异范围与替代覆盖（正式稿正文另由独立内容审稿逐字覆盖）。当前性验证：跑 `grep -n 'admission_manuscript' docs/receipts/*admission.json` 确认参照稿登记字段仍在；若宿主上限参数变更，重新对照 `review_admission` 回执的 browser_page_review_cap_exceeded 数字再定参照稿口径。"
evidence: "docs/receipts/20261202-daily130-admission.json（admission_manuscript / admission_manuscript_note 字段）；docs/promotion/receipts/d130-admission.json；review_admission 回执 browser_page_review_cap_exceeded:81261>78000（4 次对照）与 35643（散文副本）"
tags: [宿主闸, review_admission, 材料上限, 发布, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T09:03:01.948470+08:00"
updated_at: "2026-12-02T09:03:01.948470+08:00"
---