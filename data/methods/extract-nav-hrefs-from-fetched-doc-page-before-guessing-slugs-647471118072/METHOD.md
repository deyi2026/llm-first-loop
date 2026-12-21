---
method_id: extract-nav-hrefs-from-fetched-doc-page-before-guessing-slugs-647471118072
name: extract-nav-hrefs-from-fetched-doc-page-before-guessing-slugs
description: reader/trafilatura 类抽取会把超链接剥掉。当已成功抓取的文档页正文点名了同站目标章节（如『Anthropic API 兼容』『OpenAI API 兼容』）但通篇无 URL 时，缺失的只是链接边：对同一 URL 取 raw HTML 提取全部 href，即可逐字拿到兄弟页真实路径；href 列表还常顺带暴露更优获取面——每页的 .md 原文、llms.txt 或 agent search 索引（.md 全文含代码块，比二次抽取更干净）。不要从章节标题拼 slug（本集拼 anthropic-api/openai-api 双 404），不要退化做通用 web 搜索（本集 bing 只返回词典噪音），也不要重抓同一 URL 期待新内容。
aliases: 文档站猜URL 404怎么办, 从网页源码扒导航链接, markdown原文直取文档页, 站点机器索引发现子页面, 抓到的页面没有超链接
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9ec504c-7bb2-4f59-a5db-856b4dd8cd18:1:cc975be8f727915935f9
evidence_refs: learning:learn:e962fb70c6f6
created_at: 2026-12-19T16:23:55.939737+08:00
updated_at: 2026-12-19T16:23:55.939737+08:00
---
## Trigger
已用抽取类工具成功抓到某文档页，其正文/导航逐字提到同站的目标章节或子页面标题，但抽取文本不含任何 URL；需要这些页面的准确地址与内容。

## Discriminator
目标章节标题在第一次抓取结果中已逐字出现——该页面本身就是这些子页的链接目录；缺的只是 href，而 href 确定性地存在于该页面 raw HTML 的属性里（或站点声明的机器索引中）。当时任何被猜测的 slug 都从未在观测证据里出现过。

## Short path
- 未知量=兄弟页准确地址；先确认抽取文本已含目标章节标题但无 URL，判定缺的是链接边而非内容
- 对已抓取的同一 URL curl raw HTML 并列出全部 href（一次机械提取，不做参数枚举）
- 在 href 列表中逐字匹配目标页（如 text-*-api 类命名）；若列表出现 <page>.md 或 llms.txt 声明，优先抓 .md 版取完整原文
- 读原文取得 base_url、环境变量、model 字段与 thinking/effort 等配置；与父页导航标题核对一致后停止

## Stop conditions
- 目标页 URL 已逐字来自父页 href 列表，且其内容已给出用户所需配置事实（接入方式、base URL、参数）
- raw HTML 中不存在指向目标的 href（纯客户端渲染）→ 立即改走站点声明的索引（llms.txt/sitemap/站内 search API），不再重试拼 URL

## Verification
- 所用子页 URL 字符串必须逐字出现在父页 raw HTML 的 href 输出中，属 provenance 对齐，而非人工拼装
- 子页标题/首部与父页导航标签一一对应（如『Anthropic SDK』↔『通过 Anthropic SDK 调用 MiniMax 模型』）

## Counterexamples
- 抽取文本已直接给出目标页完整 URL：直接抓取即可，无需再取 raw HTML
- 页面为纯客户端渲染，raw HTML 提取不到任何导航 href：本方法失效，应改用 sitemap/llms.txt/站内 search 或搜索引擎
- 目标页与已抓页面无同站导航关系（另一域名的权威源）：适用『点名生产者直取规范页』场景，不是链接恢复场景
