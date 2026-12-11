---
title: 头条公网匿名回读：URL 须用 article/<ID>，item/<ID> 被 web_fetch 预检路由拒绝
scenario: 核验某期头条文章是否已真正公开发布（要求匿名读回公网正文，而不是编辑器内状态）
root_cause: ""
solution: "web_fetch 头条单篇 URL 必须写成 https://www.toutiao.com/article/<ID>/。写成 https://www.toutiao.com/item/<ID>/ 会命中 web_fetch 的专用抓取预检路由，直接返回 failure 回执「已识别为专用抓取路径，本次未执行通用 web_fetch 网络请求」——既不抓正文也不提示 URL 形式有误，排查成本高。article/<ID> 形式命中内置 toutiao_info_v2 快路径（受保护 curl，m.toutiao.com/i<ID>/info/v2/），一次调用即返回标题、期号、边界声明、图注、标签与参考来源段，可直接核对正文可见性与标题一致性。"
evidence: "2026-12-02 13:47 实测：URL=https://www.toutiao.com/item/7714501705383035426/ → web_fetch failure「已识别为专用抓取路径，本次未执行通用 web_fetch 网络请求」；改 URL=https://www.toutiao.com/article/7714501705383035426/ → success，extract=toutiao_info_v2，返回第 130 期标题「同事改过的段落被整份覆盖：180 次实验 123 次受控故障」与全文正文（evidence://v1/c7d2da1da148d665037658295dad844ade99c66152c05f9854b976ee36199eed）。2026-12-02 14:03 同样用 article/<ID> 形式回读第 131 期 https://www.toutiao.com/article/7714578680403509800/ → success，标题「自动改代码的账单：961.24 美元里写代码是少数派」，含期号、AI 声明、4 条图注与 #AIAgent#/#AI编程#/#LFL# 标签（evidence://v1/17fb2e84c749a4b7e0221ae4dc1e24761eb675e1790be66d9d17f41b9d29b8fc）。"
tags: [web_fetch, 今日头条, 公网验收, URL形式]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T14:03:45.099824+08:00"
updated_at: "2026-12-02T14:03:45.099824+08:00"
---