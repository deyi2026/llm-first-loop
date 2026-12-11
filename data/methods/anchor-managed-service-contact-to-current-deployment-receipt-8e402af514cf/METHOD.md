---
method_id: anchor-managed-service-contact-to-current-deployment-receipt-8e402af514cf
name: anchor-managed-service-contact-to-current-deployment-receipt
description: 受管部署的常驻服务每次换代/重启后，监听端口与被服务代码树都会漂移。任何拿上一轮记忆端口直接 curl、或到 runtime_root 平铺 checkout 读『服务契约源码』的动作，都应先被当前代部署/健康回执（generation/git_head/code_root/服务 PID）加一次 lsof 钉定。exit 7 connection refused 与 checkout 缺失新模块是确定性的锚点陈旧信号，不是瞬态故障：不重试、不换记忆值再猜，改为按回执一次取真相。同一轮内禁止混读两棵树（在旧 checkout grep、再去发行树补读）；契约断言只引用发行树内文件。
aliases: curl 连接被拒绝换哪个端口, 服务重启后端口 PID 变了, 仓库源码和线上版本不一致, 本地找不到的模块服务在跑, 调服务前先锚定当前部署代
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1827:66f98cebfed9339ba94c
evidence_refs: learning:learn:9902e3d0e7e0
created_at: 2026-12-03T17:58:42.986831+08:00
updated_at: 2026-12-03T17:58:42.986831+08:00
---
## Trigger
受管部署环境中需要与本地常驻服务建立联系（HTTP 调用/派工/配额测量）或读取其运行契约，而候选端口/代码路径来自先前会话记忆或 runtime_root checkout，尚未对齐当前部署代。

## Discriminator
交接或环境已表明存在当前代部署/健康回执（如『gen486 四服务健康』），且沙箱横幅明示 ps 降级、服务信息应改用 lsof——权威锚点可一次取回，记忆锚点先验可疑。确定性陈旧信号：对记忆端口 exit 7（连接拒绝=该地址无监听，非瞬态）；checkout HEAD 落后于部署 git_head，且新模块在 runtime_root src/ 不存在、在 .releases 发行树存在。

## Short path
- 未知量：当前代锚点。先取一次部署/健康回执，拿 code_root、git_head、generation、各服务 PID——同时回答『读哪棵树』与『按什么匹配端口』。
- 未知量：真实监听端口。lsof -iTCP -sTCP:LISTEN 用回执 PID 匹配出唯一端口；不试任何记忆端口。
- 未知量：调用契约与消费语义。路由表/请求体/守卫/observer 及 no-retry 语义只在回执 code_root 发行树内定点读。
- 未知量：当前约束态。对钉定端口做一次测量（如 /rate_limit），再执行一次性动作（如派工一次），回执字段与发行树代码逐项对照。
- 锚点齐备且动作回执到手即停止发现，进入验收/汇报。

## Stop conditions
- lsof+回执 PID 唯一确定可达端口，且发行树已按部署 git_head 钉定——发现阶段结束。
- 部署回执不可得且记忆锚点已被 exit 7/缺文件证伪——停在明确 HOLD 或询问，不枚举猜测端口、不混读两棵树。
- 任务目标本身是历史代码或某提交时点状态——checkout 读取即目标，本方法不适用。

## Verification
- 每条契约断言引用发行树（code_root@部署 git_head）内文件与位置，不引用 runtime_root checkout。
- 真实调用打到 lsof+回执匹配出的端口并成功（如 dispatch accepted:true、queued:true），作为锚点正确性的行为证据。
- 任何记忆锚点若要复用，必须先被回执或 lsof 确认，不得因『上次成功』直接沿用。

## Counterexamples
- 单树开发模式：服务直接从 checkout 运行、无 .releases 与部署回执——checkout 即权威，先取回执是浪费。
- 调用已收到 HTTP 响应体（哪怕 404/401/422）：响应形状可判层，应走响应形状判层并定点读对应层实现；本方法只针对 exit 7 这类无响应体的传输层失败。
- 记忆端口实际仍有效（服务未换代/未重启）：直接命中，本方法不承诺每次更快，只消除换代后的锚点漂移风险。
