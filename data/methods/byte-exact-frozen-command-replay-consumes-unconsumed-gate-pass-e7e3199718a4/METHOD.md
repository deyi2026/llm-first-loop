---
method_id: byte-exact-frozen-command-replay-consumes-unconsumed-gate-pass-e7e3199718a4
name: byte-exact-frozen-command-replay-consumes-unconsumed-gate-pass
description: 强制准入闸签发的 PASS 资格按内容寻址冻结目标绑定：精确命令文本+workdir（start 回执的 target 字段含 command 哈希）。消费该资格的唯一方式是逐字重现目标本身，用工具原生 cwd/workdir 参数定位目录，不加 cd 前缀、echo 后缀等 shell 装饰——任何装饰变体即构成不同 target。执行被 target_mismatch 拒且回执明示『旧资格未被消费』时，这是既有 PASS 仍可直接消费的判别信号：立即以冻结原文+同一 workdir 重发执行，不要按拒绝回执自带的『重新 start』建议行动（那会消耗第二次独立审查，违反『唯一一次』类授权约束）；仅当原文重放仍被拒且回执表明资格已失效/不存在时才走正式重开。
aliases: 命令加了 cd 前缀闸不让过, 资格 PASS 后执行被闸拒绝怎么办, 别再发一次审查，直接照原文跑, 审查凭证绑定的那条命令, host 闸拒绝后重试原命令, 准入命令 hash 对不上
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a880e99e-9067-4ac2-9159-0f4fa3fb97ee:0:8dca1c68c96a94a9b6d7
evidence_refs: learning:learn:0e777878968a
created_at: 2026-12-01T15:57:26.151441+08:00
updated_at: 2026-12-01T15:57:26.151441+08:00
---
## Trigger
已持准入闸 PASS 资格、即将执行受闸命令；或执行刚被 host 闸以 target_mismatch 拒绝且回执明示『旧资格未被消费』（准入 start 回执 target 含 command:<hash> 的冻结绑定）。

## Discriminator
两个当时可见事实：① start 回执的 target 字段含命令哈希，说明资格绑定的是字节级命令文本+workdir 而非语义等价命令；② 拒绝回执明确写『旧资格未被消费』，说明既有 PASS 仍存活、只需按冻结原文重放即可消费，无需新签资格。

## Short path
- 执行受闸命令时逐字复用 start 受理的原始命令文本，工作目录经工具原生 cwd/workdir 参数设定，不加 cd 前缀、echo 后缀或环境装饰
- 若已被 target_mismatch 拒：先读回执是否写『旧资格未被消费』；是→以冻结原文+同一 workdir 立即重发执行，消费既有资格
- 不执行拒绝回执自带的『重新 start』建议；重放成功即资格恰消费一次、审查 start 次数不变
- 执行受理后按既定协议有界轮询至终态，记录 exit code、日志与 SHA

## Stop conditions
- 冻结原文执行被受理：资格消费成功，受闸动作真实启动
- 原文重放仍被拒且回执表明资格不存在/已消费/已过期：按合同正式重新准入，如实记录原因
- 拒绝原因是命令本身执行失败（非零退出、沙盒拒绝）而非 target 不匹配：转执行层诊断，不重放

## Verification
- 启动回执中的命令文本与冻结目标逐字一致，cwd 为绑定的隔离工作树
- 资格仅消费一次：审查 start 计数不变（仍为唯一一次），无第二次准入签发
- 消费后该资格不可再用于另一 target

## Counterexamples
- 回执表明旧资格已被消费/已过期：重放无效，必须重新准入
- 确需改变命令语义（换包装器、改参数）：冻结资格本不覆盖新 target，应正式重开而非借原文混过闸
- 闸绑定的是会话状态或内容而非命令文本（如『本会话任意 push』）：装饰无关紧要，本方法无增益
- 拒绝原因是执行层失败（沙箱 EPERM、二进制启动期失败等）而非 target 不匹配：属失败相位归因/执行诊断路径，不适用本方法
