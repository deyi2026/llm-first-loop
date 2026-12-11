---
method_id: auth-denial-on-live-host-exhausts-client-retry-space-dd796b5fed70
name: auth-denial-on-live-host-exhausts-client-retry-space
description: 对在线端点的认证/授权探测收到 fail-closed 拒收回执（如 Permission denied 且列出被拒方法），且回执显示是认证层拒绝而非连接失败时，客户端重试空间已空：换密钥文件、换参数、二次复核、交互式密码提示都只是重复命中同一个服务端授权缺口，该缺口只能由凭证/通道的 Owner 在服务端恢复。正确动作是立即结构化收口：任务转 blocked，blocked_reason 逐字记录最小外部缺项与责任方，保全已完成证据回执（SHA/工件不变），落一份以外部修复为完成前提的续跑计划，此后零再探测、零绕过凭证检查。
aliases: SSH 被拒后还要不要换把钥匙再试, 登录被拒是权限没配还是网络不通, 远端主机在线但认证被拒怎么收口, 同一入口换凭证变体反复探测浪费, 挂起等外部恢复通道的最小缺项交接, 认证不通先停手并保存已有证据
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:1265:d0ea0b26ec4af14b706a
evidence_refs: learning:learn:21bc1d3e84a8
created_at: 2026-12-04T08:19:43.447518+08:00
updated_at: 2026-12-04T08:19:43.447518+08:00
---
## Trigger
对明确在线的远端主机或受管入口做认证/授权探测，回执为认证层 fail-closed 拒绝（exit 类 Permission denied 并列出被拒的认证方法类别；端点响应认证拒绝而非连接失败），本地已无未尝试的认证方法类别，或授权方已明示停止尝试。

## Discriminator
第一份拒收回执的失败层级本身就是判别事实：认证层拒绝+端点在线 ⇒ 缺项是服务端授权（authorized key/受信通道），客户端侧任何参数变化都无法生产它，继续探测只是重复同一否定；对照面：连接超时/拒连/不可达 ⇒ 缺项在可达性，行动空间未空。若授权方随后明示『停止尝试』，该指令同样把后续探测定性为违约而非尽责。

## Short path
- 首次认证探测后只读回执定失败层级；未知量：这是暂时/连通性问题还是授权缺口？
- 回执=认证层拒绝且端点在线 ⇒ 客户端候选空间已空；核对本地凭证面（agent 无可用密钥、拒绝串已覆盖可行方法类别）确认确无未试类别；未知量：本会话还有无任何能改变结果的动作？
- 无 ⇒ 立即结构化收口：任务转 blocked，blocked_reason 逐字记录最小外部缺项（受信通道/授权恢复）与责任方；未知量：恢复由谁、以什么为完成标志？
- 保全已完成证据（commit/工件/验证回执的 SHA 原样），落一份以外部修复为前提的续跑计划；未知量：通道恢复后从哪一步继续？
- 停止执行：此后零认证尝试，Goal 保持 open，等待外部恢复事件再续。

## Stop conditions
- blocked 交接已落账且三要素齐备：逐字拒收回执、最小外部缺项+责任方、以外部修复为前提的续跑计划
- 授权方明示的停止/等待指令已收到并写入记录

## Verification
- blocked_reason 中的缺项只能是客户端无法自行消除的外部项（服务端授权/通道恢复），不残留本会话可完成的子项
- 停止点之后的工具流水零同入口再探测、零绕过凭证检查的尝试
- 已完成证据的 SHA/回执与阻塞前一致，未被重跑或覆盖

## Counterexamples
- 回执是 connect timeout / connection refused / host unreachable ⇒ 缺项在可达性而非授权，退避重试与网络诊断才是正确行动空间，不适用本方法
- 拒绝串为 Too many authentication failures（客户端提交过多密钥所致）⇒ 收窄到单一指定密钥即可成功，应继续客户端收敛而非停止
- 服务端只拒绝了部分认证类别（如仅 publickey），而另一已授权类别（password 且凭证入口可用）从未尝试 ⇒ 先补齐未试类别再谈终局
- 拒绝附带建议的改道路径或替代入口（策略类拒绝是改道而非通道关闭）⇒ 沿建议入口做单次探测试行
