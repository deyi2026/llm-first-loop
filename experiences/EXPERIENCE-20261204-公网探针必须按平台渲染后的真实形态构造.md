---
title: 公网探针必须按平台渲染后的真实形态构造
scenario: LFL 推广班次的公网实见验收环节：探针由台账数值与主稿 12 字片段构成，要求逐条在公网正文中命中。平台渲染形态与本地 md 不一致时（行内代码标记、千分位写法），探针会假阴性；把两种形态同时塞进探针集合又会产生假阳性。
root_cause: ""
solution: 先取证读公网正文的真实渲染形态，再修探针：片段窗口在去反引号后的文本上抽；千分位形态只放在命中判定里（原值或千分位形态命中其一即算命中），绝不加进探针集合；判据本身不放宽，仍要求文章内容在公网出现。
evidence: "verified：取证回执 docs/promotion/receipts/d136research/public_probe_d136.json（公网 backtick_count=0；\"1,168\" 命中而 \"1168\" 不命中；\"可核指针有五处。docs/ai_rules.md…\" 逐字可见）；验收回执 docs/receipts/20261204-daily136-public-verified.json（all_pass=true, n_probes=324, missing=[]）；口径修正脚本 docs/promotion/receipts/d136research/_patch_pv3_d136.py 与 _patch_pv4_d136.py"
tags: [promotion, public-verify, probe, toutiao, rendering]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T08:39:16.920417+08:00"
updated_at: "2026-12-04T08:39:16.920417+08:00"
---

背景：第 136 期 LFL 推广班次的公网实见验收（头条单篇页 https://www.toutiao.com/item/7715238587134788111/），探针来源为台账数值 + 从主稿逐行抽的 12 字片段。

现象一（假阴性）：首轮验收 missing 6 条，其中 4 条是含反引号的片段（如「可核指针有五处。`doc」「ry.py`第73行）。取证读取公网正文后确认：公网 backtick_count = 0——平台把行内代码标记渲染掉了，其余文字逐字保留（「可核指针有五处。docs/ai_rules.md规则三十…」）。这是探针构造缺陷，不是文章缺陷。

现象二（假阴性）：missing 含 1168、3619。台账按去千分位形态入库（1168、3619），公网正文按论文原文形态呈现（1,168、3,619），探针与正文形态不一致。

现象三（假阳性，修正第一版时引入）：把千分位形态直接加进探针集合，于是 2026 → 2,026、2326 → 2,326、4920 → 4,920 也成了必须命中的探针，而公网正文写的是不带千分位的原值 → 反而多出 5 条 missing。说明千分位形态只能出现在**命中判定**里，不能出现在探针集合里。

正确做法：①片段窗口在去掉反引号后的文本上抽取；②数值探针保留台账形态，命中判定时同时检查「原值」与「千分位形态」；③判定标准不放宽——仍然要求文章内容在公网出现。

本班结果：修正后 n_probes=324、missing=[]、missing_tags=[]、missing_captions=[]、title_ok=true、AI 声明存在、4 张正文图加载尺寸与本地 PNG 完全一致，ALL_PASS=True。

验证：取证回执 docs/promotion/receipts/d136research/public_probe_d136.json（backtick_count=0、has_1_168=true、has_1168_nocomma=false）；验收回执 docs/receipts/20261204-daily136-public-verified.json（all_pass=true, n_probes=324, missing=[]）。