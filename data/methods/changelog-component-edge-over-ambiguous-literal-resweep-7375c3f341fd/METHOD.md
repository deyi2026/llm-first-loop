---
method_id: changelog-component-edge-over-ambiguous-literal-resweep-7375c3f341fd
name: changelog-component-edge-over-ambiguous-literal-resweep
description: 定位/修改某阈值或限制常量，而用户只给了自然语言或歧义字面量（数字秒数、易撞子串的工具名）且未指名文件时：首轮宽搜索命中里的 changelog/文档条目通常已按机制语义点名 owning 组件（谁消费该阈值、超时后是放行还是拦截）。这条“命名组件边”是最窄的 provenance：直接跳到该 artifact，用 identifier 形 token（机制名/变量名）定位定义行，再从定义行机械收敛连带面（调用方脚本、断言该值的测试、引用该值的文档）。不要拿高歧义字面量反复做全仓/多克隆内容枚举——纯数字与常见词子串会让 vendor 树、license 文本、兄弟克隆吞掉全部结果。
aliases: 改超时上限先查发版记录点名哪个组件管, 拿纯数字当关键词搜出来的没一条能用, 工具名是常见单词的一部分搜出满屏版权文本, 搜出来的全是第三方库和别的克隆怎么办, 用户随口说的那个限制到底定义在哪一行
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:0:0851e0df50bbba3eed9e
evidence_refs: learning:learn:861163a614e3
created_at: 2026-12-18T08:22:31.466924+08:00
updated_at: 2026-12-18T08:22:31.466924+08:00
---
## Trigger
需要定位或修改某可调阈值/限制常量；用户仅给出自然语言或歧义字面量描述（如“900秒上限”“大量更新时的限制”），未给出路径；且首轮宽搜索回执已同时出现 (a) 点名相关机制的 changelog/docs 条目和 (b) 证明搜索键本身歧义的噪声命中。

## Discriminator
第一轮回执里两条事实同时在场：其一，CHANGELOG 命中已写出机制级语义（pyright 900s 墙钟超时降级为 advisory 遥测、写入诊断报告、version-check 240s 保持硬失败——即静态诊断门禁），当时就把候选空间从“全仓所有含 900/pyright 的行”缩到该门禁的实现 artifact；其二，LICENSE 命中证明 'pyright' 是 'copyright' 的子串，后续 vendor 树数字命中证明 '900' 是高频数字——继续同 token 宽枚举必然是噪声。两者都是搜索前已可见，无需事后倒推。

## Short path
- 宽内容搜索恰好一次，建立初始命中面（用户未给路径时的合法开场）。
- 只挑命中里的 changelog/docs 类条目读机制语义，确定 owning 组件（未知量：定义落在哪个 artifact）。
- 沿命名组件边走一步：用组件/标识符形 token（机制名、analyzer_timeout 类变量名）做一次窄搜索或直读该 artifact（未知量：定义行与分支语义）。
- 从定义行机械收敛连带面：调用方脚本、断言该值的单测、引用该值的 changelog/基线文档（未知量：需同步修改的全部表面）。
- 对第二条自然语言需求，在 owning artifact 邻域枚举候选常量，按“是否实际挡住目标场景”排序，然后停止并向用户索要目标值与歧义项裁决。

## Stop conditions
- 已读到常量的权威定义行及其分支语义（谁放行/谁拦截），依据是源码回执而非文档倒推。
- 连带面（调用方、单测断言、文档引用）已枚举且每条都能指回该定义点。
- 剩余未知量是用户决策（目标取值、多候选歧义项）而非可搜索事实——呈报排序后的候选并停止。
- 下一轮搜索的预期命中面与上一轮同类（同 token 变体、同一 vendor/克隆噪声源）时，不再发起。

## Verification
- 定义行的位置与赋值语义直接来自对该 artifact 的读取/窄搜索回执；changelog 只用作导航线索，不充当定义依据。
- 每条连带面能给出与定义点的机械引用关系（调用、断言字符串、文档行号）。
- 对自然语言需求的每个候选常量，要么给出“它实际挡住了目标场景”的证据，要么明说未实测。

## Counterexamples
- 需求文本已逐字给出唯一标识符（如 stable_prefix_sha256 类）：直接精确串搜索并按命中分布分流即可，不必经 changelog 中转（existing 的 exact-identifier-first-search 方法覆盖此情形）。
- 用户已指名目标文件：直读即可，任何宽搜索都是浪费。
- 命中里的 docs/changelog 条目与目标常量无因果（只提到同名工具的无关方面），或仓库根本没有此类文档：此时才按命中分布/目录结构分流或扩大发现。
- 要验证的是运行时真实生效值而非源码常量（配置覆盖、环境变量注入）：源码定义面不够，须查有效配置或运行回执。
