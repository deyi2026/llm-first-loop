---
title: "知乎公网逐字比对要把平台自动链接化加的 http:// 协议前缀归一化并显式留痕"
scenario: 知乎文章发布后做公网实见验收：把落版手稿逐行在公网正文里找，2 行未命中，怀疑内容缺失。
root_cause: 知乎富文本编辑器自动识别裸域名并补全协议头，渲染文本与落版手稿逐字不等。
solution: "知乎会把正文里的裸域名自动链接化并显示为 http://域名（可点击），属平台呈现差异而非内容缺失。逐字比对前把两侧文本统一去掉空白并去掉 http:// 前缀（https:// 不受影响），并在验收回执里显式记录该差异字段（观察到的原串、是否归一化、是否缺字），不要静默归一化。当前性验证：先跑 python3 docs/promotion/_zh118_diag2.py 看公网段落与落版稿的字符级 diff 是否只显示 http:// 的插入；若 diff 出现实词增删则不是自动链接化问题，应按内容缺失处理。"
evidence: "本班实测：公网段落为「许可：http://arXiv.org perpetual non-exclusive license（论文 HTML 页第 109 行标注）；论文页 https://arxiv.org/abs/2611.34875」，落版手稿为「许可：arXiv.org perpetual non-exclusive license…」，字符级 diff 只显示插入 'http://'（相似度 0.9665）；归一化后 txt_miss 从 2 变 0，all_pass=true，差异写入回执 autolink_delta 字段。"
tags: [知乎, 公网验收, 自动链接化, 逐字比对]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T11:47:06.576268+08:00"
updated_at: "2026-11-27T11:47:06.576268+08:00"
---