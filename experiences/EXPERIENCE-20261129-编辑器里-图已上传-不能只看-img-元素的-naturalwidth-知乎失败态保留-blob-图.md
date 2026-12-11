---
title: 编辑器里「图已上传」不能只看 img 元素的 naturalWidth——知乎失败态保留 blob 图片并显示「上传失败」
scenario: "向知乎专栏编辑器粘贴正文并按占位符贴 4 张本地 PNG。首轮贴完，编辑器侧 4 个 <img> 的 naturalWidth/naturalHeight 全部正确（1000×630 等），占位符残留 0，机械闸 PASS——但其中 1 张（图724）在页面上其实渲染成「上传失败」，src 仍是本地 blob: URL，未上传到知乎 CDN。"
root_cause: ""
solution: 判定「图已上传」不能只看 <img> 的 naturalWidth：失败态会保留 blob 图片并显示「上传失败」文案。验收要同时看：(1) 页面可见文本是否出现「上传失败」；(2) 图片 src 是否已变为 pic-private.zhihu.com 等平台 CDN 域。修法：定位含「上传失败」的数据块 → 点击选中 → Home/Shift+End/Backspace 删除该块 → 重新以 ClipboardEvent 贴入同一 PNG → 复核 src 域与可见文本。宿主文章发表准入能从页面 visible_text 抓到这类失败，是它的价值所在。
evidence: "实跑记录：首轮贴图后编辑器 state imgs=4、imgDims=[1000x782,1000x681,1000x630,1000x660]、fig_ph_left=0（机械闸 PASS），但宿主准入 subagent_c85efbbdbea9 从页面 visible_text 读到图724 块「上传失败」判 REVISE；DOM 实查该块 img src=blob:https://zhuanlan.zhihu.com/…（其余 3 张已是 pic-private.zhihu.com）；重贴后全页「上传失败」计数 0、4 张 src 全为 pic-private 域。"
tags: [知乎, 配图, 上传失败, blob, 发布验收]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T21:56:03.189064+08:00"
updated_at: "2026-11-29T21:56:03.189064+08:00"
---