---
title: 知乎编辑器块尾带零宽字符：图片占位符锚点必须用包含匹配而不是正则等值
scenario: 向知乎专栏编辑器粘贴含 __FIG_n__ 占位段的正文，再按占位符定位插入真实图片；state 统计显示占位符数为 0，贴图阶段找不到锚点。
root_cause: 知乎 Draft.js 渲染的块在 innerText 末尾附加零宽字符（如 U+200B），正则 $ 锚点无法匹配。
solution: 知乎编辑器块文本尾部带零宽字符，/^__FIG_\d+$/ 这类正则等值匹配必然失配。锚点定位改用包含匹配：块 innerText/textContent 的 indexOf('__FIG_')>=0（逐图再按具体序号过滤），贴图前的清空用 Home/Shift+End/Backspace 即可，残留的零宽字符不影响正文可见文本。当前性验证：先跑 python3 docs/promotion/_zh118_pub.py state 看 figTexts 与 fig_ph_left 两个字段是否同时有值——若 figTexts 有 4 条而 fig_ph_left 为 0，就是正则失配而非占位符丢失；复现：把匹配改回正则等值后 state 的 fig_ph_left 应立刻变 0。
evidence: "本班实测：粘贴后 state 输出 figTexts=[\"__FIG_0__\",\"__FIG_1__\",\"__FIG_2__\",\"__FIG_3__\"]（按 indexOf 过滤得到 4 条），但按 /^__FIG_\d+$/ 过滤得 fig_ph_left=0；改为包含匹配后 fig_ph_left=4，4 张图依次贴入成功（1000×603/665/640/711），贴完占位符残留 0。"
tags: [知乎, CDP, 占位符, 零宽字符, 发布]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T11:47:05.720250+08:00"
updated_at: "2026-11-27T11:47:05.720250+08:00"
---