---
title: 图内标题与图注 alt、正文必须同批改：只改 alt 漏改图内标题，会被审稿判 P1
scenario: LFL 推广班次的配图与正文/图注是三处独立文本：绘图脚本里的图内标题与脚注、主稿里的图片 alt（markdown 图注文案）、以及正文里的表述。R1 审稿子代理抓到「第四节标题与图 734 alt 把 Terra 28%→15% 与 Llama 93%→67% 合称两个几乎没降」后，父会话改了正文标题、第四节标题和图 734 的 alt，却漏改了绘图脚本里的图内标题（仍写「标签贴上去，两个模型几乎没被挡住」）。该缺陷只在图内，alt 与正文都正确，靠正文与 alt 核对发现不了，是父会话随后对 4 张 PNG 逐张 read_image 目视复核时才发现。
root_cause: ""
solution: 画图、改 alt、改正文这三处若因同一原因需要一起改，必须当成一个原子改动单元同步落盘，不能分批做。落盘后逐张 read_image 复核时，把「图内标题」「图内每个数字」「图内脚注」逐项与主稿对应段落对照，而不只是看有没有溢出/重叠/截断——排版复核不等于内容复核。审稿清单里的「图注 alt 与图内容一一对应」必须扩展为「图内文字与图注 alt 一一对应」。
evidence: 第 127 期：绘图脚本 docs/promotion/figures/_d127_figs.py 的 fig734 图内标题原为「标签贴上去，两个模型几乎没被挡住」，处置后改为「标签贴上去，最难对付的那个几乎没被挡住」并重新生成（回执 docs/promotion/receipts/d127research/_fix_fig734title_d127.py）；发现途径是父会话对 fig734_defense.png 的 read_image 目视复核。R1 审稿结论见本班审稿包 subagent_7a6b2656dea3。
tags: [推广, 配图, 审稿, 图注]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-30T21:07:03.943066+08:00"
updated_at: "2026-11-30T21:07:03.943066+08:00"
---