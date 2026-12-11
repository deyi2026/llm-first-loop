---
method_id: repair-ratchet-budget-guard-red-by-structural-compression-not-reregister-21c108feae61
name: repair-ratchet-budget-guard-red-by-structural-compression-not-reregister
description: 带方向约束的棘轮/预算型守卫在提交门禁红时，把失败断言消息当作精确修复规格：先单跑该守卫拿逐符号『实测vs登记』差值（即削减配额），再读基线 meta 与反提额守卫测试，裁决消息里广告的『重登记/regen 脚本』路径是否被设计封死（only-decrease+反提额测试⇒封死）；随后按回执指明的变更面取 diff，把净增行归类为逻辑/文档，行为保持地结构压缩到配额内（签名参数并行、docstring/注释合并但保留核心事实、条件三元、去尾逗号防 formatter 展开），最后单守卫+lint+行为回归三验后换新日志名重发门禁。比盲目跟从报错提示改基线少走一整条注定失败的分支。
aliases: 函数变长被门禁拦了怎么修, 行数超标但基线不让改数字, 报错里让重跑regen脚本可信吗, 压注释压docstring换行数达标, 预算守卫红了的合规修法, 提交卡在守卫测试先看哪条信息
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1424:cc7e1f19feb0f78192eb
evidence_refs: learning:learn:6cd18716878f
created_at: 2026-11-29T00:01:17.582366+08:00
updated_at: 2026-11-29T00:01:17.582366+08:00
---
## Trigger
提交门禁中的确定性棘轮/预算守卫测试红（如函数行数棘轮 within_baseline），红由自己 staged 的 diff 触发，且失败断言消息逐符号给出『实测vs登记』数值

## Discriminator
三条动手前即可读取的事实：(1) 失败断言消息本身量化了每符号差值——这就是精确削减配额；(2) 基线 meta 声明棘轮方向（only-decrease）且存在反提额守卫测试——意味着消息自身广告的『官方重登记脚本』修复路径被设计封死；(3) staged diff 的净增构成多为 docstring/注释/签名折叠行——行为保持的结构压缩可行

## Short path
- 先单跑失败的守卫测试拿完整断言消息（gate log 是尾部截断的，别在它上面反复换 grep 词）——逐符号『实测vs登记』差值就是削减配额
- 读基线 meta 的棘轮方向与反提额守卫测试，裁决消息里广告的『regen 重登记』是否被封死；封死⇒选压缩路径
- 按回执指明的变更面取 diff：回执已写明『暂存区』就直接 git diff --cached，跳过必然为空的 unstaged diff；把净增行归类为逻辑行 vs 文档/注释/签名行
- 确认测量口径与行宽约束（AST 行数计数、formatter line-length），决定哪些压缩手法真正有效
- 行为保持地压缩到配额内：签名参数并行（去尾逗号防 magic-comma 展开）、docstring/注释合并但保留核心数字事实、条件改三元；不动逻辑、不改基线
- 三重验证后重发：单守卫绿且留余量、lint/format 零差异、受影响行为回归绿；staged 白名单不变，换新日志文件名保留失败回执

## Stop conditions
- 单跑守卫已绿且实测≤登记留有余量——停止继续削行，避免过度压缩伤害可读性
- 超限行被证明是必要逻辑而非文档/签名行——停止削行，改走拆函数（棘轮本意）或重排提交范围
- 基线方向允许登记或违规属『未登记/死键』类规则——停止压缩，走 regen 登记路径

## Verification
- 单跑目标守卫测试退出码 0，且每个超标符号实测已≤登记（留≥1 行余量）
- ruff check 与 format 对改动文件零差异（尾逗号会让 formatter 反向展开签名增行，必须复核）
- 受影响调用面的行为回归绿，且 staged 文件集合仍恰等于门禁白名单
- 门禁重发使用新日志文件名，失败回执不被覆盖

## Counterexamples
- 违规是登记类规则（新函数未登记、死键）或基线允许增长——regen 登记才是合规路径，压缩是错误工具
- 超标来自必要业务逻辑——不应折行凑数，按棘轮本意提取 helper 拆函数，或重新划分提交范围
- 门禁日志已包含完整断言详情——直接读日志即可，不必重跑守卫
- 实测增长由非本人 staged 的外部漂移触发——先裁决变更归属（此类守卫对未 staged 外部漂移回退 HEAD 口径），而不是压缩自己的 diff
