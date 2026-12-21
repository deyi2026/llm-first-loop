---
method_id: question-domain-words-locate-owner-module-before-generic-sweeps-9747ef93b344
name: question-domain-words-locate-owner-module-before-generic-sweeps
description: 对比/借鉴类问题在用户问题文本里点名了本仓库的能力域（CLI 终端显示、渲染、审批界面等）。该域名词就是本地发现的索引：先映射成模块名假设（terminal/tui/ui/render/cli），用一次浅层布局探针定位 owner 包，再直读其中 3-5 个显示相关文件，形成『我们已有』清单作为借鉴基线。文件名/内容搜索回执的可见命中若几乎全部落在第三方 vendored 路径（site-packages、.venv、打包依赖树），说明该 token 匹配的是依赖命名而非自有代码，立即弃用该 token；owner 模块定位后不再绕道打包入口考古或 docs 通道。
aliases: 搜索命中全是site-packages, 自己项目的界面代码在哪个目录, 先盘点自家已有实现再谈借鉴, 拿问题里的词当检索线索, 泛词扫库全是依赖噪音
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:1:8304d6883acf077a0ad8
evidence_refs: learning:learn:432a8dcff912
created_at: 2026-12-20T21:08:38.756717+08:00
updated_at: 2026-12-20T21:08:38.756717+08:00
---
## Trigger
用户问题用自己的话点名了仓库某能力域（如『CLI 终端显示布局/显示效果』），需要先盘点本地已有实现作为对比/借鉴基线；或文件名/内容搜索回执的可见命中几乎全部是第三方 vendored 路径（site-packages/.venv/.tmp-py）而自家 src 不在前列。

## Discriminator
两条当时即可观察的事实：(1) 问题文本的能力域名词本身给出模块命名假设（terminal/tui/ui/render），src 布局下一跳 ls src/<pkg> 即可低成本验证；(2) 搜索回执命中集中在第三方依赖目录 = 该 token 寻址的是依赖命名空间，继续泛化只会枚举更多依赖噪音。两者合起来把『全库都可能』缩成『一个 owner 包＋一次验证探针』。

## Short path
- 从问题文本提取能力域名词，生成 2-3 个模块名假设（terminal/tui/ui/render/cli）
- 一次浅层布局探针（ls src/<pkg> 或单 stem 文件名检索）定位 owner 包
- 直读该包 3-5 个显示相关文件（欢迎面板/输出协议/渲染器/交互外壳），形成当前能力清单
- 对外部候选产品各做一次一手来源探针（仓库依赖/changelog），按具体维度对比
- 输出按投入产出排序的借鉴清单，映射到已有组件与不可破坏的输出契约（plain/JSONL）上

## Stop conditions
- owner 模块已定位且已读文件足以形成当前能力清单、锚定借鉴建议
- 定位假设被证伪（域名词无对应模块且实现确无命名锚点）→ 才退回宽发现
- 外部候选产品的一手事实已覆盖问题点名的各候选，可进入综合

## Verification
- owner 包各文件 docstring/模块名与问题能力域语义一致（本集：welcome/presentation/markdown/shell 均自述终端显示职责）
- CLI 入口或交互外壳确实 import 这些模块，provenance 闭合
- 最终对比中每条外部断言可追溯到对应产品的一手 artifact（changelog/仓库树），而非印象

## Counterexamples
- 问题词汇抽象、无能力域名词（『让它更好看』）→ 无模块名假设可用，需宽发现或先反问澄清
- 目标域实现天然分散且无命名锚（如『性能』）→ 词汇映射失效，用测量/剖析定位热点
- 对比对象是用户点名的本机已安装 CLI 工具本体 → 应走路径身份链探针（which→symlink→version），不是仓库模块定位
- stem 文件名检索命中确实集中在自家 src → 这是有价值命中，继续取全制品簇，勿误判为依赖噪音
- 修复类任务且目标已可具名 → 用词根制品簇方法取源码/单测/文档全集；本卡只覆盖『定位 owner 包』这一段
