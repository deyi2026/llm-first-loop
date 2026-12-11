---
method_id: derive-upstream-authority-url-from-git-remote-not-web-keyword-search-ee5bb18975cc
name: derive-upstream-authority-url-from-git-remote-not-web-keyword-search
description: 当未知量关于一个已知上游仓库的特定权威面（issue 列表、release、官方文档）时，先检查本地是否已持有该仓库的规范地址——.git/config 的 remote origin URL 或包元数据 repository 字段；对它做一次确定性变换（去 .git 后缀、拼 /issues）直接抓取，并校验返回物可对回仓库标识。不要把仓库专名与主题词混合后扔给通用搜索引擎：候选空间从『一个已确定的 URL』扩散成『整个 web』，且引擎质量不可控（本集 bing 把 ForceHarness 查询整体返回成搜狗输入法页面）。与 classify-unknowns 类卡片的边界：目标事实并未已持有，只是地址可机械导出。
aliases: 查github项目有没有现成issue, remote地址拼issue页直接抓, 拿仓库关键词搜引擎全是垃圾结果, 上游仓库问题去哪里核实, git config里的url直接用
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a2acb35f-6ace-4b72-9e35-0e70390fe093:134:23a60d7ff3b870b4cccd
evidence_refs: learning:learn:8b5a6927c0a0
created_at: 2026-11-29T23:11:46.737531+08:00
updated_at: 2026-11-29T23:11:46.737531+08:00
---
## Trigger
需要回答关于某个已在本地的上游仓库的外部事实（上游是否已有同类 issue、官方语义如何定义、上游版本状态），且该仓库的规范地址已出现在早前已读 artifact（.git/config remote URL、pyproject repository 字段）中。

## Discriminator
进入 web 查询之前，.git/config（早于该查询被读取）已显式给出 `url = https://github.com/showlab/ForceHarness.git`；目标权威面（上游 issue 列表）与该 URL 只差一次机械变换（去 .git + /issues），不存在需要搜索引擎消解的地址不确定性。

## Short path
- 建立仓库身份：文件名/内容检索命中 pyproject 等元数据（未知量：这是哪个项目）
- 读 .git/config 取 canonical remote URL（未知量：上游在哪）
- 对目标未知量做机械地址变换并直接抓取：{remote 去 .git}/issues（未知量：上游是否已有同类 issue）
- 校验抓取物可对回仓库标识（title/正文含 repo 名）；若提取是导航垃圾，换 extractor 或改抓具体子页，不回退为关键词 web 扫荡
- 仓库内部未知量（如 sign probe 实现位置）仍用仓库内定向词根内容检索（Gate A1 / force_sign 等）

## Stop conditions
- 上游权威面已取得并完成主题对照（如 open issue 清单均与本问题无关，可断言提新 issue 不撞车）
- 仓库内实现位置已由内容检索定位到具体文件
- 直接抓取不可达（反爬/登录墙/网络失败）时才切换到搜索或 API 渠道

## Verification
- 抓取结果的 title/正文含目标仓库标识（本集 title 为 'Issues · showlab/ForceHarness'）
- 写入结论的上游事实（issue 数、编号、主题）均引用该权威面而非通用搜索摘要
- 对上游做『不存在/无同类』断言前，确认提取未因导航垃圾或截断而漏列条目

## Counterexamples
- 本地无 remote/包元数据，或本地是 fork、仓库已改名迁移，remote URL 不能代表 canonical 上游 → 需先另行确认上游地址，此时搜索是正当工具
- 未知量是开放式调研（『该领域有哪些方案/谁在讨论』）而非单仓库作用域事实 → 泛 web 搜索本来就是正确路径
- 目标资源不在 {remote} 域名下直接可达（如需 API 端点、文档站在另一域）且变换规则未知 → 先确认寻址方案再抓
