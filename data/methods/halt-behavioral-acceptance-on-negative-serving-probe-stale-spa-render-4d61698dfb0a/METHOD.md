---
method_id: halt-behavioral-acceptance-on-negative-serving-probe-stale-spa-render-4d61698dfb0a
name: halt-behavioral-acceptance-on-negative-serving-probe-stale-spa-render
description: 实机验收绑定 tab 上的 web 应用时，服务侧 entry/asset 探测已返回空正文或 code 000，而页面仍呈现完整可交互 DOM：该 DOM 是后端死亡前的遗留水合结果，不是服务存活证据。方法：负探测后先用一次有界 liveness 分类（端口监听+退出日志）区分『死』vs『路由错』；确认死亡且自恢复被闸收据拦截后，停止一切行为类验收（滚动到按钮、异步增长、会话跳转），只从遗留渲染收集持久事实（如以布局几何判定 bundle 新旧），把恢复动作连同精确重启指引交回授权方，而不是产出空回执冒充部分完成。
aliases: 页面还在渲染但接口全空, 先探活再点按钮, SPA 旧页面误导服务状态, curl 000 还要不要继续测, 布局几何判断打包版本, 后端被杀后页面还在怎么办
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:3180:2f4b6bf49768cb80e3f9
evidence_refs: learning:learn:a9bdc742d7ad
created_at: 2026-12-06T11:33:20.798943+08:00
updated_at: 2026-12-06T11:33:20.798943+08:00
---
## Trigger
对绑定 tab 上的受管/隔离 web 应用做实机验收；页面 DOM 完整可交互，但服务侧 entry/asset 探测返回空正文、curl code 000、空输入 sha256，或页面显示连接断开横幅。

## Discriminator
SPA 的已水合 DOM 会在后端死亡后长期留存——『页面看起来活着』与『服务活着』解耦；当时已有的机械负信号（served index 为空、asset 哈希=空串哈希、code 000 size=0、断连横幅）足以把候选动作从『继续验收』缩到『一次 liveness 分类』。且验收事实分两类：持久类（布局几何→bundle 版本）可从遗留页读取；行为类必须依赖活后端+新加载。

## Short path
- 绑定：用授权给定的精确身份（URL+session+端口）匹配 tab 并 rebind；未知量=哪个 tab 是隔离实例
- 一次 serving probe：curl entry+asset 哈希+状态码；未知量=目标服务此刻是否在供新 dist
- probe 为负→一次有界 liveness 分类：lsof 目标端口 + tail 退出日志；未知量=服务死亡还是端口/路由错
- 确认死亡→只从遗留渲染收持久事实（几何判定 bundle 新旧），回答授权方的第一道闸；未知量=旧 bundle 还是新 bundle
- 自恢复被既有闸收据关闭→编译 blocker 报告（证据 refs+精确重启/新开 tab 指引）交回授权方，停止行为类验收

## Stop conditions
- serving probe 为正（entry 200 且新 asset 哈希匹配）→依赖成立，继续正常验收
- liveness 分类确认死亡且恢复路径被闸关闭→停止验收，交回授权方
- 依赖确认死亡后，不再执行任何滚动/点击/按钮枚举类取证动作

## Verification
- 行为类验收事实只能来自依赖恢复后新加载页面的回执；遗留渲染上的回执不得计入验收
- 死亡判定=端口无监听 ∧ 退出日志含终态信号行（如 SIGTERM），两证据一致才可宣告
- 报告中每条『未判定』须写明阻断事实与所需恢复动作，不得用缺少操作明细的紧凑回执充当部分完成

## Counterexamples
- probe 返回 200 且新 asset 哈希匹配，仅断连横幅瞬时出现→服务存活，重探连接而非停摆，本方法不适用
- 验收目标全是客户端静态事实（布局、文案、DOM 结构），不依赖活后端→空的 API 探测不构成阻断，继续验收
- probe 为负但根因可能是端口/路由配置刚变更→先做分类探针区分死亡与错路由，不直接宣告死亡
