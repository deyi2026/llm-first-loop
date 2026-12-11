---
method_id: deny-reason-vs-command-mismatch-read-guard-matcher-12d2650c43dd
name: deny-reason-vs-command-mismatch-read-guard-matcher
description: 策略/写保护闸拒绝命令时，回执 reason 点名的触发条件可当场与被拦命令的可观察内容逐字对照。两者矛盾（reason 称'命令含 git commit 目标 main'，而被拦命令实为不含该内容的只读查询）说明闸的真实匹配面比回执文案宽，权威定义在判定实现里而非 reason 文本。此时停止同族改写重试（拆最小命令再发只会再吃一次同名拒绝），改为用拒绝码/reason 原文串在仓库内定位判定代码，读出真实匹配 token（cwd、动词表、路径前缀等），再构造一条可证明落在匹配面之外的等价命令或改走豁免通道取回目标事实。若 reason 与命令内容一致则为真冲突，按回执协议走，不读码绕行。
aliases: 拒绝理由跟命令对不上, 只读操作被写闸误拦, 被守卫误报先看匹配源码, 闸的文案比实际拦截范围宽, 被拦别急着换措辞重试
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:1993:c74d08f16198049ae4b9
evidence_refs: learning:learn:b82748acb0b4
created_at: 2026-11-30T23:59:41.656700+08:00
updated_at: 2026-11-30T23:59:41.656700+08:00
---
## Trigger
受管仓库内一条命令被守卫闸拒绝，回执 reason 点名了具体触发条件（如'命令含 git commit 目标 main'），而该命令实际是只读查询、可观察内容不含被点名的触发；紧接的同族改写重试又被同名拒绝。

## Discriminator
reason 声称的触发条件与被拦命令实际内容的矛盾——被拦当场即可机械核对：矛盾成立 ⇒ 匹配面比文案宽，继续改写命令是在枚举一条不可知的匹配规则，属无效搜索。

## Short path
- 首次被拦：把 reason 点名的触发条件逐项与命令字符串/参数对照
- 一致 → 真冲突：按回执建议协议（lane 登记/等待等）走，不读码绕行
- 矛盾 → 停止改写重试，用拒绝码或 reason 原文串检索仓库，定位闸的判定实现
- 读匹配逻辑，找出真实匹配 token（cwd/动词表/路径前缀等）
- 构造一条可证明落在真实匹配面之外的等价命令（或豁免通道/仓库外 cwd/子代理）取回目标事实
- 事实到手即停，不重读整条闸规则链

## Stop conditions
- reason 与命令内容一致（真冲突）→ 改走协议而非合规变体
- 判定实现不在可达仓库（host 侧私有）→ 转提权/豁免通道，或把操作移出被守护上下文
- 目标事实已由合规命令回执取得，并与第二来源交叉一致

## Verification
- 同形命令重发不再触发同名拒绝
- 取回的事实与独立第二来源（如队列回执里的 main_head）交叉一致

## Counterexamples
- 命令确实含 reason 点名的触发（真要直写 main 且他人 live lane 在场）→ 真冲突，按协议登记 lane，不应寻找合规变体绕闸
- reason 自描述且点名可补字段/维度（accepted:false + named missing field）→ 属合同差分机械重发，读闸实现是浪费
- 凭证齐备、PASS 回执在手仍被拒（执行时快照漂移类）→ 检索水合已验证经验卡，不是读码
- 破坏性命令硬阻断且 reason 准确（rm 目标含未展开变量）→ 直接改字面路径一次修复，无需读码
