---
method_id: published-package-code-facts-download-artifact-not-scrape-tree-pages-d0701517f80c
name: published-package-code-facts-download-artifact-not-scrape-tree-pages
description: 需要对已发布到包索引的具名包回答代码级未知量（目录布局、模块清单、行数、内置组件）时，从包索引结构化 JSON 回执机械解析工件直链（PyPI JSON 的 urls 字段），一次下载到本地解包统计。托管平台的目录树页只是渲染视图——本集猜 /tree/main/src 得 404，改对路径后文本提取也只剩 GitHub 导航壳，两次零信息，而 wheel 实测一次性给出全部结构事实。工件内结论封顶于该版本并与 releases tag 对齐；平台活态事实（最近提交、star、issue/PR、CI 配置）不在工件内，另走托管页/公开镜像通道，官方 API 通道级 403 即换镜像不重试。
aliases: 看开源项目源码直接下安装包, 统计pip包有多少行代码, github网页抓出来全是菜单, github api 403 换镜像, 查某个python包里的模块清单, 文件列表抓不到怎么办
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:1768c18d-63df-43f7-ae28-eea22cafcdc1:0:6b9b9ad27dbbbd43d9ef
evidence_refs: learning:learn:bcb29089f5de
created_at: 2026-12-02T23:03:53.520014+08:00
updated_at: 2026-12-02T23:03:53.520014+08:00
---
## Trigger
需要对一个已发布到包索引（PyPI/npm/crates 等）的具名软件包回答内容级未知量：包目录布局、模块/组件清单、代码行数统计、依赖面、某配置文件是否存在。

## Discriminator
当时已可见：包索引的结构化 JSON 回执已在手（pypi.org/pypi/<name>/json，包名可机械构造且本集已抓取成功），其 schema 内含工件下载直链；而托管页是渲染视图，文本提取器对目录树页只会吐出站点导航壳、对猜出的路径必 404。『内容在工件里、活态在平台上』的通道分工由这两个已见事实即可判定，无需先试错。

## Short path
- 从包名构造或复用包索引 JSON，一次抓取确认包存在、最新版本、license、下载量
- 需要代码级事实时，从同一 JSON 的 urls 字段取 wheel/sdist 直链，一次下载并本地解包，版本以工件自身元数据为准
- 活态事实（最近提交、star/fork、issue/PR、CI 触发配置）另走托管页或公开镜像；失败回执为通道级（403 且 UA 轮换无效）即换镜像源，不重试同通道
- 汇总时把工件内事实与平台活态事实分开陈述，各自标注证据等级与抓取时刻

## Stop conditions
- 未知量已被工件内证据回答，立即停止对目录结构类来源的进一步抓取
- 索引 JSON 无 urls 字段或下载失败，才回退到目录树页/API 通道
- 仅剩 README 级问题且答案已在手时，不再下载工件

## Verification
- 工件元数据中的版本号与 releases 页最新 tag 一致后，工件内结论才可标注为当前版本事实
- 报告中每条事实标注来源通道：工件内（封顶于该版本）vs 平台活态（封顶于抓取时刻），不混用

## Counterexamples
- 目标事实不在工件内：CI workflow 触发配置、未发布的最新提交、贡献者/issue 数据——本集 test.yaml 与提交日期只能来自仓库侧页面
- 托管 HTML 对所需事实提取有效（本集 /commits/main 直接给出提交日期），无需下载工件
- 包未发布到任何索引（私有或纯源码仓库），托管页与 API 是唯一通道，本方法不触发
- 仅需 README 级介绍且答案已在手，再下载工件属 post-sufficiency 动作
