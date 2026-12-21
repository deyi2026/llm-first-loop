---
method_id: translate-human-symptom-to-machine-state-constant-before-code-search-e291d5f6f630
name: translate-human-symptom-to-machine-state-constant-before-code-search
description: 缺陷描述用人类语言标签描述门面误判（如「未解决」「REVISE」），而系统内部同一概念有独立机器态常量。先用最近一次权威只读输出（plan/status/gate 回执）或已取回命中里直接可见的常量定义行，拿到精确 state/reason_code 串，再以该串做一次内容搜索直达 producer 模块。人类标签常横跨多个语义角色（REVISE 既是 verdict 标签又是义务态前缀），通用 token sweep 会被无关角色的注释淹没；精确常量串只命中真正定义投影的那个文件。拿到常量+文件后，用命中邻近行的相邻符号一次定点缩到函数，随后以探测行为本身写双向验收（历史已结清必须改判、真实未结清必须保持 fail-closed）。本集 5 轮宽 sweep 才收敛到义务投影函数，若一开始用上轮探测已测得的 revise_or_fail 串可一轮命中。
aliases: 把口头症状翻成内部状态码再定位代码, 误判误报到底出在哪个文件：先读探测回执的状态字段, 内容搜索老撞无关注释时换精确状态串, 表面显示不对先取只读快照再查实现, 搜代码越搜越散怎么收敛到一处
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1380:3c31157736b2555cf8a1
evidence_refs: learning:learn:83346858b208
created_at: 2026-12-18T18:32:57.156069+08:00
updated_at: 2026-12-18T18:32:57.156069+08:00
---
## Trigger
需要为「表面/门禁把某状态误判为未解决」类缺陷定位产生该判定的代码；描述只给人类语言标签，而内部机器态有独立常量名，且该常量名在当时已可得——来自上一轮只读权威探测（本集：plan 对 lane-097d7e3c 返回 revise_or_fail/child_id）或已取回搜索命中上下文中的常量定义行（本集：host_verify_issuer.py 命中直接显示 _OBLIGATION_REVISE_OR_FAIL 常量行）。

## Discriminator
存在一个当时已知的精确机器态串（state/reason_code 常量，如 revise_or_fail、independent_review_obligation），它与人类标签分属不同语义角色；通用 token（revise/未解决）会同时命中无关角色（本集：审查工具 review_host_admission.py 注释里的 verdict REVISE 淹没了 15 条命中）。用常量串检索只命中定义义务投影的文件，且命中邻近行直接暴露相邻符号名（投影函数、append-only 重分类入口），可继续缩到函数行号。

## Short path
- 取权威表面一次只读输出（plan/status/gate 回执），记录 state/reason_code/child_id 精确字段值；未知量=表面判定的机器态名。上轮已测得则直接复用，不重跑。
- 以该常量串做一次内容搜索；命中文件即 producer（常量定义处）。
- 从命中邻近行读出相邻符号名（投影/重分类函数），一次定点检索或直读把定位缩到函数与行号。
- 以探测行为写双向验收：历史已结清必须改判；真实未结清必须保持 fail-closed。
- producer+验收成形即停，不再横向扩展搜索。

## Stop conditions
- 常量串与探测/回执返回值逐字一致且函数行号已定位
- 双向验收已锚定探测行为，任务可开
- 精确常量在权威回执与命中上下文中都不存在（系统只有人类标签）→ 本方法不适用，改用通用检索

## Verification
- 常量定义行的字符串与 probe/receipt 返回值逐字匹配
- 引用的函数名/行号在当前 main 可直读且签名吻合
- 双向行为可从定义面静态推出（已结清→清；未结清→保持）

## Counterexamples
- 表面字符串本身就是代码字面量（前端渲染文案、空预览行）：人类标签串即唯一正确检索键，直接搜它，不要发明探测
- 没有只读探测/回执可提供机器态，且获取它有副作用或高成本：不为定位而触发有状态动作
- 常量串的命中只出现在无关工具的注释/文档中而非定义行：换下一跳符号继续缩，勿把该文件当 producer
- 缺陷属账本/数据内容而非代码判定（某义务真的未结清）：先读账本事实，代码定位无意义
