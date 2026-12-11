---
title: 宿主发表闸的参照稿必须随正文每次修订重新生成，否则一致性闸按旧稿比对必然失败
scenario: 向宿主申请 article_publish 准入时，参照稿 manuscript_path 是从正式稿裁剪出来的散文副本；正文在审稿轮次中被改过，参照稿没重新生成，于是宿主比对参照稿与页面正文时判不一致。
root_cause: 参照稿与正式稿是两份独立文件，改稿只改了正式稿；宿主一致性闸是「参照稿→页面」正向匹配，参照稿过期时匹配率掉到阈值以下，报错看起来像内容不一致而不是参照稿过期。
solution: |
  凡随正文变动的派生物（宿主参照稿、粘贴 HTML、数值台账、图注 alt、准入回执）都要有一条「正文一改就重新生成」的机械步骤：改稿后按顺序重跑 生成参照稿 → md2html 构建 → 台账机检 → 宿主准入，而不是靠记忆。
  当前性验证：grep -c '分成两种记录来存' docs/promotion/receipts/d133-admission-manuscript.md 应为 0（改稿后旧句已不在参照稿里）；shasum -a 256 docs/promotion/20261203-lfl-daily-133.md 与参照稿来源 md 的 sha256 应一致。
evidence: 第 133 期宿主准入第一次失败回执 reason=manuscript_page_text_mismatch（consistent=false，match_ratio 0.8036 < threshold 0.9，unmatched_sample 里出现的是改稿前的旧句「分成两种记录来存」「第 98 到 106 行」）；重新生成 docs/promotion/receipts/d133-admission-manuscript.md 后再申请即受理（material_chars=32054，child subagent_beae9fc7f594 判 PASS）。
tags: [推广, 宿主发表闸, review_admission, 派生文件]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T09:16:19.914327+08:00"
updated_at: "2026-12-03T09:16:19.914327+08:00"
---