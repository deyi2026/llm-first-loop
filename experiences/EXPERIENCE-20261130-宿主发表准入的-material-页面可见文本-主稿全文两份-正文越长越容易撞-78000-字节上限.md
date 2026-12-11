---
title: 宿主发表准入的 material = 页面可见文本 + 主稿全文两份：正文越长越容易撞 78000 字节上限，长稿必须先做长度预算
scenario: "头条文章走 review_admission(kind=article_publish) 时，宿主把「页面可见文本 + 主稿全文 + 文件指纹」合成一份 material，超过 _BROWSER_PAGE_MAX_BYTES=78000 就直接拒绝（browser_page_review_cap_exceeded:N>78000），不是降级放行。主稿越长越容易撞：第 127 期主稿非空白字符从 12397 压到 11295（约 -1100 字符），material 从 82109 降到 78502，仍差 502 字节；再把 artifact_paths 从 4 张图减到 1 张才落到上限内。另外首轮拒绝还会是 publication_button_not_observed——宿主要求页面上能观察到「确认发布」控件，而那个控件只存在于点开「预览并发布」后的预览抽屉里，于是必须开抽屉，material 又多出编辑器正文那份的可见副本。"
root_cause: ""
solution: 发准入前先估算 material 规模：material ≈ (页面可见文本 + 主稿全文) × UTF-8 字节数，再加固定开销与每个 artifact 的指纹（path+bytes+sha256 约 170 字节）。正文写稿阶段就把目标定在「主稿非空白字符 ≤ 约 11300」，超了先压缩再进注入流程。压缩优先级：删可推导的重复表述与过渡句 > 合并参考来源里的指针行（保留每个「第 N 到 M 行」括号形式，否则行号会变成数值 token）> 压缩图注 alt > 减少 artifact_paths（每减一张省约 170 字节）。开抽屉露「确认发布」按钮是必需动作，不要试图靠隐藏抽屉正文来降 material。当前性验证：grep -n '_BROWSER_PAGE_MAX_BYTES' src/llm_loop/tools/review_host_admission.py 可见上限常量；复现：连续调用 review_admission(action=start) 直到回执不再出现 browser_page_review_cap_exceeded。
evidence: "第 127 期宿主准入四次拒绝回执：browser_page_review_cap_exceeded:82109>78000（trim 前）、:79300>78000（trim4 后）、:79028>78000（trim8 后）、:78502>78000（trim10 后）。material 算法见 src/llm_loop/tools/review_host_admission.py 的 _browser_binding 与 _BROWSER_PAGE_MAX_BYTES=78000（第 2851 行）。既有同类卡 experience:EXPERIENCE-20261018-review-admission-对真实头条发布页结构性超限-browser-page-max-by 在本班被证实对长稿同样适用。"
tags: [推广, review_admission, 发布, 准入, 长度预算]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-30T21:07:21.643529+08:00"
updated_at: "2026-11-30T21:07:21.643529+08:00"
---