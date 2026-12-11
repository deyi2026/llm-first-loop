---
method_id: prestart-async-admission-when-own-query-shows-no-qualification-430deda141f5
name: prestart-async-admission-when-own-query-shows-no-qualification
description: 把「自己的准入查询回执」当作门禁启动的先后判据：history/status 已返回 found:false（或在手凭证绑定其他 target）时，启动必被确定性拦截；正确顺序不是做完所有本地准备再撞闸补救，而是在命令串钉住后立即异步发起独立审查子代理，让分钟级审查窗口与冻结核验、凭证挂载、副产物与锁检查、证据阅读并行。机制依据：准入发起只依赖命令形态，不依赖本地检查结果；权威规则本身允许门禁与独审并行。撞闸后才补救等于白付一张拦截回执，并把长审查错误地串行到关键路径上。
aliases: 独审先跑起来, 审查提前排队, 审查空窗期先备料, 旧票补不了新命令, 全量测试先过独审再点火
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:5149:d041486b17a5837c6d8f
evidence_refs: learning:learn:b603e0e14b2f
created_at: 2026-12-06T09:27:54.022991+08:00
updated_at: 2026-12-06T09:27:54.022991+08:00
---
## Trigger
续跑/收口任务即将启动一个带准入合同的动作（官方门禁、full_test 类全量验证），而本回合更早的准入 history/status 查询已返回 found:false（无在途/历史资格），或在手凭证/PASS 绑定其他 target；且独立审查是子代理级异步长任务，其发起只依赖已钉住的命令形态，不依赖本地前置检查结果。

## Discriminator
两条当时已可见事实：① 自己查到的 found:false，加上系统明示凭证按冻结身份绑定（旧 PASS 绑旧 head 不可复用），说明现在启动必被拦截；② 权威规则明示该门禁可与独审并行，说明准入应在命令串钉住后立即异步发起，让审查窗口覆盖本地前置，而不是把长审查串行压到最后。

## Short path
- 先对账已完成集合（保全状态/队列/回执账本），确定真实待办与未决裁决
- 对目标门禁的准入做一次 history/status 查询；found:false 即判定不可直接启动
- 命令形态一旦钉死（入口+workdir+命令串），立即异步发起独立审查子代理
- pending 期间并行完成本地前置：候选冻结核验、凭证挂载、副产物 ignore 核对、锁占用检查、证据阅读
- 收到覆盖当前 workdir+command 的 PASS 回执后启动门禁一次；红项按归属修复或上报裁决，不重跑已过项

## Stop conditions
- 已取得覆盖当前 target 的有效 PASS 且门禁按授权启动过一次
- 待裁决事实已由权威回执覆盖（准入 PASS、门禁结果、跨 lane 归属），停止并交人工裁决
- 命令串尚未钉死导致准入无法带准确 target 发起：先钉命令，不猜测提交

## Verification
- 准入回执的 target 与当前 workdir+命令哈希逐字一致后才启动动作
- 门禁只执行一次；再次启动前核对锁持有者与既有证据目录
- 全程未消费一次性令牌、未重放被禁原命令、未越授权范围

## Counterexamples
- history/status 已显示存在覆盖当前 target 的有效 PASS：直接启动，再开一次准入属重复审查、浪费预算
- 待审命令内容还会被本地前置改动（脚本未定稿、参数未冻结）：必须先定稿再发起，否则审的不是将跑的命令
- 该动作本身无准入合同（纯本地只读检查、开发回路预检）：不适用，直接执行
- found:false 可能来自错误的 kind 或已过期的查询面（他人刚合并新资格）：先用 status 复核再定顺序，不凭单次历史查询下结论
