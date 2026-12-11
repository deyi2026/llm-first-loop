---
method_id: scope-recovery-bound-to-progress-chain-and-demand-provable-wire-change-9a8e4172e5da
name: scope-recovery-bound-to-progress-chain-and-demand-provable-wire-change
description: 修复或设计『失败结算（如输出预算耗尽）后的有界自恢复/自动接续』时防两类错：①重试上限按整个会话累积，历史耗尽把后续有效进展永久封死——改为只统计同一连续无进展恢复链：链成员由权威窗口事件（run.end 切分）加接续标记判定，不靠消息角色启发式；持久真实进展回执或无接续标记的新任务窗口才重置；持久事实跨重启保留使同链防自旋计数不归零；窗口边界缺失时保守少重置。②恢复动作不改请求：每次恢复放行前必须证明下一请求 wire 确实不同（effort 降档仅当映射值机制上确实不同、缩小本轮任务或合法提高预算），不可证明即 fail-closed 退避（零 provider 请求、不重放、不换模型、原预算/权限不重置），绝不相同 wire 空转。
aliases: 重试上限按会话算把后续任务锁死怎么修, 接续提示算不算新任务, 恢复请求没变化就该退避而不是空转, 重启后自旋计数要不要归零, 耗尽后自动接续的放行条件
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:3738:d0771fb807b83a6c2575
evidence_refs: learning:learn:db514c439fcf
created_at: 2026-12-05T20:41:13.739011+08:00
updated_at: 2026-12-05T20:41:13.739011+08:00
---
## Trigger
要实现或修复长运行 loop 中『结算失败后有界自恢复』的计数与放行逻辑；或观察到两类症状之一：会话级累积的历史失败把后续恢复入口永久关闭，或接续后发出的请求与之前完全相同而空转。

## Discriminator
当时可直读的定义面事实：计数函数 docstring/实现明示按整个会话跨 generation 统计同类耗尽事件（作用域错了，修法随之唯一化）；加上事件流表面签名碰撞事实——恢复派发的接续提示与真正新任务同为 role=user 追加，链成员只能由 run.end 窗口切分 + run.yield_continuation 标记判定，真实进展由持久工具执行回执判定，run.end 缺失则保守少重置。

## Short path
- 直读计数/退出函数定义（docstring+实现），先确认上限作用域是会话级还是链级——这是唯一先决未知量，决定后面全部改动
- 若会话级：用权威窗口边界事件（run.end）切链，窗口内含接续标记（run.yield_continuation）判同链；不用消息角色做启发式
- 定重置语义：同链出现持久真实进展回执或无接续标记的新任务窗口→重置；run.end 缺失→保守少重置；持久事实跨重启保留，重启不重置同链计数
- 恢复放行前先证 wire 可变：effort 降档仅当机制上映射值确实不同（always_on_effort 直串即变；chat_template 需 effort_map 不同值），或缩本轮任务/合法提预算
- 不可证明可变→fail-closed 退避：零 provider 请求、不重放、不静默换模型、原任务预算/权限不重置，产可见等待/HOLD 交回签发方
- 先 RED：用例证明『相同 wire 不再重发』与『有真实进展后历史耗尽不封锁新链』；再实现转 GREEN 并跑定向回归

## Stop conditions
- 仓库内已存在链级作用域或等价机制/测试（如既有『identical request must never be re-sent』用例）→复用不重写
- 持久回执已证明真实进展或新任务窗口已重置计数→停止调整计数语义
- 失败属瞬时基础设施类（超时/5xx）→重试无需变 wire，本方法不适用

## Verification
- RED 先行：接续后 wire 未变的用例必须在修复前失败
- 用例：链内持久进展回执或无接续标记新窗口→计数重置、可再次恢复
- 用例：重启后读回持久事实，同链计数不归零（防自旋保留）
- 定向回归覆盖预算/接续/让出/截断/过载相关面，静态检查通过

## Counterexamples
- 瞬时基础设施失败（超时、5xx）的原样重试是合法的，『恢复必须改 wire』不适用
- 接续与新任务在表面签名即可区分（显式新任务信封/不同来源角色）时，无需 run 窗口推断
- 上限保护的是单请求协议硬限（provider 参数上限/429）而非防自旋时，链作用域不解决问题
- 存在策略允许的合法替补通道时，应走替补而非一律 fail-closed 等待
